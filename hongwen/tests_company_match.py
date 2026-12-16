"""Deterministic company matching, negation handling and the confirm buttons.

Covers the three production bugs: "MCM" was absent from the LLM prompt entirely, the
no-match branch persisted empty meta so the next turn re-asked the same question, and
'不对' matched the substring '对' and linked the wrong company.
"""
import json
from unittest import mock

from django.test import TestCase

from accounts.models import User
from companies.models import Company
from hongwen.models import ChatSession, HongwenProfile, Message
from hongwen.services.chat import (
    handle_customer_identification_flow, match_customer_by_text,
)

TAG = [Company.HONGWEN_CUSTOMER]


def _make_customer(name, code, description=''):
    return Company.objects.create(name=name, code=code, tags=TAG, description=description)


class DeterministicMatchTests(TestCase):
    def setUp(self):
        self.mcm = _make_customer('恩思恩时尚（中国）商贸有限公司', 'MCM')
        self.hengji = _make_customer('衡基信息', 'HENGJI')

    def test_code_matches_exactly_and_case_insensitively(self):
        self.assertEqual(match_customer_by_text('MCM'), self.mcm.id)
        self.assertEqual(match_customer_by_text('mcm'), self.mcm.id)

    def test_code_inside_a_sentence_matches(self):
        self.assertEqual(match_customer_by_text('我公司是MCM'), self.mcm.id)

    def test_alias_matches(self):
        self.assertEqual(match_customer_by_text('恩思恩'), self.mcm.id)

    def test_full_name_matches(self):
        self.assertEqual(match_customer_by_text('恩思恩时尚（中国）商贸有限公司'), self.mcm.id)

    def test_ambiguous_input_returns_none(self):
        _make_customer('MCM 分公司', 'MCMSUB')
        # Two companies now contain the token, so the LLM must decide.
        self.assertIsNone(match_customer_by_text('MCM 和 MCMSUB 哪个'))
        self.assertIsNone(match_customer_by_text(''))
        self.assertIsNone(match_customer_by_text('完全无关的公司名'))

    def test_ascii_code_does_not_match_inside_a_longer_word(self):
        # 'MCMM' must not be pulled in by the bare code 'MCM'.
        self.assertIsNone(match_customer_by_text('MCMM'))

    def test_unmarked_company_is_not_a_candidate(self):
        plain = Company.objects.create(name='NotACustomer', code='NAC', tags=[])
        self.assertIsNone(match_customer_by_text('NAC'))
        self.assertNotIn(plain.id, [c.id for c in Company.hongwen_customers()])


class IdentificationFlowTests(TestCase):
    def setUp(self):
        self.mcm = _make_customer('恩思恩时尚（中国）商贸有限公司', 'MCM')
        self.other = _make_customer('另一家公司', 'OTHER')
        self.user = User.objects.create_user(username='wx_flow', password='pw')
        self.profile = HongwenProfile.objects.create(user=self.user, external_id='wx_flow')
        self.session = ChatSession.objects.create(user=self.user, session_id='sess_flow0001')

    def _seed_last_meta(self, meta):
        Message.objects.create(
            user=self.user, session_id=self.session.session_id, role='assistant', type='text',
            content=json.dumps({'text': 'prior', 'meta': meta}, ensure_ascii=False),
        )

    def _turn(self, text, payload=None):
        return handle_customer_identification_flow(
            self.user, session_id=self.session.session_id, user_input_text=text,
            payload=payload or {'type': 'text', 'content': {'text': text}},
        )

    def test_identifying_turn_offers_confirm_buttons(self):
        self._seed_last_meta({'identifying': True})
        result = self._turn('MCM')
        self.assertEqual(result['meta']['verifying_customer_id'], self.mcm.id)
        self.assertEqual([q['value'] for q in result['meta']['quick_replies']],
                         ['company_confirm_yes', 'company_confirm_no'])

    def test_no_match_resets_identifying_so_the_next_turn_is_not_a_loop(self):
        self._seed_last_meta({'identifying': True})
        with mock.patch('hongwen.services.chat.identify_customer_from_llm', return_value=None):
            result = self._turn('不认识的公司')
        self.assertEqual(result['meta'], {'identifying': True})
        # The following turn must still be routed to identification, not fall through.
        self._seed_last_meta(result['meta'])
        again = self._turn('MCM')
        self.assertEqual(again['meta']['verifying_customer_id'], self.mcm.id)

    def test_negation_does_not_link_the_account(self):
        self._seed_last_meta({'verifying_customer_id': self.mcm.id})
        for answer in ('不对', '不是', '否', 'no'):
            with self.subTest(answer=answer):
                result = self._turn(answer)
                self.assertNotEqual(result['meta'].get('linked'), True)
                self.profile.refresh_from_db()
                self.assertIsNone(self.profile.customer_id)

    def test_no_button_routes_to_a_human_and_stays_retryable(self):
        self._seed_last_meta({'verifying_customer_id': self.mcm.id})
        result = self._turn('x', {'type': 'text',
                                 'content': {'text': '否', 'quick_value': 'company_confirm_no'}})
        self.assertIn('4008383636', result['reply'])
        self.assertEqual(result['meta'], {'identifying': True})
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.customer_id)

    def test_yes_button_links_the_account(self):
        self._seed_last_meta({'verifying_customer_id': self.mcm.id})
        result = self._turn('y', {'type': 'text',
                                  'content': {'text': '是的', 'quick_value': 'company_confirm_yes'}})
        self.assertEqual(result['meta'], {'linked': True})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.customer_id, self.mcm.id)

    def test_typing_yes_text_still_links(self):
        self._seed_last_meta({'verifying_customer_id': self.mcm.id})
        result = self._turn('是的')
        self.assertEqual(result['meta'], {'linked': True})

    def test_renaming_to_another_company_switches_the_question(self):
        self._seed_last_meta({'verifying_customer_id': self.mcm.id})
        result = self._turn('OTHER')
        self.assertEqual(result['meta']['verifying_customer_id'], self.other.id)
        self.assertIn('另一家公司', result['reply'])
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.customer_id)

    def test_llm_still_consulted_when_deterministic_match_misses(self):
        self._seed_last_meta({'identifying': True})
        with mock.patch('hongwen.services.chat.identify_customer_from_llm',
                        return_value=self.other.id) as stub:
            result = self._turn('我们公司是另一家')
        stub.assert_called_once_with('我们公司是另一家')
        self.assertEqual(result['meta']['verifying_customer_id'], self.other.id)
