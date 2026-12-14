"""Fold hongwen.Customer into companies.Company.

A Hongwen customer is an ordinary client carrying the ``hongwen-customer`` tag, so the
parallel entity goes away. The field and column names stay ``customer`` / ``customer_id``
throughout, because the knowledge-base vector search and the triage engine filter on
``d.customer_id`` in raw SQL.

Ordering is deliberate:

1. add ``customer_company`` alongside the existing FK, so nothing is lost mid-flight;
2. map each Customer onto a client (exact name, then code, then alias, then create) and
   tag it, copying the reference across;
3. drop the old ``customer`` FK;
4. rename ``customer_company`` -> ``customer``, restoring the ``customer_id`` column name;
5. delete the now-unused Customer model.

``NULL`` keeps meaning "global / shared across customers" at every step.
"""
import re

from django.db import migrations, models

TAG = 'hongwen-customer'

# Customer names that match neither a client name nor a client code. Production had
# 'Hengji Info' while the client is 上海珩际信息科技有限公司 / code HENGJI, so a
# name-or-code lookup alone would have created a duplicate 珩际 client.
ALIASES = {
    'hengji info': 'HENGJI',
    'hengji': 'HENGJI',
    '珩际': 'HENGJI',
}

GLOBAL_HELP = 'NULL means global/shared across customers.'

# model name -> (related_name, help_text or None) — must match hongwen/models.py.
TARGETS = {
    'HongwenProfile': ('hongwen_users', None),
    'KBDocument': ('hongwen_documents', GLOBAL_HELP),
    'TriagePlaybook': ('hongwen_playbooks', GLOBAL_HELP),
}


def _code_from_name(name):
    return re.sub(r'[^A-Z0-9]', '', name.upper())[:20] or 'CUSTOMER'


def _resolve(apps, cust):
    """The client for a Customer row: by name, by code, by alias, else create."""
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
    for model_name in TARGETS:
        Model = apps.get_model('hongwen', model_name)
        for row in Model.objects.exclude(customer__isnull=True).iterator():
            row.customer_company_id = mapping.get(row.customer_id)
            row.save(update_fields=['customer_company_id'])


def backwards(apps, schema_editor):
    """Recreate Customer rows from the tagged clients and point references back."""
    Company = apps.get_model('companies', 'Company')
    Customer = apps.get_model('hongwen', 'Customer')
    for company in Company.objects.all():
        if TAG not in (company.tags or []):
            continue
        cust, _ = Customer.objects.get_or_create(
            name=company.name, defaults={'notes': company.description or ''})
        for model_name in TARGETS:
            Model = apps.get_model('hongwen', model_name)
            Model.objects.filter(customer_company_id=company.pk).update(customer_id=cust.pk)


def _operations():
    ops = []
    for model_name, (related, help_text) in TARGETS.items():
        ops.append(migrations.AddField(
            model_name=model_name,
            name='customer_company',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=models.SET_NULL,
                related_name=related, to='companies.company',
                verbose_name='Customer',
                **({'help_text': help_text} if help_text else {})),
        ))
    ops.append(migrations.RunPython(forwards, backwards))
    for model_name in TARGETS:
        ops.append(migrations.RemoveField(model_name=model_name, name='customer'))
        ops.append(migrations.RenameField(model_name=model_name,
                                         old_name='customer_company', new_name='customer'))
    ops.append(migrations.DeleteModel(name='Customer'))
    return ops


class Migration(migrations.Migration):

    dependencies = [
        ('hongwen', '0002_pgvector'),
        ('companies', '0019_company_tags'),
    ]

    operations = _operations()
