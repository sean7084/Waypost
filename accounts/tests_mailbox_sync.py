"""Resilience tests for the mailbox inbox page and its sync sockets.

The inbox view used to open a live IMAP/POP3 connection synchronously inside
``get_queryset`` with no guard and no socket timeout: any network/DNS/TLS/auth
failure surfaced as an HTTP 500 on ``/accounts/mailbox/``. These tests lock the
two fixes — a failed auto-sync degrades to a banner + cached mail, and every
mailbox socket is constructed with a bounded timeout.
"""

import imaplib
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.crypto import encrypt_secret
from accounts.models import ReceivedEmailMessage, UserMailboxSettings

User = get_user_model()


class MailboxInboxResilienceTests(TestCase):
    def _order_manager_with_mailbox(self, username='mboxmgr'):
        owner = User.objects.create_superuser(username=username, email=f'{username}@example.com', password='pw')
        mailbox = UserMailboxSettings.objects.create(
            user=owner,
            email_address=f'{username}@example.com',
            username=username,
            auto_sync_enabled=True,
            is_active=True,
        )
        mailbox.encrypted_password = encrypt_secret('app-password')
        mailbox.save()
        return owner, mailbox

    def _seed_cached_message(self, mailbox, subject='Cached line'):
        return ReceivedEmailMessage.objects.create(
            mailbox=mailbox,
            direction=ReceivedEmailMessage.MessageDirection.INBOX,
            external_id='INBOX:1',
            folder_name='INBOX',
            subject=subject,
            sender='vendor@example.com',
            recipients='me@example.com',
            body_preview='the cached preview',
            body_text='the cached body',
        )

    def test_inbox_renders_cached_mail_when_auto_sync_fails(self):
        owner, mailbox = self._order_manager_with_mailbox()
        message = self._seed_cached_message(mailbox)

        with mock.patch('accounts.views.maybe_auto_sync_mailbox', side_effect=imaplib.IMAP4.error('server went away')):
            self.client.force_login(owner)
            response = self.client.get(reverse('accounts:mailbox_inbox'))

        self.assertEqual(response.status_code, 200)
        self.assertIn(message, list(response.context['mailbox_messages']))
        mailbox.refresh_from_db()
        self.assertEqual(mailbox.last_connection_status, 'failed')
        self.assertIn('server went away', mailbox.last_connection_message)

    def test_inbox_without_mailbox_still_renders(self):
        owner = User.objects.create_superuser(username='nombox', email='nombox@example.com', password='pw')
        self.client.force_login(owner)
        response = self.client.get(reverse('accounts:mailbox_inbox'))
        self.assertEqual(response.status_code, 200)


class MailboxSocketTimeoutTests(TestCase):
    def _imap_mailbox(self):
        owner = User.objects.create_superuser(username='mboxtimeout', email='mboxtimeout@example.com', password='pw')
        mailbox = UserMailboxSettings.objects.create(
            user=owner,
            email_address='mboxtimeout@example.com',
            username='mboxtimeout',
            receive_protocol=UserMailboxSettings.ReceiveProtocol.IMAP,
            imap_host='imap.example.com',
            imap_port=993,
            imap_security=UserMailboxSettings.ConnectionSecurity.SSL_TLS,
        )
        mailbox.encrypted_password = encrypt_secret('app-password')
        mailbox.save()
        return mailbox

    def test_imap_ssl_connection_is_given_a_socket_timeout(self):
        from accounts import mailbox_sync

        mailbox = self._imap_mailbox()
        with mock.patch.object(mailbox_sync.imaplib, 'IMAP4_SSL') as imap_cls, \
                mock.patch('accounts.rfq_ai.process_pending_rfq_messages'):
            imap_cls.return_value.select.return_value = ('NO', [b'0'])
            mailbox_sync.sync_mailbox_messages(mailbox)

        imap_cls.assert_called_once()
        _args, kwargs = imap_cls.call_args
        self.assertEqual(kwargs.get('timeout'), mailbox_sync.SYNC_SOCKET_TIMEOUT_SECONDS)

    def test_pop3_connection_is_given_a_socket_timeout(self):
        from accounts import mailbox_sync

        owner = User.objects.create_superuser(username='mboxpop3', email='mboxpop3@example.com', password='pw')
        mailbox = UserMailboxSettings.objects.create(
            user=owner,
            email_address='mboxpop3@example.com',
            username='mboxpop3',
            receive_protocol=UserMailboxSettings.ReceiveProtocol.POP3,
            pop3_host='pop.example.com',
            pop3_port=995,
            pop3_security=UserMailboxSettings.ConnectionSecurity.SSL_TLS,
        )
        mailbox.encrypted_password = encrypt_secret('app-password')
        mailbox.save()

        with mock.patch.object(mailbox_sync.poplib, 'POP3_SSL') as pop_cls, \
                mock.patch('accounts.rfq_ai.process_pending_rfq_messages'):
            pop_cls.return_value.list.return_value = (b'+OK', [])
            mailbox_sync.sync_mailbox_messages(mailbox)

        pop_cls.assert_called_once()
        _args, kwargs = pop_cls.call_args
        self.assertEqual(kwargs.get('timeout'), mailbox_sync.SYNC_SOCKET_TIMEOUT_SECONDS)
