"""Web login guards: forced temp-password change and field-engineer-only accounts."""
from django.test import TestCase
from django.urls import reverse

from accounts.models import AdminRole, User


class TempPasswordEnforcementTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='temp_user', password='TempPass!234', email='t@example.com',
        )
        self.user.must_change_password = True
        self.user.save(update_fields=['must_change_password'])

    def test_temp_password_login_redirects_to_change_password(self):
        response = self.client.post(reverse('accounts:login'), {
            'username': 'temp_user', 'password': 'TempPass!234',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], reverse('accounts:change_password'))

    def test_changing_password_clears_the_flag(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('accounts:change_password'), {
            'old_password': 'TempPass!234',
            'new_password1': 'BrandNewPass!234',
            'new_password2': 'BrandNewPass!234',
        })
        self.assertEqual(response.status_code, 302)
        self.user.refresh_from_db()
        self.assertFalse(self.user.must_change_password)

    def test_normal_login_goes_to_dashboard(self):
        self.user.must_change_password = False
        self.user.save(update_fields=['must_change_password'])
        response = self.client.post(reverse('accounts:login'), {
            'username': 'temp_user', 'password': 'TempPass!234',
        })
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(response['Location'], reverse('accounts:change_password'))


class FieldEngineerWebLoginTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(code='inspection_engineer', defaults={'name': 'Field Engineer'})
        AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT Administrator'})

    def _user(self, username):
        return User.objects.create_user(username=username, password='pw')

    def test_fe_only_cannot_login_web(self):
        user = self._user('fe_only')
        user.set_admin_roles(['inspection_engineer'])
        self.assertFalse(user.can_login_web())
        response = self.client.post(reverse('accounts:login'), {
            'username': 'fe_only', 'password': 'pw',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_fe_plus_admin_can_login_web(self):
        user = self._user('fe_admin')
        user.set_admin_roles(['inspection_engineer', 'it_administrator'])
        self.assertTrue(user.can_login_web())

    def test_superuser_with_no_roles_can_login_web(self):
        admin = User.objects.create_superuser(username='root', email='r@x.com', password='pw')
        self.assertTrue(admin.can_login_web())

    def test_fe_only_password_is_made_unusable_by_admin_form(self):
        from accounts.forms import _enforce_field_engineer_password
        user = self._user('fe_form')
        user.set_admin_roles(['inspection_engineer'])
        self.assertTrue(user.has_usable_password())
        _enforce_field_engineer_password(user)
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())
