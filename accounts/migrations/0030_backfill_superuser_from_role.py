from django.db import migrations


def forwards(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    AdminRole = apps.get_model('accounts', 'AdminRole')
    role = AdminRole.objects.filter(code='superadmin').first()
    if role is None:
        return
    User.objects.filter(roles=role).update(is_superuser=True)
    role.users.clear()


def backwards(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    AdminRole = apps.get_model('accounts', 'AdminRole')
    role = AdminRole.objects.filter(code='superadmin').first()
    if role is None:
        return
    role.users.set(User.objects.filter(is_superuser=True))


class Migration(migrations.Migration):
    dependencies = [('accounts', '0029_alter_user_managed_company')]
    operations = [migrations.RunPython(forwards, backwards)]
