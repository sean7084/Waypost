"""Service tests: the guided-triage engine end to end (seed, branches, assets).

Ported from helpdesk/backend/tests/test_triage_engine.py (engine-level cases).
The model boundary is stubbed at the triage import sites with topic-dimension
embeddings and keyword classification, so no provider key is needed.
"""
import os
import tempfile
import uuid
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from companies.models import Company
from hongwen.models import (
    TriageAsset, TriagePlaybook, TriageSession, TriageStep, HongwenProfile, UploadFile,
)
from hongwen.services.triage import engine, media, seed
from hongwen.services.triage.assets import asset_exists, asset_relative_path
from hongwen.services_testing import triage_chat_completion, triage_vector

User = get_user_model()


class _TriageMixin:
    def setUp(self):
        super().setUp()
        self.private_root = tempfile.mkdtemp(prefix='hongwen-triage-')
        ov = override_settings(HONGWEN_PRIVATE_MEDIA_ROOT=self.private_root)
        ov.enable()
        self.addCleanup(ov.disable)

        self.customer = Company.objects.create(name='Acme', code='ACME', tags=[Company.HONGWEN_CUSTOMER])
        self.user = User.objects.create_user(username='triage-user', password='pw')
        HongwenProfile.objects.create(user=self.user, external_id='triage-user', customer=self.customer)

        p1 = mock.patch.object(engine, 'embed_query', side_effect=triage_vector)
        p2 = mock.patch.object(seed, 'embed_query', side_effect=triage_vector)
        p3 = mock.patch.object(engine, 'chat_completion_with_fallback', side_effect=triage_chat_completion)
        for p in (p1, p2, p3):
            p.start()
            self.addCleanup(p.stop)

        seed.seed(customer_id=None)

    def _start(self, text='我的 iPad 突然上不了网了'):
        session_id = f'triage_{uuid.uuid4().hex[:8]}'
        return session_id, engine.start_or_advance(user=self.user, session_id=session_id, user_text=text)

    def _answer(self, session_id, value):
        turn = engine.start_or_advance(user=self.user, session_id=session_id, user_text=value, quick_value=value)
        self.assertIsNotNone(turn, f'flow ended earlier than expected at {value!r}')
        return turn


class SeedTests(_TriageMixin, TestCase):
    def test_seed_loads_assets_playbook_and_steps(self):
        self.assertEqual(TriageAsset.objects.count(), len(seed.ASSETS))
        playbook = TriagePlaybook.objects.get(slug='no-internet')
        self.assertEqual(playbook.slug, 'no-internet')
        self.assertTrue(playbook.is_active)
        self.assertIsNotNone(playbook.embedding)
        self.assertEqual(TriageStep.objects.filter(playbook=playbook).count(), len(seed.PLAYBOOKS[0]['steps']))
        asset = TriageAsset.objects.get(asset_key='ios_wifi_settings')
        self.assertGreater(asset.width, 0)
        self.assertGreater(asset.height, 0)
        black_screen = TriagePlaybook.objects.get(slug='black-screen')
        self.assertIsNotNone(black_screen.embedding)
        self.assertIsNone(black_screen.customer_id)

    def test_seed_materializes_screenshots_to_storage(self):
        for entry in seed.ASSETS:
            self.assertTrue(asset_exists(asset_relative_path(entry['filename'])))

    def test_reseed_is_idempotent(self):
        seed.seed(customer_id=None)
        self.assertEqual(TriagePlaybook.objects.count(), len(seed.PLAYBOOKS))
        self.assertEqual(TriageAsset.objects.count(), len(seed.ASSETS))


class EngineFlowTests(_TriageMixin, TestCase):
    def test_intake_step_asks_for_device(self):
        _, turn = self._start()
        self.assertIsNotNone(turn)
        triage = turn.meta['triage']
        self.assertEqual(triage['playbook_slug'], 'no-internet')
        self.assertEqual(triage['kind'], 'intake_device')
        self.assertEqual(triage['step_index'], 0)
        self.assertEqual([r['value'] for r in turn.quick_replies], ['ios', 'windows', 'printer', 'other'])
        self.assertTrue(turn.reply_text.strip())
        self.assertEqual(turn.attachments, [])

    def test_ios_branch_walks_to_resolved_end(self):
        session_id, _ = self._start()
        kinds = [self._answer(session_id, v).meta['triage']['kind'] for v in ('ios', 'connected', 'ok')]
        session = TriageSession.objects.get(session_id=session_id)
        self.assertEqual(kinds, ['check', 'check', 'end'])
        self.assertEqual(session.current_step_index, 10)
        self.assertEqual(session.status, 'resolved')

    def test_step_screenshot_protected_url_and_caption(self):
        session_id, _ = self._start(text='iPad 上不了网')
        turn = self._answer(session_id, 'ios')
        self.assertEqual(turn.meta['triage']['step_index'], 1)
        attachment = turn.attachments[0]
        self.assertEqual(attachment['type'], 'image')
        self.assertTrue(attachment['url'].startswith('/api/uploads/triage_assets/'))
        self.assertIn('ios_wifi_settings', attachment['url'])
        self.assertEqual(turn.meta['image_paths'], [attachment['path']])
        expected = next(e for e in seed.ASSETS if e['asset_key'] == 'ios_wifi_settings')
        self.assertEqual(attachment['caption'], expected['caption_zh'])
        self.assertTrue(asset_exists(attachment['path']))

    def test_printer_branch_escalates(self):
        session_id, _ = self._start(text='收银打印机连不上网')
        kinds = []
        turn = None
        for value in ('printer', 'ok', 'unsolved'):
            turn = self._answer(session_id, value)
            kinds.append(turn.meta['triage']['kind'])
        session = TriageSession.objects.get(session_id=session_id)
        self.assertEqual(kinds, ['check', 'solution', 'escalate'])
        self.assertEqual(session.status, 'resolved')
        self.assertEqual([r['value'] for r in turn.quick_replies], ['restart'])
        self.assertIn('4008383636', turn.reply_text)

    def test_answers_and_position_persisted(self):
        session_id, _ = self._start(text='Windows 电脑上不了网')
        self._answer(session_id, 'windows')
        session = TriageSession.objects.get(session_id=session_id)
        self.assertEqual(session.current_step_index, 4)
        self.assertEqual(session.answers_json['device'], 'windows')
        self.assertEqual(session.answers_json['0'], 'windows')

    def test_restart_chip_reopens_finished_flow(self):
        session_id, _ = self._start()
        for value in ('ios', 'connected', 'ok'):
            turn = self._answer(session_id, value)
        self.assertEqual(turn.meta['triage']['kind'], 'end')
        restarted = self._answer(session_id, 'restart')
        self.assertEqual(restarted.meta['triage']['kind'], 'intake_device')
        self.assertEqual(restarted.meta['triage']['step_index'], 0)

    def test_unrelated_message_defers_to_rag(self):
        _, turn = self._start(text='今天天气怎么样')
        self.assertIsNone(turn)
        self.assertEqual(TriageSession.objects.count(), 0)

    def test_free_text_on_finished_flow_falls_through(self):
        session_id, _ = self._start()
        for value in ('ios', 'connected', 'ok'):
            self._answer(session_id, value)
        # Free text (no quick_value) on a resolved flow must not advance it.
        turn = engine.start_or_advance(user=self.user, session_id=session_id, user_text='今天天气怎么样')
        self.assertIsNone(turn)


class MatchAndAnswerTests(_TriageMixin, TestCase):
    def test_match_playbook_above_threshold(self):
        result = engine.match_playbook(query='设备上不了网', customer_id=self.customer.id)
        self.assertIsNotNone(result)
        playbook, score = result
        self.assertEqual(playbook.slug, 'no-internet')
        self.assertGreaterEqual(score, engine.MATCH_THRESHOLD)

    def test_match_playbook_unrelated_below_threshold(self):
        self.assertIsNone(engine.match_playbook(query='完全无关的烹饪食谱内容', customer_id=self.customer.id))

    def test_match_playbook_empty_query(self):
        self.assertIsNone(engine.match_playbook(query='   ', customer_id=self.customer.id))

    def test_match_playbook_uses_preset_vector_without_embedding(self):
        vec = triage_vector('设备上不了网')
        with mock.patch.object(engine, 'embed_query') as emb:
            result = engine.match_playbook(
                query='设备上不了网', customer_id=self.customer.id, query_vector=vec)
        self.assertIsNotNone(result)
        emb.assert_not_called()

    def test_extract_answer_local_value(self):
        step = TriageStep.objects.get(playbook__slug='no-internet', step_index=1)
        self.assertEqual(engine.extract_answer(step=step, user_text='connected'), 'connected')

    def test_extract_answer_label_substring(self):
        step = TriageStep.objects.get(playbook__slug='no-internet', step_index=1)
        self.assertEqual(engine.extract_answer(step=step, user_text='已连接'), 'connected')

    def test_extract_answer_default_fallback(self):
        step = TriageStep.objects.get(playbook__slug='no-internet', step_index=1)
        # The stub classifier answers "default" for the 可选答案 prompt.
        self.assertEqual(engine.extract_answer(step=step, user_text='某种无法归类的回答'), 'default')

    def test_classify_intake_detects_device(self):
        result = engine.classify_intake(query='我的 iPad 上不了网', customer_id=self.customer.id)
        self.assertEqual(result['playbook_slug'], 'no-internet')
        self.assertEqual(result['device'], 'ios')

    def test_classify_intake_small_talk_empty_slug(self):
        result = engine.classify_intake(query='今天天气怎么样', customer_id=self.customer.id)
        self.assertEqual(result['playbook_slug'], '')


class MediaAnswerTests(_TriageMixin, TestCase):
    def _at_solution_step(self):
        session_id, _ = self._start(text='Windows 电脑上不了网')
        self._answer(session_id, 'windows')
        self._answer(session_id, 'warn')
        return session_id

    @staticmethod
    def _mixed_payload():
        return {'type': 'mixed', 'content': {'image_file_ids': ['img1'], 'audio_file_id': 'aud1'}}

    def _make_image_upload(self, file_id='img1'):
        UploadFile.objects.create(
            user=self.user, file_type='image', file='t/x.jpg',
            original_filename='x.jpg', file_id=file_id, mime_type='image/jpeg',
        )

    def test_media_confident_answer_advances(self):
        session_id = self._at_solution_step()
        with mock.patch.object(engine, 'media_answer', return_value='unsolved'):
            turn = engine.advance_with_media(
                user=self.user, session_id=session_id, payload=self._mixed_payload())
        session = TriageSession.objects.get(session_id=session_id)
        self.assertIsNotNone(turn)
        self.assertEqual(turn.meta['triage']['kind'], 'escalate')
        self.assertEqual(session.status, 'resolved')
        self.assertEqual(session.answers_json['6'], 'unsolved')

    def test_media_uncertain_holds_round(self):
        session_id = self._at_solution_step()
        with mock.patch.object(engine, 'media_answer', return_value=None):
            turn = engine.advance_with_media(
                user=self.user, session_id=session_id, payload=self._mixed_payload())
        session = TriageSession.objects.get(session_id=session_id)
        self.assertEqual(session.status, 'in_progress')
        self.assertEqual(session.current_step_index, 6)
        self.assertEqual([r['value'] for r in turn.quick_replies], ['solved', 'unsolved'])
        self.assertEqual(turn.meta['triage']['status'], 'in_progress')
        self.assertIn('收到你的照片/语音', turn.reply_text)

    def test_media_answer_vision_classifies_branch(self):
        step = TriageStep.objects.get(playbook__slug='no-internet', step_index=4)
        self._make_image_upload()
        payload = {'type': 'image', 'content': {'file_id': 'img1'}}
        response = {'choices': [{'message': {'content': '{"answer": "warn"}'}}]}
        with mock.patch.object(media, 'materialize_upload_to_tempfile', return_value=tempfile.mktemp()), \
             mock.patch.object(media, 'encode_image_as_data_url', return_value=('image/jpeg', 'data:x')), \
             mock.patch.object(media, 'chat_completion_with_fallback', return_value=response):
            self.assertEqual(media.media_answer(user=self.user, step=step, payload=payload), 'warn')
        default_response = {'choices': [{'message': {'content': '{"answer": "default"}'}}]}
        with mock.patch.object(media, 'materialize_upload_to_tempfile', return_value=tempfile.mktemp()), \
             mock.patch.object(media, 'encode_image_as_data_url', return_value=('image/jpeg', 'data:x')), \
             mock.patch.object(media, 'chat_completion_with_fallback', return_value=default_response):
            self.assertIsNone(media.media_answer(user=self.user, step=step, payload=payload))

    def test_media_default_classification_holds(self):
        session_id = self._at_solution_step()
        self._make_image_upload()
        default_response = {'choices': [{'message': {'content': '{"answer": "default"}'}}]}
        with mock.patch.object(media, 'materialize_upload_to_tempfile', return_value=tempfile.mktemp()), \
             mock.patch.object(media, 'encode_image_as_data_url', return_value=('image/jpeg', 'data:x')), \
             mock.patch.object(media, 'chat_completion_with_fallback', return_value=default_response):
            turn = engine.advance_with_media(
                user=self.user, session_id=session_id, payload=self._mixed_payload())
        session = TriageSession.objects.get(session_id=session_id)
        self.assertEqual(session.status, 'in_progress')
        self.assertEqual(session.current_step_index, 6)
        self.assertIn('收到你的照片/语音', turn.reply_text)

    def test_media_without_session_falls_through(self):
        turn = engine.advance_with_media(
            user=self.user, session_id='brand_new_session', payload=self._mixed_payload())
        self.assertIsNone(turn)

    def test_run_triage_turn_routes_media(self):
        from hongwen.services import chat
        session_id = self._at_solution_step()
        sentinel = object()
        with mock.patch.object(chat, 'advance_with_media', return_value=sentinel) as adv:
            result = chat.run_triage_turn(
                user=self.user, session_id=session_id,
                payload=self._mixed_payload(), user_input_text='')
        self.assertIs(result, sentinel)
        adv.assert_called_once()
        with mock.patch.object(chat, 'advance_with_media') as adv, \
             mock.patch.object(chat, 'start_or_advance', return_value=None) as soa:
            chat.run_triage_turn(
                user=self.user, session_id=session_id,
                payload={'type': 'text', 'content': {'text': 'hello'}}, user_input_text='hello')
        adv.assert_not_called()
        soa.assert_called_once()

    def test_has_media_detection(self):
        self.assertTrue(media.has_media({'type': 'image', 'content': {'file_id': 'a'}}))
        self.assertTrue(media.has_media({'type': 'audio', 'content': {'audio_file_id': 'a'}}))
        self.assertTrue(media.has_media(
            {'type': 'mixed', 'content': {'image_file_ids': ['a'], 'audio_file_id': 'b'}}))
        self.assertFalse(media.has_media({'type': 'text', 'content': {'text': 'hi'}}))
        self.assertFalse(media.has_media({'type': 'mixed', 'content': {'text': 'only text'}}))


class BlackScreenBreakTests(_TriageMixin, TestCase):
    def test_black_screen_playbook_asks_device_first(self):
        playbook = TriagePlaybook.objects.get(slug='black-screen')
        step0 = TriageStep.objects.get(playbook=playbook, step_index=0)
        self.assertEqual(step0.kind, 'intake_device')
        self.assertEqual([r['value'] for r in step0.quick_replies_json], ['windows', 'mobile', 'other'])
        # Unknown / other answers go to a device-agnostic generic check, never the printer branch.
        self.assertEqual(step0.branch_map_json['default'], 7)
        generic = TriageStep.objects.get(playbook=playbook, step_index=7)
        self.assertIsNone(generic.device_scope)

    def test_black_screen_starts_and_escalates_with_hotline(self):
        session_id, turn = self._start(text='店里的收银机黑屏了')
        self.assertIsNotNone(turn)
        triage = turn.meta['triage']
        self.assertEqual(triage['playbook_slug'], 'black-screen')
        self.assertEqual(triage['kind'], 'intake_device')
        turn = self._answer(session_id, 'windows')
        self.assertEqual(turn.meta['triage']['kind'], 'check')
        self.assertEqual(turn.meta['triage']['step_index'], 1)
        turn = self._answer(session_id, 'host_on')
        self.assertEqual(turn.meta['triage']['step_index'], 2)
        turn = self._answer(session_id, 'unsolved')
        self.assertEqual(turn.meta['triage']['kind'], 'escalate')
        self.assertIn('4008383636', turn.reply_text)

    def test_black_screen_other_device_uses_generic_branch(self):
        session_id, _ = self._start(text='黑屏了')
        turn = self._answer(session_id, 'other')
        self.assertEqual(turn.meta['triage']['playbook_slug'], 'black-screen')
        self.assertEqual(turn.meta['triage']['step_index'], 7)
        self.assertEqual(turn.meta['triage']['kind'], 'check')

    def test_media_turn_without_round_falls_through_to_intake(self):
        from hongwen.services import chat
        payload = {'type': 'audio', 'content': {'audio_file_id': 'aud1', 'text': '我的电脑黑屏了'}}
        turn = chat.run_triage_turn(
            user=self.user, session_id=f'triage_{uuid.uuid4().hex[:8]}',
            payload=payload, user_input_text='我的电脑黑屏了')
        self.assertIsNotNone(turn)
        self.assertEqual(turn.meta['triage']['playbook_slug'], 'black-screen')
        self.assertEqual(turn.meta['triage']['kind'], 'intake_device')

    def test_defensive_fallback_uses_hotline(self):
        playbook = TriagePlaybook.objects.create(
            slug='tmp-branch', title_zh='临时', symptom_summary_zh='临时',
            customer_id=None, is_active=True, embedding=[0.0] * 16,
        )
        TriageStep.objects.create(
            playbook=playbook, step_index=0, kind='check', prompt_zh='继续？',
            quick_replies_json=[{'label_zh': '是', 'value': 'go'}],
            branch_map_json={'go': 99, 'default': 0},
        )
        TriageSession.objects.create(
            user=self.user, session_id='tmp_branch_session', playbook=playbook,
            current_step_index=0, answers_json={}, status='in_progress',
        )
        turn = engine.start_or_advance(
            user=self.user, session_id='tmp_branch_session', user_text='go', quick_value='go')
        self.assertIsNotNone(turn)
        self.assertIn('4008383636', turn.reply_text)


class GroupPlaybookScopeTests(_TriageMixin, TestCase):
    def _reparent_to_group(self):
        group = Company.objects.create(name='Kering', code='KERING', tags=[Company.HONGWEN_CUSTOMER])
        self.customer.parent_company = group
        self.customer.save(update_fields=['parent_company'])
        TriagePlaybook.objects.update(customer_id=group.id)
        return group

    def test_sub_brand_inherits_group_playbook(self):
        group = self._reparent_to_group()
        result = engine.match_playbook(query='设备上不了网', customer_id=self.customer.id)
        self.assertIsNotNone(result)
        self.assertEqual(result[0].slug, 'no-internet')
        self.assertEqual(result[0].customer_id, group.id)

    def test_group_itself_matches_its_playbook(self):
        group = self._reparent_to_group()
        self.assertIsNotNone(engine.match_playbook(query='设备上不了网', customer_id=group.id))

    def test_unrelated_company_does_not_match_group_playbook(self):
        self._reparent_to_group()
        other = Company.objects.create(name='Other', code='OTHER', tags=[Company.HONGWEN_CUSTOMER])
        self.assertIsNone(engine.match_playbook(query='设备上不了网', customer_id=other.id))

    def test_global_playbook_still_visible(self):
        self._reparent_to_group()
        TriagePlaybook.objects.create(
            slug='printer-global', title_zh='打印机', symptom_summary_zh='打印机连不上',
            embedding=triage_vector('打印机'), is_active=True, customer=None,
        )
        result = engine.match_playbook(query='打印机连不上', customer_id=self.customer.id)
        self.assertIsNotNone(result)
        self.assertEqual(result[0].slug, 'printer-global')
