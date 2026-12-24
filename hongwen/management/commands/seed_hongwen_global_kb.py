"""Ingest the repo-bundled generic KB documents at GLOBAL scope (customer NULL)."""
import os
import shutil

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from hongwen.services.kb import ingest
from hongwen.services.kb.paths import ensure_sources_root

BUNDLED_SUBDIR = os.path.join('template_files', 'hongwen', 'kb_sources')


class Command(BaseCommand):
    help = 'Copy bundled generic KB documents into kb_sources and ingest them as global documents.'

    def handle(self, *args, **options):
        bundled_dir = os.path.join(str(settings.BASE_DIR), BUNDLED_SUBDIR)
        if not os.path.isdir(bundled_dir):
            raise CommandError(f'Bundled KB directory not found: {bundled_dir}')
        names = sorted(n for n in os.listdir(bundled_dir) if n.lower().endswith('.txt'))
        if not names:
            raise CommandError(f'No bundled .txt documents in {bundled_dir}')
        root = ensure_sources_root()
        for name in names:
            shutil.copyfile(os.path.join(bundled_dir, name), os.path.join(root, name))
            # Ingest only the copied files: ingest_directory(root) would also
            # re-scope the operator's own files under kb_sources to global.
            ingest.ingest_one(os.path.join(root, name), customer_id=None)
            self.stdout.write(self.style.SUCCESS(f'Global KB document ingested: {name}'))
