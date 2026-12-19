"""Automatic phone binding: an attested phone merges into the unique matching account."""
from unittest import mock

from django.test import TestCase
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from accounts.models import AccountMergeLog, User
from companies.models import Company, CompanyUser
from hongwen.models import ChatSession, HongwenProfile
from hongwen.services import registries
from hongwen.services.auth import _tokens_for_profile

GET_PHONE_URL = '/api/v1/hongwen/auth/get-phone'
PHONE = '13311827833'


def _access(user):
    access, _refresh = _tokens_for_profile(user.hongwen_profile)
    return access


class PhoneBindViewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.survivor = User.objects.create_user(username='sean.liu@hengji-info.com', password='pw')
        self.survivor.phone_number = '+86 133 1182 7833'
        self.survivor.save(update_fields=['phone_number'])
        self.survivor_profile = HongwenProfile.objects.create(
            user=self.survivor, external_id='sean.liu@hengji-info.com')
        self.dup = User.objects.create_user(username='wx_phone_bind', password=None)
        self.dup.set_unusable_password()
        self.dup.save()
        self.dup_profile = HongwenProfile.objects.create(
            user=self.dup, external_id='wx_phone_bind')
        self.session = ChatSession.objects.create(user=self.dup, session_id='sess_bind1')

    def _post(self, user, phone=PHONE):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + _access(user))
        with mock.patch('api.hongwen_auth_views.get_phone_number', return_value=phone) as m:
            res = self.client.post(GET_PHONE_URL, {'code': 'phone-code'}, format='json')
        return res

    def test_unique_phone_match_merges_and_remints(self):
        res = self._post(self.dup)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.data.get('merged'))
        self.assertEqual(res.data['status'], 'ok')
        self.assertEqual(res.data['user']['external_id'], 'sean.liu@hengji-info.com')
        self.assertFalse(User.objects.filter(pk=self.dup.pk).exists())
        self.session.refresh_from_db()
        self.assertEqual(self.session.user_id, self.survivor.pk)
        self.survivor_profile.refresh_from_db()
        token = AccessToken(res.data['auth_token'])
        self.assertEqual(token['tv'], self.survivor_profile.token_version)
        self.assertIn('wx_phone_bind', self.survivor_profile.previous_external_ids)

    def test_ambiguous_match_does_not_merge_but_succeeds(self):
        other = User.objects.create_user(username='other_holder', password='pw')
        other.phone_number = PHONE
        other.save(update_fields=['phone_number'])
        res = self._post(self.dup)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, {'status': 'success', 'phone': PHONE})
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())

    def test_no_match_keeps_response_shape(self):
        res = self._post(self.dup, phone='13900000000')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, {'status': 'success', 'phone': '13900000000'})
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())

    def test_privileged_survivor_keeps_authority(self):
        from accounts.models import AdminRole
        role, _ = AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT'})
        self.survivor.roles.add(role)
        self.survivor.is_staff = True
        self.survivor.save()
        res = self._post(self.dup)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.data.get('merged'))
        self.survivor.refresh_from_db()
        self.assertTrue(self.survivor.is_active)
        self.assertTrue(self.survivor.is_staff)
        self.assertTrue(self.survivor.check_password('pw'))
        self.assertTrue(self.survivor.roles.filter(code='it_administrator').exists())

    def test_merge_writes_audit_log_and_bumps_token_version(self):
        before_tv = self.survivor_profile.token_version
        self._post(self.dup)
        log = AccountMergeLog.objects.get()
        self.assertEqual(log.merged_username, 'wx_phone_bind')
        self.assertEqual(log.trigger, 'get_phone')
        self.assertEqual(log.kept_user_id, self.survivor.pk)
        self.assertEqual(log.phone_last4, '7833')
        self.survivor_profile.refresh_from_db()
        self.assertEqual(self.survivor_profile.token_version, before_tv + 1)

    def test_company_user_conflict_refuses_without_writing(self):
        company = Company.objects.create(name='Co', code='CO')
        CompanyUser.objects.create(company=company, user=self.survivor)
        CompanyUser.objects.create(company=company, user=self.dup)
        res = self._post(self.dup)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data, {'status': 'success', 'phone': PHONE})
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())
        self.assertEqual(AccountMergeLog.objects.count(), 0)

    def test_previous_external_id_keeps_tts_stream_authorized(self):
        entry = registries.register_tts_stream(
            user=self.dup, audio=b'ID3-mp3', model='m', voice='v')
        stream_url = '/api/v1/hongwen/speak/stream/%s' % entry['stream_id']
        res = self._post(self.dup)
        self.assertTrue(res.data.get('merged'))
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + res.data['auth_token'])
        play = self.client.get(stream_url)
        self.assertEqual(play.status_code, 200)
        self.assertEqual(play.content, b'ID3-mp3')

    def test_absorbed_profile_carries_the_attested_mobile(self):
        # get_phone_number writes mobile onto the caller's (duplicate) profile just before
        # the merge; the absorb branch used to delete that profile without carrying it.
        self.dup_profile.mobile = PHONE
        self.dup_profile.save(update_fields=['mobile'])
        res = self._post(self.dup)
        self.assertTrue(res.data.get('merged'))
        self.survivor_profile.refresh_from_db()
        self.assertEqual(self.survivor_profile.mobile, PHONE)

    def test_absorbed_profile_keeps_the_survivors_mobile(self):
        self.survivor_profile.mobile = '13900000000'
        self.survivor_profile.save(update_fields=['mobile'])
        self.dup_profile.mobile = PHONE
        self.dup_profile.save(update_fields=['mobile'])
        res = self._post(self.dup)
        self.assertTrue(res.data.get('merged'))
        self.survivor_profile.refresh_from_db()
        self.assertEqual(self.survivor_profile.mobile, '13900000000')
