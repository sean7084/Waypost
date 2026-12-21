"""Backfill invite codes for field engineers created before auto-generation."""
import secrets

from django.db import migrations
from django.db.models import Q


def forwards(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    AdminRole = apps.get_model('accounts', 'AdminRole')
    fe_role = AdminRole.objects.filter(code='inspection_engineer').first()
    if fe_role is None:
        return
    used = set(
        User.objects.exclude(invite_code__isnull=True)
        .exclude(invite_code='')
        .values_list('invite_code', flat=True)
    )
    targets = (
        User.objects.filter(roles=fe_role)
        .filter(Q(invite_code__isnull=True) | Q(invite_code=''))
    )
    for user in targets:
        while True:
            code = secrets.token_urlsafe(8)
            if code not in used:
                break
        used.add(code)
        user.invite_code = code
        user.save(update_fields=['invite_code'])


class Migration(migrations.Migration):
    dependencies = [('accounts', '0032_accountmergelog')]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
