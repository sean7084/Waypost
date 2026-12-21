"""FE invite codes are visible to admins and never editable through the form."""
from django.test import TestCase
from django.urls import reverse

from accounts.forms import SuperuserUserForm, UserRegistrationForm
from accounts.models import AdminRole, User


class InviteCodeVisibilityTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(code='inspection_engineer', defaults={'name': 'Field Engineer'})
        AdminRole.objects.get_or_create(code='it_administrator', defaults={'name': 'IT Administrator'})
        self.fe = User.objects.create_user(username='fe1', password='pw')
        self.fe.set_admin_roles(['inspection_engineer'])
        self.fe.refresh_from_db()

    def _it_admin(self):
        admin = User.objects.create_user(username='itadmin', password='pw')
        admin.set_admin_roles(['it_administrator'])
        return admin

    def test_fe_gets_an_invite_code(self):
        self.assertTrue(self.fe.invite_code)

    def test_registration_form_exposes_readonly_invite_code(self):
        form = UserRegistrationForm()
        self.assertIn('invite_code', form.fields)
        self.assertIn('wechat_id', form.fields)
        self.assertTrue(form.fields['invite_code'].disabled)

    def test_superuser_form_exposes_readonly_invite_code(self):
        form = SuperuserUserForm()
        self.assertTrue(form.fields['invite_code'].disabled)

    def test_it_admin_edit_page_shows_invite_code(self):
        self.client.force_login(self._it_admin())
        response = self.client.get(reverse('accounts:user_edit', args=[self.fe.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.fe.invite_code)

    def test_user_list_shows_invite_code(self):
        self.client.force_login(self._it_admin())
        response = self.client.get(reverse('accounts:user_list'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.fe.invite_code)
