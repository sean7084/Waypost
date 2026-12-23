"""Tests for the index_kb management command (lease lock, claiming, isolation)."""
import io
import os
import tempfile
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from hongwen.management.commands.index_kb import INDEX_LOCK_KEY
from hongwen.models import IndexStatus, KBDocument
from hongwen.services.kb import ingest
from hongwen.services_testing import stub_embed_texts


class IndexKbCommandTests(TestCase):
    def setUp(self):
        self.kb_root = tempfile.mkdtemp(prefix='hongwen-cmd-kb-')
        self.private_root = tempfile.mkdtemp(prefix='hongwen-cmd-private-')
        ov = override_settings(HONGWEN_KB_SOURCES_DIR=self.kb_root, HONGWEN_PRIVATE_MEDIA_ROOT=self.private_root)
        ov.enable()
        self.addCleanup(ov.disable)
        cache.delete(INDEX_LOCK_KEY)
        self.addCleanup(cache.delete, INDEX_LOCK_KEY)

    def _pending(self, name, text='内容'):
        path = os.path.join(self.kb_root, name)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        return ingest.enqueue_document(path)

    def _run(self, **options):
        out, err = io.StringIO(), io.StringIO()
        call_command('index_kb', stdout=out, stderr=err, **options)
        return out.getvalue(), err.getvalue()

    def test_once_indexes_all_pending(self):
        first = self._pending('a.txt', '第一本内容')
        second = self._pending('b.txt', '第二本内容')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            out, _err = self._run()
        self.assertIn('indexed 2 document(s)', out)
        self.assertEqual(KBDocument.objects.get(pk=first.pk).status, IndexStatus.COMPLETED)
        self.assertEqual(KBDocument.objects.get(pk=second.pk).status, IndexStatus.COMPLETED)

    def test_second_lock_holder_is_refused(self):
        doc = self._pending('a.txt')
        cache.set(INDEX_LOCK_KEY, 'someone-else', timeout=60)
        out, err = self._run()
        self.assertIn('holds the lock', err)
        self.assertEqual(KBDocument.objects.get(pk=doc.pk).status, IndexStatus.PENDING)

    def test_lock_released_after_success_and_after_failure(self):
        self._pending('a.txt')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            self._run()
        self.assertIsNone(cache.get(INDEX_LOCK_KEY))

        self._pending('b.txt')
        with mock.patch.object(ingest, 'embed_texts', side_effect=RuntimeError('provider down')):
            self._run()
        self.assertIsNone(cache.get(INDEX_LOCK_KEY))

    def test_outlived_lease_does_not_release_successor_lock(self):
        doc = self._pending('a.txt')

        def steal_then_embed(texts):
            cache.set(INDEX_LOCK_KEY, 'successor', timeout=60)
            return stub_embed_texts(texts)

        with mock.patch.object(ingest, 'embed_texts', side_effect=steal_then_embed):
            self._run()
        self.assertEqual(cache.get(INDEX_LOCK_KEY), 'successor')
        self.assertEqual(KBDocument.objects.get(pk=doc.pk).status, IndexStatus.COMPLETED)

    def test_per_document_failure_isolation(self):
        bad = self._pending('a.txt', '坏内容')
        good = self._pending('b.txt', '好内容')

        def flaky(texts):
            if any('坏' in text for text in texts):
                raise RuntimeError('bad doc')
            return stub_embed_texts(texts)

        with mock.patch.object(ingest, 'embed_texts', side_effect=flaky):
            out, err = self._run()
        self.assertEqual(KBDocument.objects.get(pk=bad.pk).status, IndexStatus.FAILED)
        self.assertIn('bad doc', KBDocument.objects.get(pk=bad.pk).index_error)
        self.assertEqual(KBDocument.objects.get(pk=good.pk).status, IndexStatus.COMPLETED)
        self.assertIn('1 failed', out)

    def test_max_runtime_stops_between_documents(self):
        first = self._pending('a.txt', '第一')
        second = self._pending('b.txt', '第二')
        # A value-based fake clock, not a call-count iterator: the Redis client
        # also calls time.monotonic internally, which skews a fixed sequence.
        clock = {'now': 0.0}

        def fake_embed(texts):
            vectors = stub_embed_texts(texts)
            clock['now'] = 99999.0  # the deadline passes while document 1 is indexed
            return vectors

        with mock.patch('hongwen.management.commands.index_kb.time.monotonic',
                        side_effect=lambda: clock['now']), \
                mock.patch.object(ingest, 'embed_texts', side_effect=fake_embed):
            out, _err = self._run(max_runtime=10)
        self.assertIn('indexed 1 document(s)', out)
        self.assertEqual(KBDocument.objects.get(pk=first.pk).status, IndexStatus.COMPLETED)
        self.assertEqual(KBDocument.objects.get(pk=second.pk).status, IndexStatus.PENDING)

    def test_document_flag_reindexes_only_that_row(self):
        target = self._pending('a.txt', '甲')
        other = self._pending('b.txt', '乙')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            self._run(document=target.pk)
        self.assertEqual(KBDocument.objects.get(pk=target.pk).status, IndexStatus.COMPLETED)
        self.assertEqual(KBDocument.objects.get(pk=other.pk).status, IndexStatus.PENDING)

    def test_unknown_document_pk_raises_command_error(self):
        with self.assertRaises(CommandError):
            self._run(document=999999)

    def test_adopt_orphans_enqueues_files_without_rows(self):
        path = os.path.join(self.kb_root, 'orphan.txt')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write('孤儿')
        stamp = 1000000
        os.utime(path, (stamp, stamp))
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            out, _err = self._run(adopt_orphans=True)
        self.assertIn('adopted 1 orphan', out)
        self.assertEqual(KBDocument.objects.count(), 1)
        self.assertEqual(KBDocument.objects.first().status, IndexStatus.COMPLETED)

    def test_once_and_loop_are_mutually_exclusive(self):
        with self.assertRaises(CommandError):
            self._run(once=True, loop=True)

    def test_loop_runs_multiple_passes(self):
        self._pending('a.txt')
        calls = {'n': 0}

        def stop_after_two(_seconds):
            calls['n'] += 1
            if calls['n'] >= 2:
                raise KeyboardInterrupt

        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts), \
                mock.patch('hongwen.management.commands.index_kb.time.sleep', side_effect=stop_after_two):
            with self.assertRaises(KeyboardInterrupt):
                self._run(loop=True, interval=0)
        self.assertEqual(calls['n'], 2)

    def test_heartbeat_keeps_lease_across_documents(self):
        self._pending('a.txt', '一')
        self._pending('b.txt', '二')
        held = {}

        def check_lease_on_second(texts):
            if '二' in ''.join(texts):
                held['lease'] = cache.get(INDEX_LOCK_KEY)
            return stub_embed_texts(texts)

        with mock.patch.object(ingest, 'embed_texts', side_effect=check_lease_on_second):
            self._run()
        self.assertIsNotNone(held['lease'])
