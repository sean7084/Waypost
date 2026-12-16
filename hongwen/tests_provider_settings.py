"""Provider credentials may live in the database, and only a superuser may touch them.

The arrears outage was survivable only by editing production env and restarting. These
tests pin the replacement: a stored key beats the environment, applies on the very next
call (no cache), never leaves the server as plaintext, and is writable by nobody except
a superuser - including a Hongwen administrator who can see the table.
"""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

from accounts.crypto import decrypt_secret
from hongwen.models import HongwenProviderSettings
from hongwen.tests_admin import _it_admin, _plain, _superadmin

DB_KEY = 'sk-db-0000abcd'
ENV_KEY = 'sk-env-0000wxyz'
CAPABILITIES = ['asr', 'embed', 'omni', 'text', 'tts', 'vision']


@override_settings(QWEN_API_KEY='')
class CredentialResolutionTests(TestCase):
    """The three functions that read a key, and the order they read it in."""

    def _store(self, raw=DB_KEY, key='qwen'):
        instance = HongwenProviderSettings.get_solo()
        instance.set_stored_secret(key, raw)
        instance.save()

    def test_stored_key_beats_the_environment(self):
        from hongwen.services.llm import dashscope_client
        self._store()
        with override_settings(QWEN_API_KEY=ENV_KEY):
            self.assertEqual(dashscope_client._require_api_key(), DB_KEY)

    def test_environment_is_used_when_nothing_is_stored(self):
        from hongwen.services.llm import dashscope_client
        with override_settings(QWEN_API_KEY=ENV_KEY):
            self.assertEqual(dashscope_client._require_api_key(), ENV_KEY)

    def test_missing_everywhere_names_both_remedies(self):
        from hongwen.services.llm import dashscope_client
        with self.assertRaises(RuntimeError) as ctx:
            dashscope_client._require_api_key()
        message = str(ctx.exception)
        self.assertIn('QWEN_API_KEY', message)
        self.assertIn('models page', message)

    def test_undecryptable_stored_value_falls_back_to_the_environment(self):
        from hongwen.services.llm import dashscope_client
        instance = HongwenProviderSettings.get_solo()
        instance.encrypted_qwen_api_key = 'this-is-not-a-fernet-token'
        instance.save()
        with override_settings(QWEN_API_KEY=ENV_KEY):
            self.assertEqual(dashscope_client._require_api_key(), ENV_KEY)

    def test_rotation_applies_without_a_restart(self):
        """No caching: the next call sees the new key. A cache here would pin a dead one."""
        from hongwen.services.llm import dashscope_client
        self._store(DB_KEY)
        self.assertEqual(dashscope_client._require_api_key(), DB_KEY)
        self._store('sk-rotated-9999')
        self.assertEqual(dashscope_client._require_api_key(), 'sk-rotated-9999')

    def test_volcengine_keys_resolve_independently(self):
        from hongwen.services.llm import volcengine_client
        self._store('sp-1', key='volcengine_speech')
        with override_settings(VOLCENGINE_API_KEY='env-ark', VOLCENGINE_SPEECH_API_KEY=''):
            self.assertEqual(volcengine_client._require_api_key(), 'env-ark')
            self.assertEqual(volcengine_client._require_speech_api_key(), 'sp-1')

    def test_asr_key_inherits_the_speech_key(self):
        from hongwen.services.llm import volcengine_client
        self._store('sp-1', key='volcengine_speech')
        with override_settings(VOLCENGINE_SPEECH_API_KEY=''):
            self.assertEqual(volcengine_client._require_asr_api_key(), 'sp-1')


class StoredSecretTests(TestCase):
    def test_plaintext_never_reaches_the_row(self):
        instance = HongwenProviderSettings.get_solo()
        instance.set_stored_secret('qwen', DB_KEY)
        instance.save()
        stored = HongwenProviderSettings.objects.get(pk=1).encrypted_qwen_api_key
        self.assertNotEqual(stored, '')
        self.assertNotIn(DB_KEY, stored)
        self.assertEqual(decrypt_secret(stored), DB_KEY)

    def test_hint_keeps_only_the_last_four(self):
        instance = HongwenProviderSettings.get_solo()
        instance.set_stored_secret('qwen', DB_KEY)
        self.assertEqual(instance.qwen_key_hint, '…' + DB_KEY[-4:])
        self.assertNotIn(DB_KEY[:-4], instance.qwen_key_hint)

    def test_clearing_a_key_clears_its_hint(self):
        instance = HongwenProviderSettings.get_solo()
        instance.set_stored_secret('qwen', '')
        self.assertEqual(instance.encrypted_qwen_api_key, '')
        self.assertEqual(instance.qwen_key_hint, '')

    def test_get_solo_does_not_write_a_row(self):
        self.assertEqual(HongwenProviderSettings.objects.count(), 0)
        HongwenProviderSettings.get_solo()
        self.assertEqual(HongwenProviderSettings.objects.count(), 0)


@override_settings(QWEN_API_KEY='', VOLCENGINE_API_KEY='', VOLCENGINE_SPEECH_API_KEY='')
class ModelsPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.keys_url = reverse('hongwen:provider_keys')

    def _as_superuser(self):
        user = _superadmin('ws5-root')
        self.client.force_login(user)
        return user

    def _as_it_admin(self):
        self.client.force_login(_it_admin('ws5-it'))

    def test_hongwen_admin_sees_the_table_but_no_key_form(self):
        self._as_it_admin()
        res = self.client.get(reverse('hongwen:models'))
        self.assertEqual(res.status_code, 200)
        body = res.content.decode('utf-8')
        # Table chrome is present, the write endpoint is not. Asserted on URLs, not on
        # labels: the page is translated, so copy would make this locale-dependent.
        self.assertIn(reverse('hongwen:model_probe'), body)
        self.assertNotIn(self.keys_url, body)

    def test_superuser_sees_the_key_form(self):
        self._as_superuser()
        body = self.client.get(reverse('hongwen:models')).content.decode('utf-8')
        self.assertIn(self.keys_url, body)

    def test_plain_user_cannot_reach_the_page(self):
        self.client.force_login(_plain('ws5-plain'))
        res = self.client.get(reverse('hongwen:models'))
        self.assertEqual(res.status_code, 302)
        self.assertIn('dashboard', res['Location'])

    def test_hongwen_admin_cannot_write_keys(self):
        self._as_it_admin()
        res = self.client.post(self.keys_url, {'qwen_api_key': DB_KEY})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(HongwenProviderSettings.objects.count(), 0)

    def test_get_on_the_keys_view_is_refused(self):
        """POST-only: a form resubmit or a stray link must not be able to rotate a key."""
        self._as_superuser()
        self.assertEqual(self.client.get(self.keys_url).status_code, 405)

    def test_superuser_post_stores_the_key_and_the_author(self):
        root = self._as_superuser()
        res = self.client.post(self.keys_url, {'qwen_api_key': DB_KEY})
        self.assertEqual(res.status_code, 302)
        instance = HongwenProviderSettings.objects.get(pk=1)
        self.assertEqual(instance.stored_secret('qwen'), DB_KEY)
        self.assertEqual(instance.updated_by_id, root.id)

    def test_blank_fields_keep_the_stored_key(self):
        self._as_superuser()
        self.client.post(self.keys_url, {'qwen_api_key': DB_KEY})
        self.client.post(self.keys_url, {'volcengine_api_key': 'vk-1'})
        instance = HongwenProviderSettings.objects.get(pk=1)
        self.assertEqual(instance.stored_secret('qwen'), DB_KEY)
        self.assertEqual(instance.stored_secret('volcengine'), 'vk-1')

    def test_all_blank_changes_nothing(self):
        self._as_superuser()
        res = self.client.post(self.keys_url, {})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(HongwenProviderSettings.objects.count(), 0)
        # Nothing was written, and the page still renders for the operator.
        self.assertEqual(self.client.get(res['Location']).status_code, 200)

    def test_the_page_never_echoes_a_key_or_a_token(self):
        instance = HongwenProviderSettings.get_solo()
        instance.set_stored_secret('qwen', DB_KEY)
        instance.save()
        self._as_superuser()
        body = self.client.get(reverse('hongwen:models')).content.decode('utf-8')
        self.assertNotIn(DB_KEY, body)
        self.assertNotIn(instance.encrypted_qwen_api_key, body)
        self.assertIn('…' + DB_KEY[-4:], body)

    def test_getting_the_page_makes_no_provider_call(self):
        """The probe is opt-in: loading the page must not bill or hit a dead provider."""
        self._as_superuser()
        with mock.patch('hongwen.services.llm.provider_router.chat_completion') as chat, \
             mock.patch('hongwen.services.llm.provider_router.embed_text') as embed:
            self.client.get(reverse('hongwen:models'))
        self.assertFalse(chat.called)
        self.assertFalse(embed.called)

    def test_probe_reports_every_capability(self):
        self._as_superuser()
        with mock.patch('hongwen.services.llm.provider_router.chat_completion',
                        return_value={'choices': []}) as chat, \
             mock.patch('hongwen.services.llm.provider_router.embed_text',
                        return_value=[[0.1, 0.2]]) as embed:
            res = self.client.post(reverse('hongwen:model_probe'), content_type='application/json')
        self.assertEqual(res.status_code, 200)
        rows = {row['capability']: row for row in res.json()['results']}
        self.assertEqual(sorted(rows), CAPABILITIES)
        self.assertEqual(rows['text']['status'], 'ok')
        self.assertEqual(rows['embed']['status'], 'ok')
        self.assertTrue(chat.called)
        self.assertTrue(embed.called)
        # ASR/TTS need real audio; a fake payload would bill a call and prove nothing.
        self.assertEqual(rows['asr']['status'], 'not_probed')
        self.assertEqual(rows['tts']['status'], 'not_probed')

    def test_probe_surfaces_the_provider_error_to_the_admin(self):
        self._as_superuser()
        with mock.patch('hongwen.services.llm.provider_router.chat_completion',
                        side_effect=RuntimeError('DashScope stream error: Arrearage: overdue')), \
             mock.patch('hongwen.services.llm.provider_router.embed_text', return_value=[[0.1]]):
            report = self.client.post(reverse('hongwen:model_probe')).json()
        row = {item['capability']: item for item in report['results']}['text']
        self.assertEqual(row['status'], 'error')
        self.assertIn('Arrearage', row['detail'])
        self.assertIn('text', report['failed'])

    def test_storing_a_key_invalidates_the_cached_probe(self):
        self._as_superuser()
        with mock.patch('hongwen.services.llm.provider_router.chat_completion',
                        return_value={'choices': []}), \
             mock.patch('hongwen.services.llm.provider_router.embed_text', return_value=[[0.1]]):
            self.client.post(reverse('hongwen:model_probe'))
        self.assertIsNotNone(cache.get('hongwen:provider_probe'))
        self.client.post(self.keys_url, {'qwen_api_key': DB_KEY})
        self.assertIsNone(cache.get('hongwen:provider_probe'))

    def test_nav_lists_models_for_a_hongwen_admin(self):
        self._as_it_admin()
        body = self.client.get(reverse('hongwen:chatbot')).content.decode('utf-8')
        self.assertIn(reverse('hongwen:models'), body)


class SecretAuditTests(TestCase):
    """A new encrypted column the audit command does not know about is reported as clean."""

    def test_provider_key_fields_are_audited(self):
        from accounts.management.commands.check_encrypted_secrets import SECRET_FIELDS, audit_secret_fields

        expected = {
            ('hongwen.HongwenProviderSettings', field)
            for field in ('encrypted_qwen_api_key', 'encrypted_volcengine_api_key',
                          'encrypted_volcengine_speech_api_key')
        }
        self.assertTrue(expected <= set(SECRET_FIELDS))
        # And the model labels resolve: a typo would pass the membership check above.
        reports, _totals = audit_secret_fields()
        self.assertTrue(expected <= {(row['model'], row['field']) for row in reports})


@override_settings(QWEN_API_KEY='', VOLCENGINE_API_KEY='', VOLCENGINE_SPEECH_API_KEY='')
class ModelsPageChineseTests(TestCase):
    """The zh_CN catalog is compiled in CI, so a missing entry shows up as English.

    Uses ``translation.override`` rather than a /zh-cn/ URL: going through the URL makes
    LocaleMiddleware activate the language on the thread, and the test client never
    resets it - every later test in the process then renders Chinese.
    """

    def test_page_renders_in_chinese(self):
        self.client.force_login(_superadmin('ws5-zh-root'))
        with translation.override('zh-cn'):
            res = self.client.get(reverse('hongwen:models'))
        self.assertEqual(res.status_code, 200)
        body = res.content.decode('utf-8')
        for needle in ('供应商凭据', '能力', '回撤模型', '保存密钥', '未配置'):
            self.assertIn(needle, body)
        # A stale catalog would leave the section header in English.
        self.assertNotIn('>Provider credentials<', body)


@override_settings(QWEN_API_KEY='')
class UsageEvidenceTests(TestCase):
    """The page separates what *would* be used from what *was*, so the fallback claim
    is checkable rather than assumed (the outage hid in exactly that gap)."""

    def test_counts_model_used_from_assistant_message_meta(self):
        from hongwen.models import Message
        from hongwen.tests_admin import _customer_user
        from hongwen.views import _recent_model_usage

        user, _ = _customer_user(username='ws5-cust')
        for _ in range(2):
            Message.objects.create(
                user=user, role='assistant', type='text',
                content='{"text": "hi", "meta": {"model_used": "dashscope/qwen-plus"}}',
            )
        Message.objects.create(
            user=user, role='assistant', type='text',
            content='{"text": "hi", "meta": {"model_used": "volcengine/doubao"}}',
        )
        # A user turn and an unparseable payload must not be counted.
        Message.objects.create(user=user, role='user', type='text', content='{"text": "question"}')
        Message.objects.create(user=user, role='assistant', type='text', content='not json')
        usage = _recent_model_usage()
        self.assertEqual(usage['dashscope/qwen-plus'], 2)
        self.assertEqual(usage['volcengine/doubao'], 1)
        self.assertEqual(len(usage), 2)
