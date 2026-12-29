"""Tests for the HongwenClientConfig mini-program version gate."""
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from rest_framework.test import APIClient

from hongwen.models import HongwenClientConfig


class ClientConfigModelTests(TestCase):
    def test_get_solo_returns_unsaved_defaults_without_row(self):
        self.assertFalse(HongwenClientConfig.objects.exists())
        config = HongwenClientConfig.get_solo()
        self.assertEqual(config.pk, 1)
        self.assertEqual(config.hongwen_min_version, '')
        self.assertFalse(config.hongwen_force_update)
        self.assertEqual(config.staff_min_version, '')
        self.assertFalse(config.staff_force_update)
        self.assertFalse(HongwenClientConfig.objects.exists())

    def test_get_solo_returns_existing_row(self):
        HongwenClientConfig.objects.create(pk=1, hongwen_min_version='1.1.0', hongwen_force_update=True)
        config = HongwenClientConfig.get_solo()
        self.assertEqual(config.hongwen_min_version, '1.1.0')
        self.assertTrue(config.hongwen_force_update)


class ClientConfigEndpointTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_hongwen_client_config_anonymous_defaults(self):
        response = self.client.get('/api/v1/hongwen/client-config')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'min_version': '', 'force_update': False, 'latest_version': ''})

    def test_inspections_client_config_anonymous_defaults(self):
        response = self.client.get('/api/v1/inspections/client-config')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'min_version': '', 'force_update': False, 'latest_version': ''})

    def test_endpoints_return_stored_values_without_auth(self):
        HongwenClientConfig.objects.create(
            pk=1,
            hongwen_min_version='1.0.5',
            hongwen_latest_version='1.0.6',
            hongwen_force_update=True,
            staff_min_version='1.0.1',
            staff_latest_version='1.0.2',
            staff_force_update=False,
        )
        hongwen = self.client.get('/api/v1/hongwen/client-config')
        self.assertEqual(hongwen.json(), {'min_version': '1.0.5', 'force_update': True, 'latest_version': '1.0.6'})
        staff = self.client.get('/api/v1/inspections/client-config')
        self.assertEqual(staff.json(), {'min_version': '1.0.1', 'force_update': False, 'latest_version': '1.0.2'})

    def test_invalid_authorization_header_does_not_block_anonymous_read(self):
        self.client.credentials(HTTP_AUTHORIZATION='Bearer not-a-token')
        response = self.client.get('/api/v1/hongwen/client-config')
        self.assertEqual(response.status_code, 200)


class SetMPClientConfigCommandTests(TestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command('set_mp_client_config', *args, stdout=out)
        return out.getvalue()

    def test_show_without_args_prints_defaults_and_creates_no_row(self):
        output = self.run_command('--show')
        self.assertIn("hongwen: min_version='' latest_version='' force_update=False", output)
        self.assertIn("staff: min_version='' latest_version='' force_update=False", output)
        self.assertFalse(HongwenClientConfig.objects.exists())

    def test_set_hongwen_then_staff_does_not_clobber_hongwen(self):
        self.run_command(
            '--client', 'hongwen', '--min-version', '1.0.5', '--latest-version', '1.0.5', '--force-update',
        )
        self.run_command('--client', 'staff', '--min-version', '1.0.1', '--force-update')
        config = HongwenClientConfig.objects.get(pk=1)
        self.assertEqual(config.hongwen_min_version, '1.0.5')
        self.assertEqual(config.hongwen_latest_version, '1.0.5')
        self.assertTrue(config.hongwen_force_update)
        self.assertEqual(config.staff_min_version, '1.0.1')
        self.assertEqual(config.staff_latest_version, '')
        self.assertTrue(config.staff_force_update)

    def test_no_force_update_and_show_single_client(self):
        self.run_command('--client', 'hongwen', '--min-version', '1.0.5', '--force-update')
        output = self.run_command(
            '--client', 'hongwen', '--min-version', '1.0.5', '--no-force-update', '--show',
        )
        self.assertIn('force_update=False', output)
        self.assertNotIn('staff:', output)
        config = HongwenClientConfig.objects.get(pk=1)
        self.assertEqual(config.hongwen_min_version, '1.0.5')
        self.assertFalse(config.hongwen_force_update)

    def test_client_without_fields_errors(self):
        with self.assertRaises(CommandError):
            self.run_command('--client', 'hongwen')
