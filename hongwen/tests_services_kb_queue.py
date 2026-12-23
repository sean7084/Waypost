"""Service tests: the asynchronous KB index queue (enqueue / claim / index)."""
import os
import tempfile
import time
from datetime import timedelta
from unittest import mock

from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from hongwen.models import IndexStatus, KBChunk, KBDocument
from hongwen.services.kb import ingest
from hongwen.services_testing import stub_embed_texts


class _KbQueueMixin:
    def setUp(self):
        super().setUp()
        self.kb_root = tempfile.mkdtemp(prefix='hongwen-queue-kb-')
        self.private_root = tempfile.mkdtemp(prefix='hongwen-queue-private-')
        ov = override_settings(HONGWEN_KB_SOURCES_DIR=self.kb_root, HONGWEN_PRIVATE_MEDIA_ROOT=self.private_root)
        ov.enable()
        self.addCleanup(ov.disable)

    def _write_source(self, name, text):
        path = os.path.join(self.kb_root, name)
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(text)
        return path

    def _pending(self, name, text=None):
        path = self._write_source(name, text if text is not None else f'内容 {name}')
        return ingest.enqueue_document(path)


class EnqueueTests(_KbQueueMixin, TestCase):
    def test_enqueue_creates_pending_row_without_loading_or_embedding(self):
        path = self._write_source('manual.txt', '路由器亮红灯先检查电源适配器。')
        with mock.patch.object(ingest, 'load_knowledge_base_document', side_effect=AssertionError('must not load')), \
                mock.patch.object(ingest, 'embed_texts', side_effect=AssertionError('must not embed')):
            doc = ingest.enqueue_document(path)
        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.PENDING)
        self.assertEqual(doc.source_type, 'txt')
        self.assertEqual(len(doc.content_hash), 64)
        self.assertEqual(KBChunk.objects.count(), 0)

    def test_enqueue_short_circuits_unchanged_completed_document(self):
        path = self._write_source('manual.txt', '内容')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            doc = ingest.ingest_one(path)
        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.COMPLETED)
        with mock.patch.object(ingest, 'embed_texts', side_effect=AssertionError('must not re-embed')):
            again = ingest.enqueue_document(path)
        self.assertEqual(again.pk, doc.pk)
        self.assertEqual(again.status, IndexStatus.COMPLETED)

    def test_enqueue_requeues_failed_document(self):
        path = self._write_source('manual.txt', '内容')
        doc = ingest.enqueue_document(path)
        KBDocument.objects.filter(pk=doc.pk).update(status=IndexStatus.FAILED, index_error='boom')
        requeued = ingest.enqueue_document(path)
        self.assertEqual(requeued.status, IndexStatus.PENDING)
        self.assertEqual(requeued.index_error, '')

    def test_enqueue_existing_document_moves_path_and_deletes_old_file(self):
        old = self._write_source('old.txt', '旧内容')
        new = self._write_source('new.txt', '新内容完全不同')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            doc = ingest.ingest_one(old)
        self.assertTrue(os.path.exists(old))
        requeued = ingest.enqueue_document(new, existing_document=doc)
        self.assertEqual(getattr(requeued, 'path'), 'new.txt')
        self.assertEqual(requeued.status, IndexStatus.PENDING)
        self.assertFalse(os.path.exists(old))

    def test_keep_both_creates_two_rows_with_distinct_paths(self):
        first = self._pending('a.txt', '同样内容')
        second = self._pending('b.txt', '同样内容')
        self.assertNotEqual(first.pk, second.pk)
        self.assertNotEqual(getattr(first, 'path'), getattr(second, 'path'))

    def test_retry_document_requeues_completed_row_unconditionally(self):
        path = self._write_source('a.txt', '内容')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            doc = ingest.ingest_one(path)
        self.assertEqual(doc.status, IndexStatus.COMPLETED)
        again = ingest.retry_document(document=doc)
        self.assertEqual(again.pk, doc.pk)
        self.assertEqual(again.status, IndexStatus.PENDING)

    def test_list_and_preview_expose_status_fields(self):
        doc = self._pending('a.txt')
        listed = ingest.list_customer_documents(customer_id=None)
        self.assertEqual(listed[0]['status'], IndexStatus.PENDING)
        for key in ('index_error', 'queued_at', 'index_started_at', 'index_completed_at'):
            self.assertIn(key, listed[0])
        preview = ingest.get_document_preview(customer_id=None, document_id=doc.pk)
        self.assertEqual(preview['status'], IndexStatus.PENDING)
        self.assertIn('index_error', preview)


class AdoptOrphanTests(_KbQueueMixin, TestCase):
    def test_adopt_skips_rowed_fresh_and_duplicate_hash_files(self):
        old = time.time() - 3600
        rowed = self._write_source('rowed.txt', '已有行')
        self._write_source('fresh.txt', '刚写入')          # mtime now: still being written
        dup_a = self._write_source('dup_a.txt', '相同内容')
        dup_b = self._write_source('dup_b.txt', '相同内容')
        orphan = self._write_source('orphan.txt', '孤儿内容')
        for path in (rowed, dup_a, dup_b, orphan):
            os.utime(path, (old, old))
        KBDocument.objects.create(
            path='rowed.txt', source_type='txt', content_hash=ingest.sha256_file(rowed),
            status=IndexStatus.COMPLETED,
        )

        adopted = ingest.adopt_orphan_sources(min_age_seconds=60)

        self.assertEqual(adopted, 2)
        paths = set(KBDocument.objects.values_list('path', flat=True))
        self.assertEqual(paths, {'rowed.txt', 'dup_a.txt', 'orphan.txt'})


class ClaimTests(_KbQueueMixin, TestCase):
    def test_claim_next_is_fifo_by_queued_at(self):
        first = self._pending('a.txt')
        second = self._pending('b.txt')
        KBDocument.objects.filter(pk=first.pk).update(queued_at=timezone.now() - timedelta(minutes=5))

        claimed = ingest.claim_next_document()
        self.assertEqual(claimed.pk, first.pk)
        self.assertEqual(claimed.status, IndexStatus.INDEXING)
        self.assertIsNotNone(claimed.index_started_at)

        self.assertEqual(ingest.claim_next_document().pk, second.pk)
        self.assertIsNone(ingest.claim_next_document())

    def test_claim_document_returns_false_when_already_claimed(self):
        doc = self._pending('a.txt')
        KBDocument.objects.filter(pk=doc.pk).update(
            status=IndexStatus.INDEXING, index_started_at=timezone.now(),
        )
        self.assertFalse(ingest.claim_document(document=doc))

    def test_stale_indexing_row_is_reclaimed(self):
        doc = self._pending('a.txt')
        KBDocument.objects.filter(pk=doc.pk).update(
            status=IndexStatus.INDEXING,
            index_started_at=timezone.now() - timedelta(seconds=7200),
        )
        claimed = ingest.claim_next_document(reclaim_after_seconds=3600)
        self.assertEqual(claimed.pk, doc.pk)
        self.assertEqual(claimed.status, IndexStatus.INDEXING)

    def test_fresh_indexing_row_is_not_reclaimed(self):
        doc = self._pending('a.txt')
        KBDocument.objects.filter(pk=doc.pk).update(
            status=IndexStatus.INDEXING, index_started_at=timezone.now(),
        )
        self.assertIsNone(ingest.claim_next_document(reclaim_after_seconds=3600))

    def test_claim_bumps_updated_at(self):
        doc = self._pending('a.txt')
        stale = timezone.now() - timedelta(days=1)
        KBDocument.objects.filter(pk=doc.pk).update(updated_at=stale)
        ingest.claim_document(document=doc)
        current = KBDocument.objects.get(pk=doc.pk)
        self.assertGreater(current.updated_at, stale + timedelta(minutes=1))


class IndexDocumentTests(_KbQueueMixin, TestCase):
    def _claimed(self, name='manual.txt', text='路由器亮红灯先检查电源适配器。'):
        doc = self._pending(name, text)
        ingest.claim_document(document=doc)
        return doc

    def test_index_document_requires_claimed_row(self):
        doc = self._pending('a.txt')
        self.assertFalse(ingest.index_document(doc))

    def test_index_document_writes_chunks_and_completes(self):
        doc = self._claimed()
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts) as fake:
            self.assertTrue(ingest.index_document(doc))
        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.COMPLETED)
        self.assertIsNotNone(doc.index_completed_at)
        self.assertGreater(KBChunk.objects.filter(document=doc).count(), 0)
        self.assertTrue(fake.called)

    def test_delete_mid_flight_discards_work(self):
        doc = self._claimed()
        real_load = ingest.load_knowledge_base_document

        def load_and_delete(path):
            KBDocument.objects.filter(pk=doc.pk).delete()
            return real_load(path)

        with mock.patch.object(ingest, 'load_knowledge_base_document', side_effect=load_and_delete), \
                mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            self.assertFalse(ingest.index_document(doc))
        self.assertEqual(KBChunk.objects.count(), 0)

    def test_replace_mid_flight_discards_stale_work(self):
        doc = self._claimed()
        real_load = ingest.load_knowledge_base_document

        def load_and_replace(path):
            ingest.enqueue_document(path, existing_document=doc, force=True)
            return real_load(path)

        with mock.patch.object(ingest, 'load_knowledge_base_document', side_effect=load_and_replace), \
                mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            self.assertFalse(ingest.index_document(doc))
        self.assertEqual(KBChunk.objects.count(), 0)
        self.assertEqual(KBDocument.objects.get(pk=doc.pk).status, IndexStatus.PENDING)

    def test_failed_index_keeps_prior_chunks(self):
        path = self._write_source('manual.txt', '内容')
        with mock.patch.object(ingest, 'embed_texts', side_effect=stub_embed_texts):
            doc = ingest.ingest_one(path)
        prior_chunks = KBChunk.objects.filter(document=doc).count()
        self.assertGreater(prior_chunks, 0)

        ingest.retry_document(document=doc)
        ingest.claim_document(document=doc)
        with mock.patch.object(ingest, 'embed_texts', side_effect=RuntimeError('provider down')):
            with self.assertRaises(RuntimeError):
                ingest.index_document(doc)
        ingest.mark_document_failed(document=doc, error='provider down')

        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.FAILED)
        self.assertIn('provider down', doc.index_error)
        self.assertEqual(KBChunk.objects.filter(document=doc).count(), prior_chunks)


class RequeueMigrationTests(TestCase):
    def test_requeue_existing_marks_every_row_pending(self):
        import importlib

        from django.apps import apps

        migration = importlib.import_module('hongwen.migrations.0010_requeue_existing_kbdocuments')
        doc = KBDocument.objects.create(
            path='legacy.txt', source_type='txt', content_hash='x' * 64, status=IndexStatus.COMPLETED,
        )
        migration.requeue_existing(apps, None)
        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.PENDING)
        self.assertIsNotNone(doc.queued_at)


class EmbedTransactionTests(_KbQueueMixin, TransactionTestCase):
    """TransactionTestCase: TestCase's own atomic wrapper would mask the check."""

    def test_embed_runs_outside_a_transaction(self):
        from django.db import connection

        doc = self._pending('manual.txt', '路由器亮红灯先检查电源适配器。')
        ingest.claim_document(document=doc)
        seen = {}

        def fake_embed(texts):
            seen['in_atomic'] = connection.in_atomic_block
            return stub_embed_texts(texts)

        with mock.patch.object(ingest, 'embed_texts', side_effect=fake_embed):
            ingest.index_document(doc)
        self.assertFalse(seen['in_atomic'])
