"""Stage 2 of the Customer merge: map every Customer onto a client and copy the reference.

Data only — no DDL — so this transaction's writes to companies_company cannot leave
pending trigger events for stage 3's constraint changes.

Resolution order is name, then code, then a built-in alias, then create:
production had 'Hengji Info' while the client is 上海珩际信息科技有限公司 / code
HENGJI, so a name-or-code lookup alone would have created a duplicate 珩际 client.
Names longer than the client name limit abort rather than being silently truncated.
"""
import re

from django.db import migrations

TAG = 'hongwen-customer'

ALIASES = {
    'hengji info': 'HENGJI',
    'hengji': 'HENGJI',
    '珩际': 'HENGJI',
}

MODEL_NAMES = ('HongwenProfile', 'KBDocument', 'TriagePlaybook')


def _code_from_name(name):
    return re.sub(r'[^A-Z0-9]', '', name.upper())[:20] or 'CUSTOMER'


def _resolve(apps, cust):
    Company = apps.get_model('companies', 'Company')
    name = (cust.name or '').strip()
    if len(name) > 200:
        raise RuntimeError(
            "Customer name exceeds the client name limit; refusing to truncate: %r" % name)
    target = Company.objects.filter(name=name).first()
    if target is None:
        target = Company.objects.filter(code__iexact=name).first()
    if target is None and name.lower() in ALIASES:
        target = Company.objects.filter(code__iexact=ALIASES[name.lower()]).first()
    if target is None:
        target = Company.objects.create(name=name, code=_code_from_name(name))
    tags = list(target.tags or [])
    if TAG not in tags:
        tags.append(TAG)
        Company.objects.filter(pk=target.pk).update(tags=tags)
        target.tags = tags
    return target


def forwards(apps, schema_editor):
    Customer = apps.get_model('hongwen', 'Customer')
    mapping = {c.pk: _resolve(apps, c).pk for c in Customer.objects.all()}
    for model_name in MODEL_NAMES:
        Model = apps.get_model('hongwen', model_name)
        for row in Model.objects.exclude(customer__isnull=True).iterator():
            row.customer_company_id = mapping.get(row.customer_id)
            row.save(update_fields=['customer_company_id'])


def backwards(apps, schema_editor):
    """Rebuild Customer rows from tagged clients and re-point references."""
    Company = apps.get_model('companies', 'Company')
    Customer = apps.get_model('hongwen', 'Customer')
    for company in Company.objects.all():
        if TAG not in (company.tags or []):
            continue
        cust, _ = Customer.objects.get_or_create(
            name=company.name, defaults={'notes': company.description or ''})
        for model_name in MODEL_NAMES:
            Model = apps.get_model('hongwen', model_name)
            Model.objects.filter(customer_company_id=company.pk).update(customer_id=cust.pk)


class Migration(migrations.Migration):

    dependencies = [
        ('hongwen', '0003_customer_to_company'),
        ('companies', '0019_company_tags'),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
