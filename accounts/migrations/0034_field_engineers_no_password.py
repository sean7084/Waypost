"""Field-engineer-only accounts carry no web password."""
from django.contrib.auth.hashers import make_password
from django.db import migrations


def forwards(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    AdminRole = apps.get_model('accounts', 'AdminRole')
    fe_role = AdminRole.objects.filter(code='inspection_engineer').first()
    if fe_role is None:
        return
    for user in User.objects.filter(roles=fe_role, is_active=True).distinct():
        if user.is_superuser or user.roles.exclude(code='inspection_engineer').exists():
            continue
        if not user.password or user.password.startswith('!'):
            continue
        user.password = make_password(None)
        user.must_change_password = False
        user.save(update_fields=['password', 'must_change_password'])


class Migration(migrations.Migration):
    dependencies = [('accounts', '0033_backfill_fe_invite_codes')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
