from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from accounts.models import User


class ActivationBannerTests(TestCase):
    """The banner read "已已激活": the outer zh string supplied 已 and so did {status}."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='banner_root', email='root@example.com', password='pw')
        self.target = User.objects.create_user(
            username='banner_target', email='target@example.com',
            password='pw', is_active=False)
        self.client.force_login(self.admin)

    def _toggle_and_read(self):
        response = self.client.post(
            reverse('accounts:user_toggle_status', args=[self.target.pk]), follow=True)
        return response, list(response.context['messages']) if response.context else []

    def test_activated_banner_has_no_doubled_prefix(self):
        with translation.override('zh-cn'):
            response, msgs = self._toggle_and_read()
            text = ' '.join(str(m) for m in msgs)
            self.assertIn('已激活', text)
            self.assertNotIn('已已', text)
            self.assertIn(self.target.username, text)

    def test_deactivated_banner_has_no_doubled_prefix(self):
        self.target.is_active = True
        self.target.save(update_fields=['is_active'])
        with translation.override('zh-cn'):
            response, msgs = self._toggle_and_read()
            text = ' '.join(str(m) for m in msgs)
            self.assertIn('已停用', text)
            self.assertNotIn('已已', text)

    def test_english_banner_is_unchanged(self):
        with translation.override('en-us'):
            response, msgs = self._toggle_and_read()
            text = ' '.join(str(m) for m in msgs)
            self.assertIn('has been activated', text)
