"""Single superuser marker: is_superuser only, with the role backfill migration."""
import importlib

from django.apps import apps as django_apps
from django.test import TestCase

from accounts.forms import SuperuserUserForm
from accounts.models import AdminRole, User


class SuperuserPredicateTests(TestCase):
    def test_is_superadmin_equals_flag(self):
        self.assertFalse(User(username='u1').is_superadmin())
        self.assertTrue(User(username='u2', is_superuser=True).is_superadmin())


class SuperadminRoleMigrationTests(TestCase):
    def setUp(self):
        self.role = AdminRole.objects.create(code='superadmin', name='Superadmin')
        self.holder = User.objects.create_user(username='role_holder', password='pw')
        self.holder.roles.add(self.role)

    def test_backfill_then_delete(self):
        m30 = importlib.import_module('accounts.migrations.0030_backfill_superuser_from_role')
        m30.forwards(django_apps, None)
        self.holder.refresh_from_db()
        self.assertTrue(self.holder.is_superuser)
        self.assertFalse(self.holder.roles.filter(code='superadmin').exists())
        m31 = importlib.import_module('accounts.migrations.0031_delete_superadmin_role')
        m31.forwards(django_apps, None)
        self.assertFalse(AdminRole.objects.filter(code='superadmin').exists())


class SuperuserFormTests(TestCase):
    def setUp(self):
        self.actor = User.objects.create_superuser(
            username='form_root', email='f@x.com', password='pw')
        self.other = User.objects.create_superuser(
            username='form_other', email='o@x.com', password='pw')
        self.plain = User.objects.create_user(username='form_plain', password='pw')

    def _form(self, instance, data):
        return SuperuserUserForm(data, instance=instance)

    def _data(self, username, **overrides):
        data = {
            'username': username, 'email': f'{username}@x.com', 'first_name': 'A',
            'last_name': 'B', 'language_preference': 'zh-cn', 'timezone': 'Asia/Shanghai',
            'is_active': 'on', 'must_change_password': 'on',
        }
        data.update(overrides)
        return data

    def test_promotes_a_plain_user(self):
        form = self._form(self.plain, self._data('form_plain', is_superuser='on'))
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.plain.refresh_from_db()
        self.assertTrue(self.plain.is_superuser)

    def test_last_superuser_cannot_be_demoted(self):
        self.other.is_active = False
        self.other.save(update_fields=['is_active'])
        form = self._form(self.actor, self._data('form_root'))
        self.assertFalse(form.is_valid())
        self.assertIn('is_superuser', form.errors)

    def test_superuser_must_be_active(self):
        data = self._data('form_plain', is_superuser='on')
        data.pop('is_active')
        form = self._form(self.plain, data)
        self.assertFalse(form.is_valid())
        self.assertIn('is_superuser', form.errors)
