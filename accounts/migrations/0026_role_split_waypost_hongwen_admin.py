from django.db import migrations


def forward(apps, schema_editor):
    AdminRole = apps.get_model('accounts', 'AdminRole')
    User = apps.get_model('accounts', 'User')
    AdminRole.objects.filter(code='it_administrator').update(name='Waypost Administrator')
    hw, _ = AdminRole.objects.update_or_create(
        code='hongwen_administrator',
        defaults={
            'name': 'Hongwen Administrator',
            'description': 'Administer Hongwen helpdesk customers, knowledge base and playbooks.',
            'is_active': True,
        },
    )
    # Preserve current access: every existing Waypost admin also becomes a Hongwen admin.
    it = AdminRole.objects.filter(code='it_administrator').first()
    if it is not None:
        for u in User.objects.filter(roles=it).exclude(roles=hw):
            u.roles.add(hw)


def reverse(apps, schema_editor):
    AdminRole = apps.get_model('accounts', 'AdminRole')
    User = apps.get_model('accounts', 'User')
    it = AdminRole.objects.filter(code='it_administrator').first()
    hw = AdminRole.objects.filter(code='hongwen_administrator').first()
    if it is not None and hw is not None:
        # Only remove the hongwen role from users who also have it_administrator
        # (they are the ones the forward step added it to).
        for u in User.objects.filter(roles=hw, roles__in=[it]):
            u.roles.remove(hw)
    if hw is not None:
        hw.delete()
    AdminRole.objects.filter(code='it_administrator').update(name='IT Administrator')


class Migration(migrations.Migration):
    dependencies = [('accounts', '0025_alter_user_fe_notes_alter_user_language_preference_and_more')]
    operations = [migrations.RunPython(forward, reverse)]
