"""Row controls must follow the view's own authorization, not Django model perms.

`can_manage_users()` accepts the Waypost (IT) administrator role, but that role grants
no `accounts.change_user` permission, so gating the buttons on `perms.*` left an
administrator with a user directory that had no controls at all.
"""
from django.test import TestCase
from django.urls import reverse

from accounts.models import AdminRole, User


class RowControlsFollowPageAccessTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(
            code='it_administrator', defaults={'name': 'Waypost Administrator'})
        self.it_admin = User.objects.create_user(username='it_dir', password='pw')
        self.it_admin.set_admin_roles(['it_administrator'])
        self.other = User.objects.create_user(username='managed_row', password='pw')

    def test_it_administrator_can_reach_the_directory(self):
        self.assertTrue(self.it_admin.can_manage_users())
        self.assertFalse(self.it_admin.is_superuser)
        self.assertFalse(self.it_admin.has_perm('accounts.change_user'))

    def test_row_controls_render_without_model_perms(self):
        self.client.force_login(self.it_admin)
        response = self.client.get(reverse('accounts:user_list'))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode('utf-8')
        self.assertIn(reverse('accounts:user_edit', args=[self.other.pk]), body)
        self.assertIn(reverse('accounts:user_delete', args=[self.other.pk]), body)
        self.assertIn(reverse('accounts:user_create'), body)

    def test_no_controls_for_the_viewer_themself(self):
        self.client.force_login(self.it_admin)
        body = self.client.get(reverse('accounts:user_list')).content.decode('utf-8')
        self.assertNotIn(reverse('accounts:user_delete', args=[self.it_admin.pk]), body)

    def test_unauthorised_user_gets_nothing(self):
        plain = User.objects.create_user(username='nobody_dir', password='pw')
        self.client.force_login(plain)
        self.assertEqual(self.client.get(reverse('accounts:user_list')).status_code, 403)
