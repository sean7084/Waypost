"""Stage 1 of the Customer merge: add a parallel client FK beside the legacy one.

Kept separate from the data remap (0004) and the teardown DDL (0005) deliberately. Doing
the mapping and the following ALTERs in one transaction makes PostgreSQL fail with
"cannot ALTER TABLE ... because it has pending trigger events": the mapping writes to
companies_company, and the constraint changes afterwards need that table quiet. Each
migration runs in its own transaction, so they no longer collide.

Nothing is dropped in this stage, so the sequence is safe to stop part-way through:
rows keep their legacy customer reference until stage 3 renames the new field into place.
The field and column names end up as ``customer`` / ``customer_id`` because the KB vector
search and the triage engine filter on ``d.customer_id`` in raw SQL.
"""
from django.db import migrations, models

# model name -> (related_name, help_text). Must match hongwen/models.py.
TARGETS = {
    'HongwenProfile': ('hongwen_users', None),
    'KBDocument': ('hongwen_documents', 'NULL means global/shared across customers.'),
    'TriagePlaybook': ('hongwen_playbooks', 'NULL means global/shared across customers.'),
}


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
    return ops


class Migration(migrations.Migration):

    dependencies = [
        ('hongwen', '0002_pgvector'),
        ('companies', '0019_company_tags'),
    ]

    operations = _operations()
