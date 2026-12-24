"""Seed/refresh the shipped global Hongwen triage playbooks."""
from django.core.management.base import BaseCommand

from hongwen.services.triage.seed import seed as seed_playbooks


class Command(BaseCommand):
    help = 'Seed (upsert) the shipped global triage playbooks and re-embed their symptom summaries.'

    def handle(self, *args, **options):
        seed_playbooks(customer_id=None)
        self.stdout.write(self.style.SUCCESS('Hongwen triage playbooks seeded (global scope).'))
