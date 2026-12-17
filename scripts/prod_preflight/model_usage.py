"""Read-only post-deploy evidence collector for the release plan's §7 checks.

Answers, from the live database, the three questions the plan currently asks an operator to
poke at by hand after a deploy or a model change:

  * which model actually answered recent replies  (meta.model_used)
  * did retrieval really return passages          (meta.used_knowledge_base)
  * did any reply report the knowledge base as down (meta.kb_unavailable)

Reply meta lives INSIDE Message.content as a JSON string, not in a column, so this cannot be a
SQL aggregate - it parses the newest rows in Python.

Absent data is reported as NO_DATA, never as a zero. A count of 0 and "there was nothing to
count" are different facts, and conflating them is how a bad restore or an empty tenant looks
like a healthy deploy.
"""
import json
from collections import Counter

from django.conf import settings
from django.contrib.auth import get_user_model

from hongwen.models import Message

LIMIT = 200

rows = list(
    Message.objects.filter(role='assistant').order_by('-created_at').values_list('content', flat=True)[:LIMIT]
)
print(f'assistant messages inspected: {len(rows)} (newest {LIMIT})')
if not rows:
    print('NO_DATA - this database has no assistant replies yet; the checks below are NOT pass/fail')
    raise SystemExit(0)

model_used = Counter()
kb_used = 0
kb_unavailable = 0
partial = 0
unparsed = 0
no_meta = 0
triage = 0

for raw in rows:
    try:
        payload = json.loads(raw)
    except (ValueError, TypeError):
        unparsed += 1
        continue
    if not isinstance(payload, dict):
        unparsed += 1
        continue
    meta = payload.get('meta')
    if not isinstance(meta, dict):
        no_meta += 1
        continue
    name = meta.get('model_used')
    if name:
        model_used[str(name)] += 1
    if meta.get('used_knowledge_base'):
        kb_used += 1
    if meta.get('kb_unavailable'):
        kb_unavailable += 1
    if meta.get('partial'):
        partial += 1
    if meta.get('triage'):
        triage += 1

print()
print('model_used distribution:')
if model_used:
    for name, count in model_used.most_common():
        print(f'  {name:46s} {count:>5d}')
    expected = str(getattr(settings, 'PRIMARY_OMNI_MODEL', '') or '').strip()
    if expected:
        resolved = None
        try:
            from hongwen.services.llm.model_selector import parse_model_ref
            resolved = parse_model_ref(expected).qualified_name
        except Exception:
            pass
        top = model_used.most_common(1)[0][0]
        note = 'matches PRIMARY_OMNI_MODEL' if resolved and top == resolved else f'NOT the configured primary ({resolved})'
        print(f'  most-used model {top} -> {note}')
else:
    print('  NONE of the inspected replies carries model_used - meta was written by an older release?')

print()
print(f'replies backed by knowledge-base passages : {kb_used}')
print(f'replies flagged kb_unavailable            : {kb_unavailable}')
print(f'partial (stream interrupted) replies       : {partial}')
print(f'triage-guided replies                      : {triage}')
print(f'rows without a meta object                 : {no_meta}')
print(f'rows whose content is not JSON             : {unparsed}')
