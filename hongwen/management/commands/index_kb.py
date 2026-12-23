"""Index queued KB documents as a dedicated process.

The upload request only writes a PENDING KBDocument row; parsing, tesseract OCR
and embedding happen here, in the `kb_worker` compose service
(`manage.py index_kb --loop --interval 5`). Keeping that work out of the request
is what stops an image-heavy manual from sitting past nginx's 300s timeout and
returning an HTML error page the frontend cannot parse.

Overlap is guarded twice: a cache lease refuses a second concurrent pass (the
same pattern as `sync_mailboxes`, chosen over advisory locks because SQLite on
Windows has none), and each document is claimed by a conditional UPDATE whose
rowcount is the mutex. A document whose worker died mid-run is reclaimed after
`--reclaim-after` seconds.
"""
import os
import time

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection

from hongwen.models import KBDocument
from hongwen.services.kb import ingest

INDEX_LOCK_KEY = 'waypost:kb-index:lock'
LOCK_LEASE_GRACE_SECONDS = 60


def _close_idle_connections():
    """Drop stale connections, but never one the caller holds inside a transaction."""
    if not connection.in_atomic_block:
        close_old_connections()


class Command(BaseCommand):
    help = 'Index queued KB documents (one pass by default; --loop for the worker container).'

    def add_arguments(self, parser):
        parser.add_argument('--once', action='store_true',
                            help='Run one pass and exit (the default)')
        parser.add_argument('--loop', action='store_true',
                            help='Keep sweeping every --interval seconds until interrupted')
        parser.add_argument('--interval', type=int, default=5,
                            help='Seconds between sweeps in --loop mode (default: %(default)s)')
        parser.add_argument('--max-runtime', type=int, default=0,
                            help='Stop claiming new documents after this many seconds (0 = unbounded)')
        parser.add_argument('--reclaim-after', type=int, default=3600,
                            help='Reset an INDEXING row to PENDING once its claim is older than this many seconds (default: %(default)s)')
        parser.add_argument('--document', type=int, default=None, metavar='PK',
                            help='Force re-index one document by primary key')
        parser.add_argument('--adopt-orphans', action='store_true',
                            help='Enqueue source files under the sources root that have no DB row')

    def _index_one_pk(self, pk):
        document = KBDocument.objects.filter(pk=pk).first()
        if not document:
            raise CommandError(f'No KB document with primary key {pk}.')
        ingest.retry_document(document=document)
        if not ingest.claim_document(document=document):
            return 0
        try:
            indexed = ingest.index_document(document)
        except Exception as exc:
            ingest.mark_document_failed(document=document, error=str(exc))
            raise
        return 1 if indexed else 0

    def _index_pending(self, options, token):
        deadline = time.monotonic() + options['max_runtime'] if options['max_runtime'] else None
        indexed = failed = 0
        while True:
            # Checked between documents, never mid-document: killing a half-done
            # OCR pass would throw away minutes of CPU for nothing.
            if deadline is not None and time.monotonic() >= deadline:
                break
            document = ingest.claim_next_document(reclaim_after_seconds=options['reclaim_after'])
            if document is None:
                break
            try:
                if ingest.index_document(document):
                    indexed += 1
                    self.stdout.write(f'indexed #{document.pk} {ingest._doc_path(document)}')
                else:
                    self.stdout.write(f'skipped #{document.pk}: superseded or deleted')
            except Exception as exc:
                failed += 1
                ingest.mark_document_failed(document=document, error=str(exc))
                self.stderr.write(f'failed #{document.pk}: {exc}')
            # A long OCR job outlives the lease; renew it between documents so a
            # second pass cannot start while this one is still working.
            if cache.get(INDEX_LOCK_KEY) == token:
                cache.set(INDEX_LOCK_KEY, token, timeout=options['interval'] + LOCK_LEASE_GRACE_SECONDS)
        return indexed, failed

    def _run_pass(self, options):
        token = f'{os.getpid()}:{time.monotonic()}'
        if not cache.add(INDEX_LOCK_KEY, token, timeout=options['interval'] + LOCK_LEASE_GRACE_SECONDS):
            self.stderr.write('Another KB indexer holds the lock; nothing done.')
            return
        try:
            _close_idle_connections()
            if options['adopt_orphans']:
                adopted = ingest.adopt_orphan_sources()
                if adopted:
                    self.stdout.write(f'adopted {adopted} orphan source file(s)')
            if options['document'] is not None:
                indexed = self._index_one_pk(options['document'])
                self.stdout.write(f'indexed {indexed} document(s), 0 failed')
                return
            indexed, failed = self._index_pending(options, token)
            self.stdout.write(f'indexed {indexed} document(s), {failed} failed')
        finally:
            _close_idle_connections()
            # Only release our own lease. A pass that outlived its timeout let a
            # second indexer take the lock, and an unguarded delete would then
            # release *theirs* and admit a third.
            if cache.get(INDEX_LOCK_KEY) == token:
                cache.delete(INDEX_LOCK_KEY)

    def handle(self, *args, **options):
        if options['once'] and options['loop']:
            raise CommandError('--once and --loop are mutually exclusive.')

        if not options['loop']:
            self._run_pass(options)
            return

        while True:
            self._run_pass(options)
            time.sleep(options['interval'])
