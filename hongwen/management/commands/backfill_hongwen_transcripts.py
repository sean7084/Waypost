"""Backfill server-side ASR transcripts for stored voice uploads that lack one.

Voice notes uploaded before the server persisted transcripts (or where the
client transcript was empty) have UploadFile.transcription == ''. History in
both the mini program and the staff console falls back to that column, so this
one-off pass transcribes them with the configured ASR provider.
"""
from django.core.management.base import BaseCommand

from hongwen.models import UploadFile
from hongwen.services.llm.model_selector import select_backup_asr_ref, select_primary_asr_ref
from hongwen.services.llm.provider_router import transcribe_audio_with_fallback
from hongwen.services.utils.file_store import materialize_upload_to_tempfile


class Command(BaseCommand):
    help = 'Transcribe stored audio uploads whose transcription is empty.'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=0, help='Only process the first N uploads (0 = all).')

    def handle(self, *args, **options):
        queryset = UploadFile.objects.filter(file_type='audio', transcription='').order_by('created_at')
        limit = int(options.get('limit') or 0)
        if limit > 0:
            queryset = queryset[:limit]
        filled = skipped = 0
        for upload in queryset:
            try:
                path = materialize_upload_to_tempfile(upload)
                result = transcribe_audio_with_fallback(
                    primary_model=select_primary_asr_ref().qualified_name,
                    fallback_model=select_backup_asr_ref().qualified_name,
                    file_path=path,
                    language='zh',
                )
                text = str((result or {}).get('text') or '').strip()
            except Exception as exc:
                self.stderr.write(f'skip {upload.file_id}: {exc}')
                skipped += 1
                continue
            if not text:
                skipped += 1
                continue
            UploadFile.objects.filter(pk=upload.pk, transcription='').update(transcription=text)
            filled += 1
        self.stdout.write(self.style.SUCCESS(f'Backfilled {filled} transcript(s), skipped {skipped}.'))
