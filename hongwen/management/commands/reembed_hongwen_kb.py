"""Force re-embedding of every KB document (e.g. after changing the embedding model).

Re-queues each document in place (customer scope preserved); kb_worker re-parses
and rewrites its chunks with the CURRENT primary embedding model.
"""
from django.core.management.base import BaseCommand

from hongwen.models import KBDocument
from hongwen.services.kb import ingest


class Command(BaseCommand):
    help = 'Re-queue every KB document for a full re-index (re-embeds chunks with the current model).'

    def handle(self, *args, **options):
        documents = list(KBDocument.objects.order_by('id'))
        for document in documents:
            ingest.retry_document(document=document)
        self.stdout.write(self.style.SUCCESS(f'Re-queued {len(documents)} KB document(s) for re-embedding.'))
