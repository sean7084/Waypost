import datetime
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from accounts.models import AdminRole, User
from companies.models import Company
from hongwen.models import ChatSession, HongwenProfile
from inspections.models import InspectionBatch


class MergeDuplicateUsersTests(TestCase):
    def setUp(self):
        self.base = User.objects.create_user(
            username='sean.liu@x.com', email='sean.liu@x.com', password='pw')
        self.dup = User.objects.create_user(
            username='sean.liu@x.com_h7', password=None)
        self.dup.set_unusable_password()
        self.dup.save()
        self.role_a, _ = AdminRole.objects.get_or_create(
            code='it_administrator', defaults={'name': 'Waypost Administrator'})
        self.role_b, _ = AdminRole.objects.get_or_create(
            code='hongwen_administrator', defaults={'name': 'Hongwen Administrator'})
        self.base.roles.add(self.role_a)
        self.dup.roles.add(self.role_b)
        self.profile = HongwenProfile.objects.create(
            user=self.dup, external_id='wx_dup_openid')
        self.session = ChatSession.objects.create(
            user=self.dup, session_id='sess_dup_1')

    def _run(self, *extra):
        out = StringIO()
        call_command('merge_duplicate_users', '--keep', self.base.username,
                     '--merge', self.dup.username, *extra, stdout=out)
        return out.getvalue()

    def test_dry_run_writes_nothing(self):
        text = self._run()
        self.assertIn('DRY-RUN', text)
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.user_id, self.dup.pk)
        self.assertEqual(self.session.user_id, self.dup.pk)
        self.assertEqual(set(self.base.roles.values_list('code', flat=True)),
                         {'it_administrator'})

    def test_apply_moves_history_unions_roles_and_deletes_duplicate(self):
        self._run('--apply')
        self.assertFalse(User.objects.filter(pk=self.dup.pk).exists())
        self.profile.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(self.profile.user_id, self.base.pk)
        self.assertEqual(self.session.user_id, self.base.pk)
        # survivor keeps its own role and gains the duplicate's
        self.assertEqual(set(self.base.roles.values_list('code', flat=True)),
                         {'it_administrator', 'hongwen_administrator'})
        self.assertTrue(self.base.has_usable_password())
        self.assertEqual(self.base.email, 'sean.liu@x.com')

    def test_conflict_is_refused_and_changes_nothing(self):
        HongwenProfile.objects.create(user=self.base, external_id='wx_base_openid')
        with self.assertRaises(CommandError):
            self._run('--apply')
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.user_id, self.dup.pk)
        self.assertEqual(HongwenProfile.objects.count(), 2)

    def test_foreign_key_not_named_user_is_reassigned(self):
        company = Company.objects.create(name='Acme', code='ACME')
        batch = InspectionBatch.objects.create(
            name='b', company=company, created_by=self.dup,
            start_date=datetime.date(2026, 9, 1), end_date=datetime.date(2026, 9, 2))
        self._run('--apply')
        batch.refresh_from_db()
        self.assertEqual(batch.created_by_id, self.base.pk)

    def test_auto_finds_the_suffixed_pair(self):
        out = StringIO()
        call_command('merge_duplicate_users', '--auto', stdout=out)
        text = out.getvalue()
        self.assertIn(self.dup.username, text)
        self.assertIn(self.base.username, text)

    def test_survivor_gains_missing_contact_detail_only(self):
        self.dup.phone_number = '+8613800000000'
        self.dup.save(update_fields=['phone_number'])
        self.base.phone_number = '+8613900000000'
        self.base.save(update_fields=['phone_number'])
        self._run('--apply')
        self.base.refresh_from_db()
        self.assertEqual(self.base.phone_number, '+8613900000000')


class PhoneFinderAndMergeServiceTests(TestCase):
    def setUp(self):
        self.base = User.objects.create_user(username='staff_ph', password='pw')
        self.base.phone_number = '+86 138 0013 8000'
        self.base.save(update_fields=['phone_number'])
        self.dup = User.objects.create_user(username='wx_phone_dup', password=None)
        self.dup.set_unusable_password()
        self.dup.save()
        self.profile = HongwenProfile.objects.create(
            user=self.dup, external_id='wx_phone_dup', mobile='13800138000')

    def _run(self, *args):
        out = StringIO()
        call_command('merge_duplicate_users', *args, stdout=out)
        return out.getvalue()

    def test_phone_finder_matches_normalised_numbers(self):
        text = self._run('--phone', '13800138000')
        self.assertIn('DRY-RUN', text)
        self.assertIn(self.dup.username, text)
        self.assertIn(self.base.username, text)
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())

    def test_phone_finder_refuses_ambiguous_match(self):
        other = User.objects.create_user(username='other_ph', password='pw')
        other.phone_number = '13800138000'
        other.save(update_fields=['phone_number'])
        with self.assertRaises(CommandError):
            self._run('--phone', '13800138000')

    def test_phone_finder_refuses_when_no_match(self):
        with self.assertRaises(CommandError):
            self._run('--phone', '13999999999')

    def test_phone_finder_ignores_too_short_digits(self):
        with self.assertRaises(CommandError):
            self._run('--phone', '123')

    def test_merge_writes_audit_log_and_bumps_token_version(self):
        from accounts.models import AccountMergeLog
        before_tv = self.profile.token_version
        self._run('--phone', '13800138000', '--apply')
        self.assertFalse(User.objects.filter(pk=self.dup.pk).exists())
        profile = HongwenProfile.objects.get(user=self.base)
        self.assertEqual(profile.token_version, before_tv + 1)
        log = AccountMergeLog.objects.get()
        self.assertEqual(log.merged_username, 'wx_phone_dup')
        self.assertEqual(log.trigger, 'cli')
        self.assertEqual(log.kept_user_id, self.base.pk)

    def test_merge_refuses_company_user_conflict_before_writing(self):
        from companies.models import Company, CompanyUser
        company = Company.objects.create(name='Co', code='CO')
        CompanyUser.objects.create(company=company, user=self.base)
        CompanyUser.objects.create(company=company, user=self.dup)
        with self.assertRaises(CommandError):
            self._run('--phone', '13800138000', '--apply')
        self.assertTrue(User.objects.filter(pk=self.dup.pk).exists())
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.user_id, self.dup.pk)
