"""READ-ONLY prod census: exactly which accounts accounts/0030 will promote.

Run inside the app container. Writes nothing. The output is the list the user must
confirm before v0.7.0 deploys, because 0030's backwards does not revoke a grant.
"""
from django.contrib.auth import get_user_model

from accounts.models import AdminRole

User = get_user_model()

role = AdminRole.objects.filter(code='superadmin').first()
print('superadmin role present:', role is not None)
if role is None:
    print('Nothing to promote: the role row is already gone (0031 applied or never seeded).')
else:
    holders = list(role.users.select_related().order_by('username'))
    print('role holder count:', len(holders))
    will_promote = [u for u in holders if not u.is_superuser]
    already = [u for u in holders if u.is_superuser]
    print('--- WILL be promoted by 0030 (is_superuser is currently False) ---')
    for u in will_promote:
        other = sorted(r.code for r in u.roles.filter(is_active=True) if r.code != 'superadmin')
        print(f'  {u.username} id={u.id} staff={u.is_staff} active={u.is_active} '
              f'email={u.email or "-"} other_roles={other or "-"}')
    print('--- already superusers (no change) ---')
    for u in already:
        print(f'  {u.username} id={u.id}')
    if not will_promote:
        print('  (none: the backfill is a no-op on this database)')

print('--- existing is_superuser accounts (context) ---')
for u in User.objects.filter(is_superuser=True).order_by('username'):
    print(f'  {u.username} id={u.id} active={u.is_active}')

print('--- sanity: post-0030 active superuser count ---')
promoting_active = [u for u in (role.users.all() if role else []) if not u.is_superuser and u.is_active]
after = User.objects.filter(is_superuser=True, is_active=True).count() + len(promoting_active)
print('active superusers after 0030 (must be >= 1):', after)
