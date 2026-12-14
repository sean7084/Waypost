"""Stage 3 of the Customer merge: drop the legacy FK and rename the new one into its place.

DDL only, in its own transaction, so the ALTERs no longer race the mapping writes from
0004 (that combination failed on PostgreSQL with "pending trigger events").

Renaming ``customer_company`` back to ``customer`` restores the column name
``customer_id``, which the KB vector search and triage engine rely on in raw SQL.
NULL still means "global / shared across customers".
"""
from django.db import migrations, models

# model -> related_name carried over from 0003 (must match hongwen/models.py).
TARGETS = {
    'HongwenProfile': 'hongwen_users',
    'KBDocument': 'hongwen_documents',
    'TriagePlaybook': 'hongwen_playbooks',
}

GLOBAL_HELP = 'NULL means global/shared across customers.'
HELP = {'KBDocument': GLOBAL_HELP, 'TriagePlaybook': GLOBAL_HELP}


def _operations():
    ops = []
    for model_name in TARGETS:
        ops.append(migrations.RemoveField(model_name=model_name, name='customer'))
    for model_name, related in TARGETS.items():
        ops.append(migrations.RenameField(model_name=model_name,
                                         old_name='customer_company', new_name='customer'))
        ops.append(migrations.AlterField(
            model_name=model_name,
            name='customer',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=models.SET_NULL,
                related_name=related, to='companies.company',
                verbose_name='Customer',
                **({'help_text': HELP[model_name]} if model_name in HELP else {})),
        ))
    ops.append(migrations.DeleteModel(name='Customer'))
    return ops


class Migration(migrations.Migration):

    dependencies = [
        ('hongwen', '0004_remap_customers_to_clients'),
        ('companies', '0019_company_tags'),
    ]

    operations = _operations()
