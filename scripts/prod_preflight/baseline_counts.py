"""READ-ONLY pre/post deploy baseline for v0.7.0. Run in the live container before tagging,
then again after the deploy, and diff the two outputs.

healthz 200 says the app serves; it says nothing about whether data survived. Rows expected
to change across v0.7.0 are annotated with the reason; everything else must be identical,
and a decrease anywhere other than the retired role link is an incident.

Models are resolved through the app registry rather than imported, because the SAME script
must run on the pre-deploy container (v0.6.1 code, where inspections/0009's tables do not
exist yet and a plain import would die) and on the post-deploy one. A missing model or a
missing table is reported, never treated as zero - an empty count and an absent table are
different facts, and conflating them is how a bad restore looks clean.
"""
from django.apps import apps
from django.db import connection

from accounts.models import AdminRole
from django.contrib.auth import get_user_model

User = get_user_model()


def count(label, field=None, **filter_kwargs):
    """`label` is 'app.Model'. Returns a string, so 'absent' cannot be mistaken for 0."""
    try:
        model = apps.get_model(label)
    except LookupError:
        return 'n/a (not in this release)'
    try:
        qs = model.objects.all() if field is None else model.objects.filter(**{field: True})
        return str(qs.filter(**filter_kwargs).count())
    except Exception as exc:  # missing table on a pre-deploy container
        return f'n/a ({type(exc).__name__})'


def superadmin_holders():
    role = AdminRole.objects.filter(code='superadmin').first()
    return 'n/a (role row absent)' if role is None else str(role.users.count())


SNAPSHOT = [
    ('companies.Company', lambda: count('companies.Company'), 'stable'),
    ('companies.Location', lambda: count('companies.Location'), 'stable'),
    ('assets.Asset', lambda: count('assets.Asset'), 'stable'),
    ('inspections.StoreInspection', lambda: count('inspections.StoreInspection'), 'stable'),
    ('inspections.InspectionDevice', lambda: count('inspections.InspectionDevice'), 'stable'),
    ('inspections.InspectionPhoto', lambda: count('inspections.InspectionPhoto'), 'stable'),
    ('inspections.InspectionBatch', lambda: count('inspections.InspectionBatch'), 'stable'),
    # Created by inspections/0009: absent pre-deploy, then grows as users comment.
    ('inspections.InspectionComment', lambda: count('inspections.InspectionComment'), 'new table (0009)'),
    ('inspections.InspectionListPreference', lambda: count('inspections.InspectionListPreference'), 'new table (0009)'),
    ('accounts.User (total)', lambda: str(User.objects.count()), 'stable'),
    ('accounts.User (active)', lambda: str(User.objects.filter(is_active=True).count()), 'stable'),
    # 0030 raises this by exactly the census "will be promoted" count.
    ('accounts.User (is_superuser)', lambda: str(User.objects.filter(is_superuser=True).count()), '0030 raises'),
    ('accounts.User (staff)', lambda: str(User.objects.filter(is_staff=True).count()), 'must not change'),
    ('accounts.AdminRole (total rows)', lambda: str(AdminRole.objects.count()), '0031 -1'),
    ('accounts.AdminRole (superadmin holders)', superadmin_holders, '0030 clears -> 0'),
    ('hongwen.HongwenProfile', lambda: count('hongwen.HongwenProfile'), 'stable'),
    ('hongwen.ChatSession', lambda: count('hongwen.ChatSession'), 'stable'),
    ('hongwen.Message (assistant)',
     lambda: count('hongwen.Message', role='assistant'), 'stable'),
    ('hongwen.Message (user)', lambda: count('hongwen.Message', role='user'), 'stable'),
]

print(f'{"metric":46s} {"count":>22s}  expectation')
for name, fn, expectation in SNAPSHOT:
    print(f'{name:46s} {fn():>22s}  {expectation}')

with connection.cursor() as cursor:
    table = connection.ops.quote_name('accounts_user')
    cursor.execute(f'SELECT COUNT(*) FROM {table}')
    print(f'{"[cross-check] raw SQL user rows":46s} {cursor.fetchone()[0]:>22d}  must match User (total)')
