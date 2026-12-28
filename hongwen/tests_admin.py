"""Tests for the Hongwen staff admin pages (PR5): access gate, customer/user CRUD,
permission bits + token-version bump, KB upload/list/preview/replace/delete and
the staff-authenticated PC chat console with SSE streaming.

The chat tests mock the LLM/KB service boundary (prepare_reply_generation /
stream_reply_deltas) so no provider credentials or network are needed; the KB
upload tests mock ingest_one/replace_document (embedding is a provider call)
while pinning HONGWEN_KB_SOURCES_DIR to a temp directory.
"""
import json
import os
import tempfile
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.urls.exceptions import NoReverseMatch
from django.utils import timezone, translation
from django.utils.translation import gettext

from accounts.models import AccountMergeLog, AdminRole, WeChatIdentity
from companies.models import Company
from hongwen.models import (
    ChatSession, IndexStatus, KBChunk, KBDocument, Message, HongwenProfile,
    TriagePlaybook, TriageSession, UploadFile, UserProfile,
)
from hongwen.services.llm.orchestrator import ReplyPreparation
from hongwen.services.utils.file_store import store_upload_bytes

User = get_user_model()


def _superadmin(username='root'):
    return User.objects.create_user(username=username, password='pw', is_superuser=True)


def _it_admin(username='it'):
    AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT Administrator'})
    user = User.objects.create_user(username=username, password='pw')
    user.set_admin_roles(['it_administrator'])
    return user


def _plain(username='plain'):
    return User.objects.create_user(username=username, password='pw')


def _customer_user(username='wx_acme', customer=None):
    user = User.objects.create_user(username=username, password='pw')
    profile = HongwenProfile.objects.create(user=user, external_id=username, customer=customer)
    return user, profile


def _preparation():
    """A ReplyPreparation that needs no provider: empty KB, plain text turn."""
    return ReplyPreparation(
        primary_model='test/primary',
        fallback_model='test/fallback',
        user_profile={'weak_points': '{}', 'suggested_solutions': '{}', 'notes': ''},
        knowledge_base=[],
        kb_attachments=[],
        user_message={'role': 'user', 'content': 'hello'},
        guidance_payload={'role': 'user', 'content': '{}'},
        base_meta={'used_knowledge_base': False, 'knowledge_sources': [], 'attachments': [],
                   'image_paths': [], 'model_used': 'test/primary',
                   'model_primary': 'test/primary', 'model_fallback': 'test/fallback'},
    )


def _sse_frames(response):
    """Consume a StreamingHttpResponse into (event, data) pairs."""
    body = b''.join(response.streaming_content).decode('utf-8')
    frames = []
    for block in body.split('\n\n'):
        block = block.strip()
        if not block:
            continue
        event = 'message'
        data_lines = []
        for line in block.split('\n'):
            if line.startswith('event:'):
                event = line[len('event:'):].strip()
            elif line.startswith('data:'):
                data_lines.append(line[len('data:'):].strip())
        if data_lines:
            frames.append((event, json.loads('\n'.join(data_lines))))
    return frames


class AdminAccessTests(TestCase):
    """HongwenAdminMixin mirrors invoices: denial is messages + dashboard redirect."""

    def setUp(self):
        self.pages = [
            reverse('hongwen:user_list'),
            reverse('hongwen:file_upload'),
            reverse('hongwen:chatbot'),
        ]

    def test_anonymous_redirected_to_dashboard(self):
        for url in self.pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse('dashboard:dashboard'))

    def test_plain_user_denied_with_message(self):
        self.client.force_login(_plain())
        response = self.client.get(self.pages[0], follow=True)
        self.assertEqual(response.redirect_chain[-1][0], reverse('dashboard:dashboard'))
        self.assertContains(response, 'You do not have access to Hongwen administration.')

    def test_viewer_role_denied(self):
        AdminRole.objects.get_or_create(code='viewer', defaults={'name': 'Viewer'})
        user = _plain('viewer1')
        user.set_admin_roles(['viewer'])
        self.client.force_login(user)
        for url in self.pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse('dashboard:dashboard'))

    def test_hongwen_customer_denied(self):
        customer_user, _profile = _customer_user()
        self.client.force_login(customer_user)
        for url in self.pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)

    def test_superadmin_reaches_every_page(self):
        self.client.force_login(_superadmin())
        for url in self.pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_it_administrator_reaches_every_page(self):
        self.client.force_login(_it_admin())
        for url in self.pages:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_nav_entry_visible_only_to_hongwen_admins(self):
        self.client.force_login(_superadmin())
        response = self.client.get(reverse('hongwen:user_list'))
        self.assertContains(response, reverse('hongwen:file_upload'))
        self.assertContains(response, 'Hongwen')
        self.client.force_login(_plain('navplain'))
        response = self.client.get(reverse('dashboard:dashboard'))
        self.assertNotContains(response, reverse('hongwen:user_list'))


class CustomerRoutesRetiredTests(TestCase):
    """Item 2: customer administration moved to the clients module.

    These replaced the old CustomerCRUDTests, which exercised CRUD on a model that no
    longer exists. Keeping a guard here matters: the routes must stay gone rather than
    quietly returning through a stale template or URL include.
    """

    def setUp(self):
        self.client.force_login(_superadmin())

    def test_customer_routes_are_gone(self):
        for name in ('customer_list', 'customer_create', 'customer_edit', 'customer_delete'):
            with self.subTest(route=name):
                with self.assertRaises(NoReverseMatch):
                    reverse(f'hongwen:{name}')

    def test_tagged_client_shows_in_company_admin(self):
        Company.objects.create(name='Acme', code='ACME', tags=[Company.HONGWEN_CUSTOMER])
        Company.objects.create(name='Globex', code='GLOBEX')
        response = self.client.get(reverse('companies:company_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Acme')
        self.assertContains(response, 'Hongwen customer')

    def test_profile_and_kb_unscope_to_global_when_client_deleted(self):
        customer = Company.objects.create(name='Acme', code='ACME',
                                          tags=[Company.HONGWEN_CUSTOMER])
        _user, profile = _customer_user(customer=customer)
        doc = KBDocument.objects.create(path='acme.txt', source_type='txt',
                                        content_hash='h', customer=customer)
        customer.delete()
        profile.refresh_from_db()
        doc.refresh_from_db()
        self.assertIsNone(profile.customer_id)
        self.assertIsNone(doc.customer_id)


class UserAdminTests(TestCase):
    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)
        self.customer = Company.objects.create(name='Acme', code='ACME', tags=[Company.HONGWEN_CUSTOMER])

    def test_create_customer_user_with_password(self):
        response = self.client.post(reverse('hongwen:user_create'), {
            'username': 'acme_ops', 'password': 'secret123', 'customer': self.customer.pk,
            'nickname': 'Ops', 'mobile': '13800000000',
            'can_chat': 'on', 'can_upload': 'on',
        })
        self.assertRedirects(response, reverse('hongwen:user_list'))
        profile = HongwenProfile.objects.get(external_id='acme_ops')
        self.assertEqual(profile.customer_id, self.customer.pk)
        self.assertTrue(profile.can_chat)
        self.assertTrue(profile.can_upload)
        self.assertFalse(profile.can_manage_users)
        self.assertTrue(profile.user.check_password('secret123'))
        self.assertEqual(profile.token_version, 0)

    def test_create_without_password_sets_unusable(self):
        self.client.post(reverse('hongwen:user_create'), {'username': 'wx_only', 'can_chat': 'on'})
        profile = HongwenProfile.objects.get(external_id='wx_only')
        self.assertFalse(profile.user.has_usable_password())
        self.assertIsNone(profile.customer_id)

    def test_duplicate_username_rejected(self):
        _customer_user('taken')
        response = self.client.post(reverse('hongwen:user_create'), {'username': 'taken'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)

    def test_edit_permission_bits(self):
        _user, profile = _customer_user(customer=self.customer)
        response = self.client.post(reverse('hongwen:user_edit', args=[profile.pk]), {
            'customer': '', 'nickname': 'Changed', 'mobile': '',
            'can_chat': 'on', 'can_manage_users': 'on', 'can_manage_customers': 'on',
        })
        self.assertRedirects(response, reverse('hongwen:user_list'))
        profile.refresh_from_db()
        self.assertIsNone(profile.customer_id)
        self.assertEqual(profile.nickname, 'Changed')
        self.assertTrue(profile.can_chat)
        self.assertFalse(profile.can_upload)
        self.assertTrue(profile.can_manage_users)
        self.assertTrue(profile.can_manage_customers)

    def test_bump_token_version_forces_signout(self):
        _user, profile = _customer_user()
        url = reverse('hongwen:user_bump_token', args=[profile.pk])
        response = self.client.post(url)
        self.assertRedirects(response, reverse('hongwen:user_list'))
        profile.refresh_from_db()
        self.assertEqual(profile.token_version, 1)
        self.client.post(url)
        profile.refresh_from_db()
        self.assertEqual(profile.token_version, 2)

    def test_bump_requires_post(self):
        _user, profile = _customer_user()
        response = self.client.get(reverse('hongwen:user_bump_token', args=[profile.pk]))
        self.assertEqual(response.status_code, 405)
        profile.refresh_from_db()
        self.assertEqual(profile.token_version, 0)

    def test_delete_customer_user_removes_account(self):
        user, profile = _customer_user()
        response = self.client.post(reverse('hongwen:user_delete', args=[profile.pk]))
        self.assertRedirects(response, reverse('hongwen:user_list'))
        self.assertFalse(HongwenProfile.objects.filter(pk=profile.pk).exists())
        self.assertFalse(User.objects.filter(pk=user.pk).exists())

    def _staff_marked_customer(self, username):
        AdminRole.objects.get_or_create(code='viewer', defaults={'name': 'Viewer'})
        user, profile = _customer_user(username=username)
        user.set_admin_roles(['viewer'])
        return user, profile

    def test_refusal_points_a_directory_admin_to_the_directory(self):
        self._staff_marked_customer('wx_dual_a')
        self.client.force_login(_it_admin('it_deleter'))
        response = self.client.post(reverse('hongwen:user_delete', args=[
            HongwenProfile.objects.get(user__username='wx_dual_a').pk]), follow=True)
        self.assertContains(response, 'must be deleted from the users directory')

    def test_refusal_does_not_send_a_hongwen_admin_to_a_page_they_cannot_open(self):
        # accounts/users/ is gated on can_manage_users(), which a Hongwen-only
        # administrator does not satisfy, so the old wording was a dead end.
        _, profile = self._staff_marked_customer('wx_dual_b')
        hw = User.objects.create_user(username='hw_only', password='pw')
        AdminRole.objects.get_or_create(
            code='hongwen_administrator', defaults={'name': 'Hongwen Administrator'})
        hw.set_admin_roles(['hongwen_administrator'])
        self.assertFalse(hw.can_manage_users())
        self.client.force_login(hw)
        self.assertEqual(
            self.client.get(reverse('accounts:user_list')).status_code, 403)
        response = self.client.post(
            reverse('hongwen:user_delete', args=[profile.pk]), follow=True)
        content = response.content.decode('utf-8')
        self.assertIn('Ask a Waypost administrator', content)
        self.assertNotIn('must be deleted from the users directory', content)
        self.assertTrue(HongwenProfile.objects.filter(pk=profile.pk).exists())

    def test_list_and_search(self):
        _customer_user('wx_findme')
        _customer_user('wx_other')
        response = self.client.get(reverse('hongwen:user_list'), {'search': 'findme'})
        self.assertEqual([p.external_id for p in response.context['profiles']], ['wx_findme'])

    def test_non_admin_cannot_bump(self):
        _user, profile = _customer_user()
        self.client.force_login(_plain('intruder'))
        response = self.client.post(reverse('hongwen:user_bump_token', args=[profile.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard:dashboard'))
        profile.refresh_from_db()
        self.assertEqual(profile.token_version, 0)


class UserDetailPanelTests(TestCase):
    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)
        self.tmp_root = tempfile.mkdtemp(prefix='hongwen-test-panel-')
        ov = override_settings(HONGWEN_PRIVATE_MEDIA_ROOT=self.tmp_root)
        ov.enable()
        self.addCleanup(ov.disable)
        self.user, self.profile = _customer_user(username='wx_panel')

    def _detail_url(self, profile=None):
        return reverse('hongwen:user_detail', args=[(profile or self.profile).pk])

    def test_list_has_view_details_button(self):
        response = self.client.get(reverse('hongwen:user_list'))
        self.assertContains(response, self._detail_url())

    def test_detail_requires_hongwen_admin(self):
        for actor in (_plain('panel_plain'), _customer_user('wx_panel_denied')[0]):
            self.client.force_login(actor)
            response = self.client.get(self._detail_url())
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.url, reverse('dashboard:dashboard'))
        self.client.force_login(_it_admin('panel_it'))
        self.assertEqual(self.client.get(self._detail_url()).status_code, 200)
        AdminRole.objects.get_or_create(code='hongwen_administrator', defaults={'name': 'Hongwen Administrator'})
        hw = _plain('panel_hw')
        hw.set_admin_roles(['hongwen_administrator'])
        self.client.force_login(hw)
        self.assertEqual(self.client.get(self._detail_url()).status_code, 200)

    def test_panel_shows_identity_history_and_counts(self):
        with override_settings(WECHAT_HONGWEN_APPID='wx_panel_appid'):
            old = WeChatIdentity.objects.create(user=self.user, appid='wx_panel_appid', openid='o_old')
            WeChatIdentity.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=30))
            WeChatIdentity.objects.create(user=self.user, appid='wx_panel_appid', openid='o_current', unionid='u_panel')
            WeChatIdentity.objects.create(user=self.user, appid='wx_other_appid', openid='o_foreign')
            self.profile.previous_external_ids = ['wx_absorbed']
            self.profile.save(update_fields=['previous_external_ids'])
            ChatSession.objects.create(user=self.user, session_id='sess_panel')
            Message.objects.create(user=self.user, session_id='sess_panel', role='user', type='text', content='{}')
            UserProfile.objects.create(user=self.user)
            store_upload_bytes(user=self.user, filename='v.mp3', data=b'A', file_type='audio', mime_type='audio/mpeg')
            AccountMergeLog.objects.create(kept_user=self.user, merged_username='wx_absorbed', trigger='get_phone')
            response = self.client.get(self._detail_url())
        self.assertContains(response, 'o_current')
        self.assertContains(response, 'u_panel')
        self.assertContains(response, 'o_old')
        self.assertContains(response, 'wx_absorbed')
        self.assertNotContains(response, 'o_foreign')
        self.assertContains(response, 'get_phone')
        overview = dict(response.context['overview'])
        self.assertEqual(overview[gettext('Chat Sessions')], 1)
        self.assertEqual(overview[gettext('Messages')], 1)
        self.assertEqual(overview[gettext('Upload Files')], 1)
        self.assertEqual(response.context['merge_count'], 1)
        self.assertIsNotNone(response.context['learning_profile'])

    def test_empty_account_shows_zero_counts(self):
        response = self.client.get(self._detail_url())
        self.assertIsNone(response.context['wechat_identity'])
        self.assertIsNone(response.context['learning_profile'])
        self.assertEqual(response.context['merge_count'], 0)
        self.assertEqual(dict(response.context['overview'])[gettext('Chat Sessions')], 0)

    def test_edit_page_shows_panel_but_create_does_not(self):
        response = self.client.get(reverse('hongwen:user_edit', args=[self.profile.pk]))
        self.assertContains(response, 'OpenID')
        self.assertContains(response, 'Waypost Account')
        response = self.client.get(reverse('hongwen:user_create'))
        self.assertNotContains(response, 'OpenID')

    def test_zh_labels_render(self):
        with translation.override('zh-cn'):
            response = self.client.get(self._detail_url())
        self.assertContains(response, '微信身份')
        self.assertContains(response, '数据概览')
        self.assertContains(response, '历史 ID')


@override_settings(HONGWEN_TRIAGE_ENABLED=False)
class KBAdminTests(TestCase):
    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)
        self.customer = Company.objects.create(name='Acme', code='ACME', tags=[Company.HONGWEN_CUSTOMER])
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.kb_dir = os.path.join(self._tmp.name, 'kb_sources')
        self._settings = override_settings(HONGWEN_KB_SOURCES_DIR=self.kb_dir)
        self._settings.enable()
        self.addCleanup(self._settings.disable)

    def _upload(self, name='guide.txt', content=b'how to replace the paper roll', customer_id=None, conflict='keep_both'):
        data = {'conflict_mode': conflict, 'files': SimpleUploadedFile(name, content)}
        if customer_id is not None:
            data['customer_id'] = customer_id
        return self.client.post(reverse('hongwen:kb_upload'), data)

    def _fake_enqueue(self, path, customer_id=None, existing_document=None, force=False, **kwargs):
        from hongwen.services.kb.paths import to_stored_path
        if existing_document is not None:
            KBDocument.objects.filter(pk=existing_document.pk).update(
                path=to_stored_path(path), customer_id=customer_id, status=IndexStatus.PENDING,
            )
            existing_document.refresh_from_db()
            return existing_document
        return KBDocument.objects.create(
            path=to_stored_path(path), source_type='txt', content_hash='fakehash',
            customer_id=customer_id, status=IndexStatus.PENDING,
        )

    def test_upload_stores_source_and_queues(self):
        with mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue) as enqueue:
            response = self._upload(customer_id=self.customer.pk)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['success_count'], 1)
        self.assertEqual(payload['failure_count'], 0)
        self.assertEqual(len(payload['documents']), 1)
        self.assertEqual(payload['documents'][0]['display_name'], 'guide.txt')
        self.assertEqual(payload['documents'][0]['status'], 'pending')
        self.assertEqual(payload['results'][0]['document_id'], payload['documents'][0]['id'])
        self.assertEqual(payload['results'][0]['index_status'], 'pending')
        enqueue.assert_called_once()
        stored_path = enqueue.call_args[0][0]
        self.assertTrue(os.path.isfile(stored_path))
        self.assertEqual(os.path.dirname(stored_path), self.kb_dir)
        self.assertTrue(os.path.basename(stored_path).endswith('_guide.txt'))
        self.assertEqual(KBDocument.objects.get().customer_id, self.customer.pk)

    def test_upload_failure_cleans_orphan_source(self):
        with mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=RuntimeError('embed down')):
            response = self._upload()
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['success_count'], 0)
        self.assertEqual(payload['failure_count'], 1)
        self.assertEqual(os.listdir(self.kb_dir), [])
        self.assertFalse(KBDocument.objects.exists())

    def test_upload_rejects_unsupported_extension(self):
        response = self._upload(name='evil.exe', content=b'MZ')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(KBDocument.objects.exists())

    def test_upload_accepts_pptx(self):
        with mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue) as enqueue:
            response = self._upload(name='deck.pptx', content=b'PK\x03\x04fake')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success_count'], 1)
        enqueue.assert_called_once()

    def test_upload_rejects_over_limit_single_file(self):
        with override_settings(HONGWEN_KB_MAX_UPLOAD_MB=1):
            response = self._upload(name='big.pdf', content=b'x' * (1024 * 1024 + 1))
        self.assertEqual(response.status_code, 400)
        self.assertIn('1 MB', response.json()['errors']['files'][0])
        self.assertFalse(KBDocument.objects.exists())
        if os.path.isdir(self.kb_dir):
            self.assertEqual(os.listdir(self.kb_dir), [])

    def test_upload_rejects_over_limit_batch_total(self):
        half = b'x' * (600 * 1024)
        data = {
            'conflict_mode': 'keep_both',
            'files': [SimpleUploadedFile('a.pdf', half), SimpleUploadedFile('b.pdf', half)],
        }
        with override_settings(HONGWEN_KB_MAX_UPLOAD_MB=1):
            response = self.client.post(reverse('hongwen:kb_upload'), data)
        self.assertEqual(response.status_code, 400)
        self.assertIn('1 MB', response.json()['errors']['files'][0])
        self.assertFalse(KBDocument.objects.exists())

    def test_upload_within_limit_is_accepted(self):
        with override_settings(HONGWEN_KB_MAX_UPLOAD_MB=1), \
                mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue):
            response = self._upload(name='small.pdf', content=b'x' * (100 * 1024))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['success_count'], 1)

    def test_overwrite_mode_replaces_same_name_document(self):
        doc = KBDocument.objects.create(path='old_guide.txt', source_type='txt', content_hash='h', customer_id=None)
        with mock.patch('hongwen.services.kb.ingest.find_customer_document_by_display_name', return_value=doc) as find, \
             mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue) as enqueue:
            response = self._upload(conflict='overwrite')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['results'][0]['action'], 'replaced')
        find.assert_called_once()
        enqueue.assert_called_once()
        self.assertIs(enqueue.call_args.kwargs['existing_document'], doc)

    def test_document_list_scoped_by_customer(self):
        KBDocument.objects.create(path='global.txt', source_type='txt', content_hash='h')
        KBDocument.objects.create(path='acme.txt', source_type='txt', content_hash='h', customer=self.customer)
        response = self.client.get(reverse('hongwen:kb_documents'))
        self.assertEqual([d['display_name'] for d in response.json()['documents']], ['global.txt'])
        response = self.client.get(reverse('hongwen:kb_documents'), {'customer_id': self.customer.pk})
        self.assertEqual([d['display_name'] for d in response.json()['documents']], ['acme.txt'])

    def test_preview_returns_chunks(self):
        doc = KBDocument.objects.create(path='guide.txt', source_type='txt', content_hash='h')
        KBChunk.objects.create(document=doc, chunk_index=0, content='replace the paper roll', embedding=[0.0], source_path='guide.txt')
        response = self.client.get(reverse('hongwen:kb_document_preview', args=[doc.pk]))
        payload = response.json()
        self.assertEqual(payload['display_name'], 'guide.txt')
        self.assertEqual(payload['chunk_count'], 1)
        self.assertEqual(payload['chunks'][0]['snippet'], 'replace the paper roll')

    def test_preview_foreign_scope_404(self):
        doc = KBDocument.objects.create(path='acme.txt', source_type='txt', content_hash='h', customer=self.customer)
        response = self.client.get(reverse('hongwen:kb_document_preview', args=[doc.pk]))
        self.assertEqual(response.status_code, 404)

    def test_download_streams_source_file(self):
        os.makedirs(self.kb_dir, exist_ok=True)
        stored = os.path.join(self.kb_dir, 'abc_guide.txt')
        with open(stored, 'wb') as fh:
            fh.write(b'paper roll instructions')
        doc = KBDocument.objects.create(path='abc_guide.txt', source_type='txt', content_hash='h')
        response = self.client.get(reverse('hongwen:kb_document_download', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'paper roll instructions')
        self.assertIn('inline', response['Content-Disposition'])

    def test_replace_queues_reindex(self):
        doc = KBDocument.objects.create(path='old.txt', source_type='txt', content_hash='h')
        with mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue) as enqueue:
            response = self.client.post(
                reverse('hongwen:kb_document_replace', args=[doc.pk]),
                {'file': SimpleUploadedFile('new.txt', b'fresh content')},
            )
        self.assertEqual(response.status_code, 200)
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs['existing_document'].pk, doc.pk)
        self.assertEqual(response.json()['documents'][0]['status'], 'pending')

    def test_replace_rejects_unsupported_extension(self):
        doc = KBDocument.objects.create(path='old.txt', source_type='txt', content_hash='h')
        response = self.client.post(
            reverse('hongwen:kb_document_replace', args=[doc.pk]),
            {'file': SimpleUploadedFile('evil.exe', b'MZ')},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('Unsupported file type', response.json()['detail'])
        if os.path.isdir(self.kb_dir):
            self.assertEqual(os.listdir(self.kb_dir), [])

    def test_replace_accepts_pptx(self):
        doc = KBDocument.objects.create(path='old.pptx', source_type='pptx', content_hash='h')
        with mock.patch('hongwen.services.kb.ingest.enqueue_document', side_effect=self._fake_enqueue) as enqueue:
            response = self.client.post(
                reverse('hongwen:kb_document_replace', args=[doc.pk]),
                {'file': SimpleUploadedFile('new.pptx', b'PK\x03\x04fresh')},
            )
        self.assertEqual(response.status_code, 200)
        enqueue.assert_called_once()

    def test_replace_rejects_over_limit_file(self):
        doc = KBDocument.objects.create(path='old.pdf', source_type='pdf', content_hash='h')
        with override_settings(HONGWEN_KB_MAX_UPLOAD_MB=1):
            response = self.client.post(
                reverse('hongwen:kb_document_replace', args=[doc.pk]),
                {'file': SimpleUploadedFile('big.pdf', b'x' * (1024 * 1024 + 1))},
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn('1 MB', response.json()['detail'])
        if os.path.isdir(self.kb_dir):
            self.assertEqual(os.listdir(self.kb_dir), [])

    def test_reindex_endpoint_requeues_and_clears_error(self):
        os.makedirs(self.kb_dir, exist_ok=True)
        with open(os.path.join(self.kb_dir, 'guide.txt'), 'wb') as fh:
            fh.write(b'content')
        doc = KBDocument.objects.create(
            path='guide.txt', source_type='txt', content_hash='h',
            status=IndexStatus.FAILED, index_error='boom',
        )
        response = self.client.post(reverse('hongwen:kb_document_reindex', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        doc.refresh_from_db()
        self.assertEqual(doc.status, IndexStatus.PENDING)
        self.assertEqual(doc.index_error, '')
        self.assertEqual(response.json()['documents'][0]['status'], 'pending')

    def test_reindex_foreign_scope_404(self):
        doc = KBDocument.objects.create(path='acme.txt', source_type='txt', content_hash='h', customer=self.customer)
        response = self.client.post(reverse('hongwen:kb_document_reindex', args=[doc.pk]))
        self.assertEqual(response.status_code, 404)

    def test_delete_service_error_returns_json_500(self):
        doc = KBDocument.objects.create(path='gone.txt', source_type='txt', content_hash='h')
        with mock.patch('hongwen.services.kb.ingest.delete_document', side_effect=RuntimeError('db down')):
            response = self.client.post(reverse('hongwen:kb_document_delete', args=[doc.pk]))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['detail'], 'db down')

    def test_delete_removes_rows_and_source(self):
        os.makedirs(self.kb_dir, exist_ok=True)
        stored = os.path.join(self.kb_dir, 'gone.txt')
        with open(stored, 'wb') as fh:
            fh.write(b'bye')
        doc = KBDocument.objects.create(path='gone.txt', source_type='txt', content_hash='h')
        KBChunk.objects.create(document=doc, chunk_index=0, content='bye', embedding=[0.0], source_path='gone.txt')
        response = self.client.post(reverse('hongwen:kb_document_delete', args=[doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['documents'], [])
        self.assertFalse(KBDocument.objects.exists())
        self.assertFalse(KBChunk.objects.exists())
        self.assertFalse(os.path.exists(stored))

    def test_kb_page_renders_initial_documents(self):
        KBDocument.objects.create(path='guide.txt', source_type='txt', content_hash='h')
        response = self.client.get(reverse('hongwen:file_upload'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['initial_documents']), 1)
        self.assertContains(response, 'kb-initial-documents')
        self.assertContains(response, 'POLL_INTERVAL_MS')
        self.assertContains(response, 'accept=".pdf,.docx,.doc,.pptx,.ppt,.txt"')
        self.assertContains(response, 'Supported formats: PDF, DOCX, DOC, PPTX, PPT, TXT.')
        self.assertContains(response, 'Maximum total upload size: 200 MB per request.')
        self.assertContains(response, 'MAX_UPLOAD_BYTES')

    def test_zh_cn_catalog_lists_pptx_formats(self):
        po_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'locale', 'zh_CN', 'LC_MESSAGES', 'django.po',
        )
        with open(po_path, encoding='utf-8') as fh:
            catalog = fh.read()
        self.assertIn('msgid "Supported formats: PDF, DOCX, DOC, PPTX, PPT, TXT."', catalog)
        self.assertIn('msgstr "支持格式：PDF、DOCX、DOC、PPTX、PPT、TXT。"', catalog)
        self.assertIn('msgid "Unsupported file type: %(name)s. Use PDF, DOCX, DOC, PPTX, PPT or TXT."', catalog)
        self.assertIn('msgid "Maximum total upload size: %(limit)s MB per request."', catalog)
        self.assertIn('msgstr "每次请求的上传总大小上限：%(limit)s MB。"', catalog)
        self.assertIn('msgid "Uploaded files exceed the %(limit)s MB limit."', catalog)

    def test_english_kb_page_renders_upload_limit_messages(self):
        response = self.client.get(reverse('hongwen:file_upload'))
        self.assertContains(response, 'Selected files exceed the 200 MB upload limit.')
        self.assertContains(response, 'Maximum total upload size: 200 MB per request.')

    def test_zh_kb_page_renders_upload_limit_messages_in_chinese(self):
        with translation.override('zh-cn'):
            if gettext('Upload failed.') == 'Upload failed.':
                self.skipTest('zh-cn catalog not compiled (run compile_translations.py)')
            response = self.client.get(reverse('hongwen:file_upload'))
            content = response.content.decode('utf-8')
        self.assertIn('每次请求的上传总大小上限：200 MB。', content)
        self.assertIn('所选文件超过 200 MB 的上传上限。', content)

    def test_non_admin_upload_denied(self):
        self.client.force_login(_plain('kbintruder'))
        response = self._upload()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard:dashboard'))
        self.assertFalse(KBDocument.objects.exists())

    def test_anonymous_upload_denied(self):
        self.client.logout()
        response = self._upload()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard:dashboard'))
        self.assertFalse(KBDocument.objects.exists())


@override_settings(HONGWEN_TRIAGE_ENABLED=False)
class AdminChatTests(TestCase):
    """The PC console is session-authenticated staff surface, not the customer API.

    Staff have no HongwenProfile, so the customer JWT endpoints would reject them;
    these views gate on can_manage_hongwen and call the services directly. The LLM
    boundary (prepare_reply_generation / stream_reply_deltas) is mocked - the
    SSE generators, persistence and moderation wrappers run for real.
    """

    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)

    def _post_json(self, url, payload):
        return self.client.post(url, data=json.dumps(payload), content_type='application/json')

    def test_root_redirects_to_chatbot(self):
        response = self.client.get(reverse('hongwen:root'))
        self.assertRedirects(response, reverse('hongwen:chatbot'))

    def test_chatbot_bootstraps_session_without_profile(self):
        self.assertFalse(HongwenProfile.objects.filter(user=self.admin).exists())
        response = self.client.get(reverse('hongwen:chatbot'))
        self.assertEqual(response.status_code, 200)
        session = ChatSession.objects.get(user=self.admin)
        self.assertTrue(session.session_id.startswith('pc_sess_'))
        self.assertEqual(response.context['session_id'], session.session_id)
        greeting = Message.objects.get(session_id=session.session_id, role='assistant')
        self.assertIn('Hongwen staff console', greeting.content)
        self.assertEqual(len(response.context['session_summaries']), 1)
        self.assertContains(response, 'wq-initial-history')

    def test_it_administrator_reaches_chatbot(self):
        self.client.force_login(_it_admin('itchat'))
        response = self.client.get(reverse('hongwen:chatbot'))
        self.assertEqual(response.status_code, 200)

    def test_force_new_creates_second_session(self):
        self.client.get(reverse('hongwen:chatbot'))
        self.client.get(reverse('hongwen:chatbot'), {'force_new': '1'})
        self.assertEqual(ChatSession.objects.filter(user=self.admin).count(), 2)

    def test_foreign_session_redirects_with_message(self):
        other = _plain('chatother')
        foreign = ChatSession.objects.create(user=other, session_id='sess_foreign000')
        response = self.client.get(reverse('hongwen:chatbot'), {'session_id': foreign.session_id}, follow=True)
        self.assertRedirects(response, reverse('hongwen:chatbot'))
        self.assertContains(response, 'Chat session not found.')

    def test_stream_denied_for_anonymous_plain_and_customer(self):
        url = reverse('hongwen:chat_stream')
        payload = {'type': 'text', 'content': {'text': 'hi'}}
        self.client.logout()
        response = self.client.post(url, data=json.dumps(payload), content_type='application/json')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse('dashboard:dashboard'))
        self.client.force_login(_plain('chatplain'))
        response = self._post_json(url, payload)
        self.assertEqual(response.status_code, 302)
        customer_user, _profile = _customer_user('chatcust')
        self.client.force_login(customer_user)
        response = self._post_json(url, payload)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Message.objects.exists())

    def test_stream_sse_lifecycle_and_persistence(self):
        # The SSE generator is lazy: consume it INSIDE the mock context, or the
        # real provider router runs once the patches are gone.
        with mock.patch('hongwen.services.admin_chat.prepare_reply_generation', return_value=_preparation()), \
             mock.patch('hongwen.services.sse.stream_reply_deltas',
                        return_value=iter([('Hello', 'test/primary'), (' world', 'test/primary')])):
            response = self._post_json(reverse('hongwen:chat_stream'), {'type': 'text', 'content': {'text': 'hi'}})
            frames = _sse_frames(response)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/event-stream')
        self.assertEqual(response['Cache-Control'], 'no-cache')
        self.assertEqual(response['X-Accel-Buffering'], 'no')
        self.assertEqual([event for event, _ in frames], ['start', 'status', 'delta', 'delta', 'final', 'done'], frames)
        self.assertEqual(frames[2][1]['text'], 'Hello')
        final = frames[4][1]
        self.assertEqual(final['reply'], 'Hello world')
        self.assertEqual(final['meta']['model_used'], 'test/primary')
        messages = list(Message.objects.filter(session_id=final['session_id']).order_by('id'))
        self.assertEqual([m.role for m in messages], ['user', 'assistant'])
        self.assertEqual(json.loads(messages[-1].content)['text'], 'Hello world')
        self.assertTrue(ChatSession.objects.filter(user=self.admin, session_id=final['session_id']).exists())

    def test_stream_moderation_block_is_plain_json_400(self):
        from hongwen.services.utils.moderation import Suggest
        with mock.patch('hongwen.services.utils.moderation.check_text', return_value=Suggest.RISKY):
            response = self._post_json(reverse('hongwen:chat_stream'), {'type': 'text', 'content': {'text': 'bad text'}})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response['Content-Type'], 'application/json')
        self.assertFalse(Message.objects.exists())

    def test_stream_invalid_json_400(self):
        response = self.client.post(reverse('hongwen:chat_stream'), data='not-json', content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def _seed_turn(self, session_id='sess_regen00001'):
        session = ChatSession.objects.create(user=self.admin, session_id=session_id)
        Message.objects.create(
            user=self.admin, session_id=session_id, role='user', type='text',
            content=json.dumps({'type': 'text', 'content': {'text': 'hi'}}),
        )
        reply = Message.objects.create(
            user=self.admin, session_id=session_id, role='assistant', type='text',
            content=json.dumps({'text': 'old reply', 'meta': {}}),
        )
        return session, reply

    def test_regenerate_stream_replaces_latest_reply(self):
        session, old_reply = self._seed_turn()
        with mock.patch('hongwen.services.admin_chat.prepare_reply_generation', return_value=_preparation()), \
             mock.patch('hongwen.services.sse.stream_reply_deltas', return_value=iter([('New reply', 'test/primary')])):
            response = self._post_json(reverse('hongwen:chat_regenerate_stream'), {'session_id': session.session_id})
            frames = _sse_frames(response)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([event for event, _ in frames], ['start', 'status', 'delta', 'final', 'done'], frames)
        final = frames[3][1]
        self.assertEqual(final['reply'], 'New reply')
        self.assertTrue(final['meta']['regenerated'])
        self.assertFalse(Message.objects.filter(pk=old_reply.pk).exists())
        latest = Message.objects.filter(session_id=session.session_id, role='assistant').order_by('-id').first()
        self.assertEqual(json.loads(latest.content)['text'], 'New reply')

    def test_regenerate_stale_message_id_conflict_409(self):
        session, old_reply = self._seed_turn()
        response = self._post_json(
            reverse('hongwen:chat_regenerate_stream'),
            {'session_id': session.session_id, 'message_id': str(old_reply.pk + 999)},
        )
        self.assertEqual(response.status_code, 409)
        self.assertTrue(Message.objects.filter(pk=old_reply.pk).exists())

    def test_regenerate_without_assistant_reply_422(self):
        session = ChatSession.objects.create(user=self.admin, session_id='sess_noreply001')
        Message.objects.create(
            user=self.admin, session_id=session.session_id, role='user', type='text',
            content=json.dumps({'type': 'text', 'content': {'text': 'hi'}}),
        )
        response = self._post_json(reverse('hongwen:chat_regenerate_stream'), {'session_id': session.session_id})
        self.assertEqual(response.status_code, 422)

    def test_regenerate_requires_session_id(self):
        response = self._post_json(reverse('hongwen:chat_regenerate_stream'), {})
        self.assertEqual(response.status_code, 400)

    def test_session_rename_and_clear(self):
        session = ChatSession.objects.create(user=self.admin, session_id='sess_rename0001')
        url = reverse('hongwen:chat_session_rename', args=[session.session_id])
        response = self._post_json(url, {'title': '  Printer   issues  '})
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertEqual(session.title, 'Printer issues')
        response = self._post_json(url, {'title': ''})
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertIsNone(session.title)

    def test_session_rename_too_long_400(self):
        session = ChatSession.objects.create(user=self.admin, session_id='sess_rename0002')
        response = self._post_json(reverse('hongwen:chat_session_rename', args=[session.session_id]), {'title': 'x' * 256})
        self.assertEqual(response.status_code, 400)

    def test_session_delete_current_bootstraps_replacement(self):
        self.client.get(reverse('hongwen:chatbot'))
        session = ChatSession.objects.get(user=self.admin)
        response = self._post_json(
            reverse('hongwen:chat_session_delete', args=[session.session_id]),
            {'current_session_id': session.session_id},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['current_session_deleted'])
        self.assertNotEqual(payload['current_session_id'], session.session_id)
        self.assertFalse(ChatSession.objects.filter(session_id=session.session_id).exists())
        self.assertFalse(Message.objects.filter(session_id=session.session_id).exists())
        self.assertTrue(ChatSession.objects.filter(user=self.admin, session_id=payload['current_session_id']).exists())

    def test_session_actions_reach_foreign_sessions_for_admins(self):
        other = _plain('sessother')
        foreign = ChatSession.objects.create(user=other, session_id='sess_foreign001')
        response = self._post_json(reverse('hongwen:chat_session_rename', args=[foreign.session_id]), {'title': 'x'})
        self.assertEqual(response.status_code, 200)
        foreign.refresh_from_db()
        self.assertEqual(foreign.title, 'x')
        response = self._post_json(reverse('hongwen:chat_session_delete', args=[foreign.session_id]), {})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(ChatSession.objects.filter(pk=foreign.pk).exists())

    def test_session_actions_reject_unknown_ids(self):
        response = self._post_json(reverse('hongwen:chat_session_rename', args=['sess_nope00000']), {'title': 'x'})
        self.assertEqual(response.status_code, 404)
        response = self._post_json(reverse('hongwen:chat_session_delete', args=['sess_nope00000']), {})
        self.assertEqual(response.status_code, 404)


class AdminCrossUserChatTests(TestCase):
    """A Hongwen admin may observe any user's conversations, never write into them."""

    def setUp(self):
        self.admin = _superadmin()
        self.customer, _profile = _customer_user(username='observe_me')
        self.session = ChatSession.objects.create(user=self.customer, session_id='sess_observed1')
        Message.objects.create(
            user=self.customer, session_id='sess_observed1', role='assistant', type='text',
            content=json.dumps({'text': '您好，有什么可以帮您？'}),
        )
        Message.objects.create(
            user=self.customer, session_id='sess_observed1', role='user', type='text',
            content=json.dumps({'text': 'customer question'}),
        )
        self.client.force_login(self.admin)

    def test_admin_views_another_users_sessions(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['target_user'], self.customer)
        self.assertFalse(response.context['is_own_console'])
        summaries = response.context['session_summaries']
        self.assertEqual([s['session_id'] for s in summaries], ['sess_observed1'])
        self.assertContains(response, 'customer question')

    def test_picker_lists_only_users_with_sessions(self):
        _plain('no_sessions_at_all')
        response = self.client.get(reverse('hongwen:chatbot'))
        self.assertIn(self.customer, list(response.context['user_options']))
        self.assertNotIn(
            User.objects.get(username='no_sessions_at_all'), list(response.context['user_options']),
        )
        self.assertContains(response, 'wq-user-picker')

    def test_composer_targets_the_admins_own_session(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        composer = response.context['composer_session_id']
        self.assertNotEqual(composer, 'sess_observed1')
        self.assertTrue(response.context['staff_display'] is not None)

    def test_composer_never_falls_back_to_the_viewed_foreign_session(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        html = response.content.decode('utf-8')
        self.assertIn(
            "var composerSessionId = String(readJsonScript('wq-composer-session-data', '') || '');",
            html,
        )
        self.assertNotIn("'wq-composer-session-data', '') || sessionId", html)

    def test_send_while_viewing_foreign_never_touches_their_history(self):
        url = reverse('hongwen:chat_stream')
        before = Message.objects.filter(session_id='sess_observed1').count()
        response = self.client.post(
            url, data=json.dumps({'session_id': 'sess_observed1', 'type': 'text',
                                  'content': {'text': 'admin probe'}}),
            content_type='application/json',
        )
        # ensure_chat_session scopes the lookup to the caller, so a foreign id is
        # refused before anything is written - the admin cannot intervene.
        self.assertEqual(response.status_code, 404)
        self.assertEqual(Message.objects.filter(session_id='sess_observed1').count(), before)
        self.assertFalse(Message.objects.filter(content__icontains='admin probe').exists())

    def test_unknown_user_id_is_404(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': '00000000-0000-0000-0000-000000000000'})
        self.assertEqual(response.status_code, 404)

    def test_picker_defaults_empty_and_keeps_own_sessions(self):
        from hongwen.services import admin_chat
        admin_chat.create_admin_session(self.admin)
        response = self.client.get(reverse('hongwen:chatbot'))
        html = response.content.decode('utf-8')
        self.assertNotIn('value="me"', html)
        self.assertTrue(response.context['is_own_console'])
        # An empty selection still observes the actor's own sessions.
        self.assertEqual(response.context['target_user'], self.admin)
        self.assertContains(response, self.admin.get_full_name_display())

    def test_picker_option_text_includes_mobile(self):
        profile = HongwenProfile.objects.get(user=self.customer)
        profile.mobile = '13800138000'
        profile.save(update_fields=['mobile'])
        response = self.client.get(reverse('hongwen:chatbot'))
        self.assertContains(response, '13800138000')

    def test_picker_excludes_the_actor(self):
        from hongwen.services import admin_chat
        admin_chat.create_admin_session(self.admin)
        response = self.client.get(reverse('hongwen:chatbot'))
        options = list(response.context['user_options'])
        self.assertNotIn(self.admin, options)
        self.assertIn(self.customer, options)

    def test_own_user_id_selects_the_default_option(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.admin.pk})
        self.assertTrue(response.context['is_own_console'])

    def test_plain_user_cannot_open_the_console(self):
        self.client.force_login(_plain('nobody_console'))
        response = self.client.get(reverse('hongwen:chatbot'))
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('dashboard:dashboard'))


class SessionSearchTests(TestCase):
    """Session search stays inside the observed user's sessions."""

    def setUp(self):
        self.admin = _superadmin()
        self.a_user, _pa = _customer_user(username='observe_a')
        self.b_user, _pb = _customer_user(username='observe_b')
        ChatSession.objects.create(user=self.a_user, session_id='sess_a1')
        ChatSession.objects.create(user=self.b_user, session_id='sess_b1')
        Message.objects.create(
            user=self.a_user, session_id='sess_a1', role='user', type='text',
            content=json.dumps({'text': 'printer jam alpha-unique'}),
        )
        Message.objects.create(
            user=self.b_user, session_id='sess_b1', role='user', type='text',
            content=json.dumps({'text': 'beta-unique question'}),
        )
        self.client.force_login(self.admin)

    def test_search_filters_within_the_observed_user(self):
        response = self.client.get(
            reverse('hongwen:chatbot'), {'user_id': self.a_user.pk, 'search': 'alpha-unique'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([s['session_id'] for s in response.context['session_summaries']], ['sess_a1'])

    def test_search_matches_session_title(self):
        ChatSession.objects.create(user=self.a_user, session_id='sess_a2', title='Special title omega')
        response = self.client.get(
            reverse('hongwen:chatbot'), {'user_id': self.a_user.pk, 'search': 'omega'},
        )
        self.assertEqual([s['session_id'] for s in response.context['session_summaries']], ['sess_a2'])

    def test_search_does_not_leak_other_users(self):
        response = self.client.get(
            reverse('hongwen:chatbot'), {'user_id': self.a_user.pk, 'search': 'beta-unique'},
        )
        self.assertEqual(list(response.context['session_summaries']), [])
        other = self.client.get(
            reverse('hongwen:chatbot'), {'user_id': self.b_user.pk, 'search': 'alpha-unique'},
        )
        self.assertEqual(list(other.context['session_summaries']), [])

    def test_empty_search_is_unchanged(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.a_user.pk})
        self.assertEqual([s['session_id'] for s in response.context['session_summaries']], ['sess_a1'])


class UserListActivityColumnTests(TestCase):
    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)

    def test_list_shows_last_login(self):
        from django.utils import timezone
        user, _profile = _customer_user(username='act_login')
        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])
        response = self.client.get(reverse('hongwen:user_list'))
        html = response.content.decode('utf-8')
        self.assertContains(response, 'Last Login')
        self.assertIn(' ago', html)
        self.assertNotIn('Never', html)
        self.assertNotIn('Last chat', html)

    def test_list_falls_back_to_last_chat_activity(self):
        user, _profile = _customer_user(username='act_chat')
        ChatSession.objects.create(user=user, session_id='sess_act1')
        Message.objects.create(user=user, session_id='sess_act1', role='user', type='text',
                               content=json.dumps({'text': 'hello'}))
        response = self.client.get(reverse('hongwen:user_list'))
        html = response.content.decode('utf-8')
        self.assertIn('Last chat', html)
        self.assertNotIn('Never', html)

    def test_list_shows_never_without_activity(self):
        _customer_user(username='act_quiet')
        response = self.client.get(reverse('hongwen:user_list'))
        self.assertContains(response, 'Never')

    def test_list_query_count_is_bounded(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        for i in range(22):
            _customer_user(username='act_bulk_%02d' % i)
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(reverse('hongwen:user_list'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['profiles']), 20)
        self.assertLess(len(ctx), 40, 'expected a bounded query count, got %d' % len(ctx))


class UserResetTests(TestCase):
    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)
        self.tmp_root = tempfile.mkdtemp(prefix='hongwen-test-reset-')
        ov = override_settings(HONGWEN_PRIVATE_MEDIA_ROOT=self.tmp_root)
        ov.enable()
        self.addCleanup(ov.disable)
        self.company = Company.objects.create(name='Acme Reset', code='ACMERST', tags=[Company.HONGWEN_CUSTOMER])
        self.user, self.profile = _customer_user(username='reset_me', customer=self.company)
        self.session = ChatSession.objects.create(user=self.user, session_id='sess_reset1')
        Message.objects.create(
            user=self.user, session_id='sess_reset1', role='assistant', type='text',
            content=json.dumps({'text': '您是来自 Acme Reset 吗？',
                                'meta': {'verifying_customer_id': self.company.id}}, ensure_ascii=False),
        )

    def _url(self, profile=None):
        return reverse('hongwen:user_reset', args=[(profile or self.profile).pk])

    def test_reset_clears_customer_and_chat_state(self):
        UserProfile.objects.create(user=self.user)
        response = self.client.post(self._url(), {})
        self.assertRedirects(response, reverse('hongwen:user_list'))
        self.profile.refresh_from_db()
        self.assertIsNone(self.profile.customer_id)
        self.assertEqual(ChatSession.objects.filter(user=self.user).count(), 0)
        self.assertEqual(Message.objects.filter(user=self.user).count(), 0)
        self.assertEqual(UserProfile.objects.filter(user=self.user).count(), 0)

    def test_reset_retriggers_the_identification_greeting(self):
        from hongwen.services import chat
        self.client.post(self._url(), {})
        user = User.objects.get(pk=self.user.pk)
        state = chat.load_chat_bootstrap_state(user)
        self.assertIn('请问您来自哪家公司', state['greeting'])

    def test_reset_removes_stale_identification_meta(self):
        from hongwen.services import chat
        self.client.post(self._url(), {})
        user = User.objects.get(pk=self.user.pk)
        state = chat.load_chat_bootstrap_state(user)
        self.assertNotIn('您是来自', state['greeting'])
        self.assertTrue(state['latest_assistant_meta'].get('identifying'))

    def test_reset_preserves_staff_authority(self):
        staff = _it_admin(username='it_reset')
        profile = HongwenProfile.objects.create(user=staff, external_id='it_reset')
        self.client.post(self._url(profile), {})
        staff.refresh_from_db()
        profile.refresh_from_db()
        self.assertTrue(staff.roles.filter(code='it_administrator').exists())
        self.assertTrue(staff.check_password('pw'))
        self.assertTrue(staff.is_active)
        self.assertIsNone(profile.customer_id)

    def test_reset_allowed_on_own_account(self):
        own = HongwenProfile.objects.create(user=self.admin, external_id='root')
        response = self.client.post(self._url(own), {})
        self.assertRedirects(response, reverse('hongwen:user_list'))

    def test_reset_preserves_external_id_and_uploads_by_default(self):
        from hongwen.services.utils.file_store import private_storage, store_upload_bytes
        upload = store_upload_bytes(
            user=self.user, filename='voice.mp3', data=b'AUDIO', file_type='audio', mime_type='audio/mpeg',
        )
        name = upload.file.name
        self.client.post(self._url(), {})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.external_id, 'reset_me')
        self.assertTrue(UploadFile.objects.filter(pk=upload.pk).exists())
        self.assertTrue(private_storage().exists(name))

    def test_reset_include_uploads_deletes_rows_and_blobs(self):
        from hongwen.services.utils.file_store import private_storage, store_upload_bytes
        upload = store_upload_bytes(
            user=self.user, filename='voice.mp3', data=b'AUDIO', file_type='audio', mime_type='audio/mpeg',
        )
        name = upload.file.name
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(self._url(), {'include_uploads': 'on'})
        self.assertFalse(UploadFile.objects.filter(pk=upload.pk).exists())
        self.assertFalse(private_storage().exists(name))

    def test_reset_deletes_triage_sessions(self):
        playbook = TriagePlaybook.objects.create(slug='reset-pb', title_zh='T', symptom_summary_zh='S')
        TriageSession.objects.create(user=self.user, session_id='sess_reset1', playbook=playbook)
        self.client.post(self._url(), {})
        self.assertEqual(TriageSession.objects.filter(user=self.user).count(), 0)

    def test_reset_bumps_token_version(self):
        before = self.profile.token_version
        self.client.post(self._url(), {})
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.token_version, before + 1)

    def test_reset_get_renders_confirm_and_writes_nothing(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 200)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.customer_id, self.company.pk)
        self.assertTrue(Message.objects.filter(user=self.user).exists())

    def test_reset_confirm_page_enumerates_impact(self):
        response = self.client.get(self._url())
        impact = dict(response.context['impact'])
        self.assertEqual(impact.get('Messages'), 1)
        self.assertEqual(impact.get('Chat Sessions'), 1)

    def test_reset_denied_for_non_hongwen_admin(self):
        self.client.force_login(_plain('nobody_reset'))
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 302)
        self.assertRedirects(response, reverse('dashboard:dashboard'))


class AdminVoiceMessageTests(TestCase):
    """Console plays customer voice notes via the staff media route + shows the transcript."""

    def setUp(self):
        self.admin = _superadmin()
        self.client.force_login(self.admin)
        self.tmp_root = tempfile.mkdtemp(prefix='hongwen-test-voice-')
        ov = override_settings(HONGWEN_PRIVATE_MEDIA_ROOT=self.tmp_root)
        ov.enable()
        self.addCleanup(ov.disable)
        self.customer, self.profile = _customer_user(username='wx_voice')
        ChatSession.objects.create(user=self.customer, session_id='sess_voice1')
        self.upload = store_upload_bytes(
            user=self.customer, filename='voice.mp3', data=b'AUDIO', file_type='audio',
            mime_type='audio/mpeg', duration_seconds=5,
        )
        self.upload.transcription = '我的电脑黑屏了'
        self.upload.save(update_fields=['transcription'])
        Message.objects.create(
            user=self.customer, session_id='sess_voice1', role='user', type='audio',
            content=json.dumps({
                'type': 'audio',
                'content': {'audio_file_id': self.upload.file_id},
                'session_id': 'sess_voice1',
            }),
        )

    def test_console_history_row_carries_playable_audio_and_transcript(self):
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        self.assertEqual(response.status_code, 200)
        rows = response.context['chat_history']
        audio_rows = [r for r in rows if r.get('type') == 'audio']
        self.assertEqual(len(audio_rows), 1)
        content = audio_rows[0]['content']
        self.assertTrue(content['playable'])
        self.assertEqual(
            content['filePath'],
            reverse('hongwen:admin_media_path',
                    kwargs={'relative_path': f'{self.upload.file_id}__voice.mp3'}),
        )
        self.assertEqual(content['duration'], 5)
        self.assertEqual(content['transcription'], '我的电脑黑屏了')
        self.assertContains(response, 'wq-audio')

    def test_mixed_turn_expands_to_image_and_audio_rows_with_staff_urls(self):
        image = store_upload_bytes(
            user=self.customer, filename='shot.png', data=b'IMG', file_type='image', mime_type='image/png',
        )
        Message.objects.create(
            user=self.customer, session_id='sess_voice1', role='user', type='mixed',
            content=json.dumps({
                'type': 'mixed',
                'content': {'image_file_ids': [image.file_id], 'audio_file_id': self.upload.file_id},
                'session_id': 'sess_voice1',
            }),
        )
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        self.assertEqual(response.status_code, 200)
        rows = response.context['chat_history']
        image_rows = [r for r in rows if r.get('type') == 'image']
        self.assertEqual(len(image_rows), 1)
        self.assertEqual(
            image_rows[0]['content']['filePath'],
            reverse('hongwen:admin_media_path',
                    kwargs={'relative_path': f'{image.file_id}__shot.png'}),
        )
        audio_rows = [r for r in rows if r.get('type') == 'audio']
        self.assertEqual(len(audio_rows), 2)
        self.assertContains(response, 'wq-user-image')

    def test_kb_attachment_urls_rewritten_to_staff_route_and_served(self):
        from django.core.files.base import ContentFile
        from hongwen.services.utils.file_store import private_storage
        private_storage().save('hongwen/kb_assets/test_page_1.png', ContentFile(b'PNG'))
        self.addCleanup(private_storage().delete, 'hongwen/kb_assets/test_page_1.png')
        Message.objects.create(
            user=self.customer, session_id='sess_voice1', role='assistant', type='text',
            content=json.dumps({
                'text': '答案',
                'meta': {
                    'used_knowledge_base': True,
                    'knowledge_sources': ['doc.pdf'],
                    'attachments': [{
                        'type': 'image', 'path': 'kb_assets/test_page_1.png',
                        'url': '/api/uploads/kb_assets/test_page_1.png',
                        'source': 'doc.pdf', 'page_or_section': '第 1 页', 'caption': 'doc.pdf · 第 1 页',
                    }],
                },
            }, ensure_ascii=False),
        )
        response = self.client.get(reverse('hongwen:chatbot'), {'user_id': self.customer.pk})
        assistant = [r for r in response.context['chat_history'] if r.get('role') == 'assistant' and r.get('meta')]
        attachment = assistant[-1]['meta']['attachments'][0]
        expected = reverse('hongwen:admin_media_path', kwargs={'relative_path': 'kb_assets/test_page_1.png'})
        self.assertEqual(attachment['url'], expected)
        served = self.client.get(expected)
        self.assertEqual(served.status_code, 200)
        self.assertEqual(b''.join(served.streaming_content), b'PNG')
        self.assertContains(response, 'wq-user-video')

    def test_staff_media_path_route_is_admin_gated(self):
        from django.core.files.base import ContentFile
        from hongwen.services.utils.file_store import private_storage
        private_storage().save('hongwen/triage_assets/probe.png', ContentFile(b'TRIAGE'))
        self.addCleanup(private_storage().delete, 'hongwen/triage_assets/probe.png')
        url = reverse('hongwen:admin_media_path', kwargs={'relative_path': 'triage_assets/probe.png'})
        served = self.client.get(url)
        self.assertEqual(served.status_code, 200)
        self.assertEqual(b''.join(served.streaming_content), b'TRIAGE')
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(_plain('path_plain'))
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(denied.url, reverse('dashboard:dashboard'))
        self.client.force_login(self.admin)
        traversal = self.client.get(reverse('hongwen:admin_media_path', kwargs={'relative_path': 'a/../../etc/passwd'}))
        self.assertEqual(traversal.status_code, 404)

    def test_staff_media_route_streams_audio_and_is_admin_gated(self):
        url = reverse('hongwen:admin_media', kwargs={'file_id': self.upload.file_id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'AUDIO')
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(_plain('voice_plain'))
        denied = self.client.get(url)
        self.assertEqual(denied.status_code, 302)
        self.assertEqual(denied.url, reverse('dashboard:dashboard'))


class BackfillTranscriptCommandTests(TestCase):
    def setUp(self):
        self.tmp_root = tempfile.mkdtemp(prefix='hongwen-test-backfill-')
        ov = override_settings(HONGWEN_PRIVATE_MEDIA_ROOT=self.tmp_root)
        ov.enable()
        self.addCleanup(ov.disable)
        self.user, _profile = _customer_user(username='wx_backfill')

    def test_command_fills_empty_and_keeps_existing(self):
        from io import StringIO
        from django.core.management import call_command
        empty = store_upload_bytes(user=self.user, filename='a.mp3', data=b'A', file_type='audio', mime_type='audio/mpeg')
        filled = store_upload_bytes(user=self.user, filename='b.mp3', data=b'B', file_type='audio', mime_type='audio/mpeg')
        filled.transcription = '已有文字'
        filled.save(update_fields=['transcription'])
        with mock.patch(
                'hongwen.management.commands.backfill_hongwen_transcripts.materialize_upload_to_tempfile',
                return_value='x.mp3'), \
             mock.patch(
                'hongwen.management.commands.backfill_hongwen_transcripts.transcribe_audio_with_fallback',
                return_value={'text': '回填文字'}), \
             mock.patch('hongwen.management.commands.backfill_hongwen_transcripts.select_primary_asr_ref') as primary, \
             mock.patch('hongwen.management.commands.backfill_hongwen_transcripts.select_backup_asr_ref'):
            primary.return_value.qualified_name = 'test/asr'
            call_command('backfill_hongwen_transcripts', stdout=StringIO())
        empty.refresh_from_db()
        filled.refresh_from_db()
        self.assertEqual(empty.transcription, '回填文字')
        self.assertEqual(filled.transcription, '已有文字')
