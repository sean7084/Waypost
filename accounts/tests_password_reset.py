"""Tests for the self-service email password reset (WS1)."""
import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

User = get_user_model()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetFlowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='resetter@example.com', email='resetter@example.com',
            password='OldStrong123!', is_active=True,
        )

    def _confirm_url(self):
        self.client.post(reverse('accounts:password_reset'), {'email': 'resetter@example.com'})
        self.assertEqual(len(mail.outbox), 1)
        m = re.search(r'https?://\S+', mail.outbox[0].body)
        self.assertIsNotNone(m, mail.outbox[0].body)
        # Django 5.2 two-step: the token URL 302-redirects to a token-less
        # "set-password" URL that validates via the session. Follow it and
        # return the final (token-less) URL.
        g = self.client.get(m.group(0), follow=True)
        return g.redirect_chain[-1][0] if g.redirect_chain else m.group(0)

    def test_request_sends_link_and_redirects(self):
        resp = self.client.post(reverse('accounts:password_reset'), {'email': 'resetter@example.com'})
        self.assertRedirects(resp, reverse('accounts:password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('password-reset', mail.outbox[0].body)

    def test_confirm_changes_password(self):
        url = self._confirm_url()
        get = self.client.get(url)
        self.assertEqual(get.status_code, 200)
        post = self.client.post(url, {'new_password1': 'BrandNew456!', 'new_password2': 'BrandNew456!'})
        self.assertRedirects(post, reverse('accounts:password_reset_complete'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('BrandNew456!'))
        self.assertFalse(self.user.check_password('OldStrong123!'))

    def test_token_single_use(self):
        url = self._confirm_url()
        self.client.post(url, {'new_password1': 'BrandNew456!', 'new_password2': 'BrandNew456!'})
        second = self.client.get(url)
        self.assertContains(second, 'invalid or has expired', status_code=200)

    def test_unknown_email_no_mail(self):
        resp = self.client.post(reverse('accounts:password_reset'), {'email': 'nobody@example.com'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(len(mail.outbox), 0)

    def test_inactive_user_no_mail(self):
        self.user.is_active = False
        self.user.save()
        self.client.post(reverse('accounts:password_reset'), {'email': 'resetter@example.com'})
        self.assertEqual(len(mail.outbox), 0)

    def test_unusable_password_user_no_mail(self):
        # WeChat-only Hongwen customers have unusable passwords → excluded.
        u = User.objects.create_user(username='wx_only', email='wx@example.com')
        u.set_unusable_password()
        u.save()
        self.client.post(reverse('accounts:password_reset'), {'email': 'wx@example.com'})
        self.assertEqual(len(mail.outbox), 0)
