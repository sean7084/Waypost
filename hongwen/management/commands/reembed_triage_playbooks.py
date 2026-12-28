"""Re-embed triage playbook embeddings with the currently configured embed model.

Playbook vectors are written at seed time; swapping PRIMARY_EMBED_MODEL leaves
old vectors in an incompatible space so the cosine pre-filter never matches.
Run this after any embedding-model change (idempotent).
"""
from django.core.management.base import BaseCommand

from hongwen.models import TriagePlaybook
from hongwen.services.kb.vector_store import embed_texts
from hongwen.services.llm.model_selector import select_primary_embed_ref


class Command(BaseCommand):
    help = 'Recompute TriagePlaybook.embedding with the current primary embed model.'

    def handle(self, *args, **options):
        model = select_primary_embed_ref().qualified_name
        playbooks = list(TriagePlaybook.objects.all())
        if not playbooks:
            self.stdout.write('No playbooks to re-embed.')
            return
        vectors = embed_texts([p.symptom_summary_zh for p in playbooks])
        for playbook, vector in zip(playbooks, vectors):
            playbook.embedding = vector
            playbook.save(update_fields=['embedding'])
        self.stdout.write(self.style.SUCCESS(
            f'Re-embedded {len(playbooks)} playbook(s) with {model}.'))
