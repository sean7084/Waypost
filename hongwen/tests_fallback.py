"""Fallback must actually happen.

The Arrearage outage reached users because an error arriving inside an HTTP-200 stream
was yielded as a chunk. That set yielded_any=True in stream_chat_completion_with_fallback,
which deliberately refuses to retry mid-stream - so the backup model was never tried and
the raw provider error was forwarded to the customer.
"""
from __future__ import annotations

import json
from unittest import mock

from django.test import SimpleTestCase

from hongwen.services.llm.dashscope_client import _stream_error_detail as ds_detail
from hongwen.services.llm.volcengine_client import _stream_error_detail as volc_detail


class StreamErrorDetectionTests(SimpleTestCase):
    def test_dashscope_error_object_is_detected(self):
        self.assertIsNotNone(ds_detail({'error': {'code': 'Arrearage', 'message': 'overdue'}}))
        self.assertIn('Arrearage', ds_detail({'error': {'code': 'Arrearage', 'message': 'overdue'}}))

    def test_dashscope_top_level_code_message_is_detected(self):
        self.assertIsNotNone(ds_detail({'code': 'Arrearage', 'message': 'account overdue'}))

    def test_dashscope_plain_error_string_is_detected(self):
        self.assertEqual(ds_detail({'error': 'boom'}), 'boom')

    def test_normal_content_chunk_is_not_an_error(self):
        self.assertIsNone(ds_detail({'choices': [{'delta': {'content': 'hi'}}]}))
        self.assertIsNone(ds_detail({'choices': []}))

    def test_non_dict_is_ignored(self):
        self.assertIsNone(ds_detail('text'))
        self.assertIsNone(ds_detail(None))

    def test_volcengine_error_event_is_detected(self):
        self.assertIsNotNone(volc_detail('error', {'error': {'message': 'nope'}}))
        self.assertIsNotNone(volc_detail('message', {'error': 'boom'}))
        self.assertIsNone(volc_detail('response.output_text.delta', {'delta': {'text': 'hi'}}))


class StreamFallbackTests(SimpleTestCase):
    """The whole point: an error chunk must not count as produced content."""

    PRIMARY = 'dashscope/qwen-plus'
    BACKUP = 'dashscope/qwen-turbo'

    def _run(self, primary_chunks, primary_raises, backup_chunks):
        from hongwen.services.llm import provider_router

        def dispatch(*, model_ref, **kwargs):
            name = model_ref.qualified_name
            if name == self.PRIMARY:
                for chunk in primary_chunks:
                    yield chunk
                if primary_raises:
                    raise RuntimeError('DashScope stream error: Arrearage: overdue')
                return
            assert name == self.BACKUP, f'unexpected dispatch target {name}'
            for chunk in backup_chunks:
                yield chunk

        with mock.patch.object(provider_router, '_dispatch_stream_chat_completion', side_effect=dispatch):
            return list(provider_router.stream_chat_completion_with_fallback(
                primary_model=self.PRIMARY, fallback_model=self.BACKUP,
                messages=[{'role': 'user', 'content': 'x'}],
            ))

    def test_error_before_any_content_falls_back(self):
        out = self._run([], True, [{'choices': [{'delta': {'content': 'backup answer'}}]}])
        self.assertEqual(out[0]['choices'][0]['delta']['content'], 'backup answer')
        self.assertEqual(out[0]['_model_used'], self.BACKUP)

    def test_content_then_error_does_not_retry_mid_stream(self):
        from hongwen.services.llm import provider_router

        def primary(*, model_ref, **kwargs):
            if model_ref.qualified_name == self.PRIMARY:
                yield {'choices': [{'delta': {'content': 'a'}}]}
                raise RuntimeError('stream error after content')
            yield {'choices': [{'delta': {'content': 'should not be reached'}}]}

        with mock.patch.object(provider_router, '_dispatch_stream_chat_completion', side_effect=primary):
            gen = provider_router.stream_chat_completion_with_fallback(
                primary_model=self.PRIMARY, fallback_model=self.BACKUP, messages=[],
            )
            self.assertEqual(next(gen)['_model_used'], self.PRIMARY)
            with self.assertRaises(RuntimeError):
                next(gen)

    def test_identical_backup_does_not_loop(self):
        from hongwen.services.llm import provider_router
        with mock.patch.object(
            provider_router, '_dispatch_stream_chat_completion',
            side_effect=RuntimeError('down'),
        ) as dispatch:
            with self.assertRaises(RuntimeError):
                list(provider_router.stream_chat_completion_with_fallback(
                    primary_model=self.PRIMARY, fallback_model=self.PRIMARY, messages=[],
                ))
            self.assertEqual(dispatch.call_count, 1)


class ArrearageReplayTests(SimpleTestCase):
    """Replay the outage through the real client generator and the real router.

    Only the HTTP transport is faked, so this fails if the client stops raising on
    an in-band error chunk - the pre-fix behaviour that let Arrearage reach users.
    """

    PRIMARY = 'dashscope/qwen-plus'
    BACKUP = 'dashscope/qwen-turbo'

    class _FakeResponse:
        status_code = 200

        def __init__(self, lines):
            self._lines = lines

        def iter_lines(self, decode_unicode=True):
            return iter(self._lines)

        def close(self):
            pass

        def raise_for_status(self):
            pass

    class _FakeSession:
        def __init__(self, responses):
            self._responses = responses

        def post(self, url, *, json, **kwargs):
            lines = self._responses[json['model']]
            return ArrearageReplayTests._FakeResponse(lines)

    def _replay(self, error_lines):
        from hongwen.services.llm import dashscope_client, provider_router

        responses = {
            'qwen-plus': error_lines,
            'qwen-turbo': ['data: ' + json.dumps({'choices': [{'delta': {'content': 'backup says hi'}}]})],
        }
        with mock.patch.object(dashscope_client, '_get_session', return_value=self._FakeSession(responses)), \
             mock.patch.object(dashscope_client, '_require_api_key', return_value='k'):
            return list(provider_router.stream_chat_completion_with_fallback(
                primary_model=self.PRIMARY, fallback_model=self.BACKUP,
                messages=[{'role': 'user', 'content': 'x'}],
            ))

    def test_arrearage_sse_object_triggers_the_backup_model(self):
        out = self._replay(['data: ' + json.dumps({'error': {'code': 'Arrearage', 'message': 'account overdue'}})])
        self.assertEqual(out[0]['choices'][0]['delta']['content'], 'backup says hi')
        self.assertEqual(out[0]['_model_used'], self.BACKUP)

    def test_arrearage_json_body_without_sse_prefix_triggers_the_backup_model(self):
        out = self._replay([json.dumps({'code': 'Arrearage', 'message': 'overdue', 'request_id': 'r1'})])
        self.assertEqual(out[0]['_model_used'], self.BACKUP)

    def test_no_chunk_carries_the_provider_error(self):
        out = self._replay(['data: ' + json.dumps({'error': {'code': 'Arrearage', 'message': 'overdue'}})])
        self.assertNotIn('Arrearage', json.dumps(out, ensure_ascii=False))


class TriageFallbackTests(SimpleTestCase):
    def test_triage_uses_the_fallback_helper_with_both_models(self):
        from hongwen.services.triage import engine
        with mock.patch.object(engine, 'chat_completion_with_fallback',
                               return_value={'choices': [{'message': {'content': '{"a":1}'}}]}) as call:
            result = engine._chat_json([{'role': 'user', 'content': 'x'}])
        self.assertEqual(result, {'a': 1})
        kwargs = call.call_args.kwargs
        self.assertTrue(kwargs['primary_model'])
        self.assertTrue(kwargs['fallback_model'])


class KnowledgeBaseFailureTests(SimpleTestCase):
    def test_search_failure_is_reported_not_swallowed(self):
        from hongwen.services.llm import orchestrator
        with mock.patch.object(orchestrator, 'search_kb', side_effect=RuntimeError('Arrearage')):
            passages, unavailable = orchestrator._search_knowledge_base(
                query='x', customer_id=None, top_k=5,
            )
        self.assertEqual(passages, [])
        self.assertTrue(unavailable)

    def test_successful_search_is_not_flagged(self):
        from hongwen.services.llm import orchestrator
        with mock.patch.object(orchestrator, 'search_kb', return_value=[{'source': 'a'}]):
            passages, unavailable = orchestrator._search_knowledge_base(
                query='x', customer_id=None, top_k=5,
            )
        self.assertEqual(passages, [{'source': 'a'}])
        self.assertFalse(unavailable)

    def test_meta_only_carries_the_flag_when_unavailable(self):
        from hongwen.services.llm import orchestrator
        with mock.patch.object(orchestrator, 'load_prompt_pack', return_value=mock.Mock(pack_name='p')):
            clean = orchestrator._build_reply_meta(
                knowledge_base=[], kb_attachments=[], primary_model='a/b', fallback_model='c/d')
            broken = orchestrator._build_reply_meta(
                knowledge_base=[], kb_attachments=[], primary_model='a/b', fallback_model='c/d',
                kb_unavailable=True)
        self.assertNotIn('kb_unavailable', clean)
        self.assertTrue(broken['kb_unavailable'])
