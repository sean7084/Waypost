"""Leg C: import the staged, compressed photos into ``InspectionPhoto`` rows.

Runs after ``import_kering_healthcheck`` (Leg B) so the devices exist to link. Reads
the staging tree's ``photos/<jda>/map.json`` and reuses the proven photo-create
pattern (``FieldFile.save`` + ``ensure_thumbnail`` + ``assign_photo_display_names``).
Idempotent via the slot-keyed ``client_photo_uid``; ``--replace`` re-writes.
"""
import json
import os

from django.core.management.base import BaseCommand, CommandError

from companies.models import Company
from inspections.services.healthcheck_photos import import_store_photos_for_jda


class Command(BaseCommand):
    help = 'Import staged Kering health-check photos into store inspections.'

    def add_arguments(self, parser):
        parser.add_argument('--stage-dir', required=True)
        parser.add_argument('--company-name', default='Kering')
        parser.add_argument('--company-code', default='KER')
        parser.add_argument('--brand', action='append', default=None)
        parser.add_argument('--jda')
        parser.add_argument('--limit', type=int)
        parser.add_argument('--replace', action='store_true')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        stage = opts['stage_dir']
        manifest_path = os.path.join(stage, 'manifest.json')
        if not os.path.isfile(manifest_path):
            raise CommandError(f'No manifest at {manifest_path}.')
        with open(manifest_path, encoding='utf-8') as fh:
            stores = json.load(fh)['stores']
        if opts['brand']:
            wanted = {b.upper() for b in opts['brand']}
            stores = {k: v for k, v in stores.items() if (v.get('brand') or '').upper() in wanted}
        if opts['jda']:
            stores = {k: v for k, v in stores.items() if k == opts['jda']}
        if opts['limit']:
            stores = dict(list(stores.items())[:opts['limit']])

        company = Company.objects.filter(name=opts['company_name']).first()
        if company is None:
            raise CommandError(f'Company not found: {opts["company_name"]}. Run Leg B first.')

        totals = {'created': 0, 'skipped_existing': 0, 'devices_missing': 0,
                  'thumb_failed': 0, 'unreadable': 0, 'errors': 0, 'stores': 0}
        for jda in sorted(stores):
            if stores[jda].get('skipped'):
                continue
            res = import_store_photos_for_jda(jda, stage, company,
                                              dry_run=opts['dry_run'], replace=opts['replace'])
            if 'error' in res:
                totals['errors'] += 1
                self.stdout.write(self.style.WARNING(f'  {jda}: {res["error"]}'))
                continue
            totals['stores'] += 1
            for key in ('created', 'skipped_existing', 'devices_missing', 'thumb_failed', 'unreadable'):
                totals[key] += res.get(key, 0)
        prefix = '[DRY RUN] ' if opts['dry_run'] else ''
        self.stdout.write(f'{prefix}Leg C done: {totals}')
