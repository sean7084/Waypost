from django.db import migrations

SEED = {
    'name': 'Superadmin',
    'description': 'Full system access across all modules and companies.',
    'is_active': True,
}


def forwards(apps, schema_editor):
    apps.get_model('accounts', 'AdminRole').objects.filter(code='superadmin').delete()


def backwards(apps, schema_editor):
    apps.get_model('accounts', 'AdminRole').objects.update_or_create(code='superadmin', defaults=SEED)


class Migration(migrations.Migration):
    dependencies = [('accounts', '0030_backfill_superuser_from_role')]
    operations = [migrations.RunPython(forwards, backwards)]
