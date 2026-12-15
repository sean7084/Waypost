"""Waypost account hard-delete: cascade impact page and the refusal guards."""
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from accounts.models import AdminRole, User
from hongwen.models import ChatSession, HongwenProfile


class UserDeleteTests(TestCase):
    def setUp(self):
        AdminRole.objects.get_or_create(
            code='it_administrator', defaults={'name': 'IT Administrator'})
        self.superuser = User.objects.create_superuser(
            username='root_del', email='r@x.com', password='pw')
        self.victim = User.objects.create_user(username='victim', password='pw')

    def url(self, user=None):
        return reverse('accounts:user_delete', args=[(user or self.victim).pk])

    def _give_children(self):
        HongwenProfile.objects.create(user=self.victim, external_id='victim_ext')
        ChatSession.objects.create(user=self.victim, session_id='wq_del_1')

    def test_confirm_page_lists_cascade_impact(self):
        self._give_children()
        self.client.force_login(self.superuser)
        response = self.client.get(self.url())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['impact'])
        labels = [label for label, _count in response.context['impact']]
        self.assertIn('chat sessions', [str(label).lower() for label in labels])

    def test_post_deletes_user_and_children(self):
        self._give_children()
        self.client.force_login(self.superuser)
        response = self.client.post(self.url())
        self.assertEqual(response.status_code, 302)
        self.assertFalse(User.objects.filter(pk=self.victim.pk).exists())
        self.assertFalse(ChatSession.objects.filter(session_id='wq_del_1').exists())
        self.assertFalse(HongwenProfile.objects.filter(external_id='victim_ext').exists())

    def test_self_delete_refused_on_get_and_post(self):
        actor = User.objects.create_user(username='it_self', password='pw')
        actor.set_admin_roles(['it_administrator'])
        self.client.force_login(actor)
        target = self.url(actor)
        self.assertEqual(self.client.get(target).status_code, 302)
        self.assertEqual(self.client.post(target).status_code, 302)
        self.assertTrue(User.objects.filter(pk=actor.pk).exists())

    def test_superuser_target_refused(self):
        self.client.force_login(self.superuser)
        target = self.url(self.superuser)
        self.assertEqual(self.client.get(target).status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.superuser.pk).exists())

    def test_last_admin_refused(self):
        # Actor holds only add_user: passes can_manage_users() but is not itself
        # counted as an admin, so deleting the only it_administrator is refused.
        actor = User.objects.create_user(username='perm_actor', password='pw')
        actor.user_permissions.add(Permission.objects.get(
            content_type__app_label='accounts', codename='add_user'))
        target = User.objects.create_user(username='only_it_admin', password='pw')
        target.set_admin_roles(['it_administrator'])
        self.superuser.is_active = False
        self.superuser.save(update_fields=['is_active'])
        self.client.force_login(actor)
        self.assertEqual(self.client.get(self.url(target)).status_code, 302)
        self.assertEqual(self.client.post(self.url(target)).status_code, 302)
        self.assertTrue(User.objects.filter(pk=target.pk).exists())

    def test_non_manager_forbidden(self):
        plain = User.objects.create_user(username='plain_del', password='pw')
        self.client.force_login(plain)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.post(self.url()).status_code, 403)

    def test_zh_banner_has_no_doubled_prefix(self):
        with translation.override('zh-cn'):
            self.client.force_login(self.superuser)
            response = self.client.post(self.url(), follow=True)
        content = response.content.decode('utf-8')
        self.assertIn('已删除。', content)
        self.assertNotIn('已已', content)
