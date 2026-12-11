"""Import the Kering 2026 health-check "Done" folders into Waypost.

Two legs in one command:

* Leg A (``--source-root`` -> ``--stage-dir``): walk the four Done folders on the
  Windows box that can see the office SMB share, normalize, dedup by JDA, synthesize
  Asset IDs, and compress photos into a staging tree. No database writes.
* Leg B (``--from-stage``): read the staging tree and drive the existing
  ``import_kering_master`` per store, grouped into four brand-level batches and one
  ``ImportRun`` per brand (a single rollback handle each). Stamps ``collected_at`` and
  marks inspections COMPLETED so ``effective_status`` reports the devices as In Store.

Prod cannot reach the SMB share, so on the ECS run only ``--from-stage`` after the
staging tree has been transferred; run Leg A here (or against dev) to build it.
"""
import json
import os
from datetime import date, datetime, time

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from companies.models import Company, Division
from inspections.models import InspectionBatch, StoreInspection
from inspections.services.healthcheck_source import run_staging
from inspections.services.kering_import import import_kering_master
from utils.import_rollback import finalize_import_run, start_import_run


class Command(BaseCommand):
    help = 'Leg A (stage) and Leg B (load) of the Kering 2026 health-check import.'

    def add_arguments(self, parser):
        parser.add_argument('--source-root', help='UNC/X: path to the Kering 2026 root (Leg A).')
        parser.add_argument('--stage-dir', help='Output (Leg A) or input (Leg B) staging directory.')
        parser.add_argument('--from-stage', action='store_true', help='Run Leg B from --stage-dir.')
        parser.add_argument('--brand', action='append', default=None, help='Filter brand (repeatable).')
        parser.add_argument('--jda', help='Single store smoke test.')
        parser.add_argument('--company-name', default='Kering')
        parser.add_argument('--company-code', default='KER')
        parser.add_argument('--engineer', default=None, help='Username to stamp as engineer/collector.')
        parser.add_argument('--limit', type=int)
        parser.add_argument('--no-photos', action='store_true', help='Skip Leg A photo compression.')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        if opts['from_stage']:
            self._leg_b(opts)
        elif opts['source_root']:
            self._leg_a(opts)
        else:
            raise CommandError('Pass --source-root (Leg A) or --from-stage (Leg B).')

    # -- Leg A ---------------------------------------------------------------
    def _leg_a(self, opts):
        if not opts['stage_dir']:
            raise CommandError('Leg A needs --stage-dir.')
        if not os.path.isdir(opts['source_root']):
            raise CommandError(f'Source root not found: {opts["source_root"]}')
        result = run_staging(
            opts['source_root'], opts['stage_dir'],
            brands=opts['brand'], jda=opts['jda'], limit=opts['limit'],
            dry_run=opts['dry_run'],
        )
        t = result['totals']
        prefix = '[DRY RUN] ' if opts['dry_run'] else ''
        self.stdout.write(f'{prefix}Staged: stores={t["stores"]} devices={t["devices"]} '
                          f'photo_candidates={t["photo_candidates"]} photo_winners={t["photo_winners"]}')
        self.stdout.write(f'  skipped={len(result["reports"]["skipped"])} '
                          f'dedup={len(result["reports"]["dedup"])} '
                          f'synthesized_ids={len(result["reports"]["synthesized"])}')
        self.stdout.write(f'  distinct_models={t.get("distinct_models", "n/a")} '
                          f'unknown_brand_models={t.get("unknown_brand_models", "n/a")} '
                          f'(reports -> {os.path.join(opts["stage_dir"], "reports")})')

    # -- Leg B ---------------------------------------------------------------
    def _leg_b(self, opts):
        stage = opts['stage_dir']
        manifest_path = os.path.join(stage, 'manifest.json')
        if not os.path.isfile(manifest_path):
            raise CommandError(f'No manifest at {manifest_path}. Run Leg A first.')
        with open(manifest_path, encoding='utf-8') as fh:
            manifest = json.load(fh)
        stores = manifest['stores']
        if opts['brand']:
            wanted = {b.upper() for b in opts['brand']}
            stores = {k: v for k, v in stores.items() if (v.get('brand') or '').upper() in wanted}
        if opts['jda']:
            stores = {k: v for k, v in stores.items() if k == opts['jda']}
        if opts['limit']:
            stores = dict(list(stores.items())[:opts['limit']])

        engineer = self._resolve_engineer(opts['engineer'])

        by_brand = {}
        for jda, entry in stores.items():
            by_brand.setdefault(entry.get('brand') or 'Unknown', []).append((jda, entry))

        grand = {'locations': 0, 'inspections': 0, 'assets': 0, 'devices': 0, 'skipped': 0}
        for brand, rows in by_brand.items():
            per = self._import_brand(opts['company_name'], opts['company_code'],
                                     brand, rows, engineer, stage, opts)
            for key in grand:
                grand[key] += per.get(key, 0)
        prefix = '[DRY RUN] ' if opts['dry_run'] else ''
        self.stdout.write(f'{prefix}Leg B done (all brands): {grand}')

    def _import_brand(self, company_name, company_code, brand, rows, engineer, stage, opts):
        dry = opts['dry_run']
        division = None
        batch = None
        run = None
        if not dry:
            # Company is created here (not in _leg_b) so a --dry-run writes nothing at all.
            company, _ = Company.objects.get_or_create(
                name=company_name,
                defaults={'code': company_code, 'status': Company.CompanyStatus.ACTIVE})
            division, _ = Division.objects.get_or_create(
                company=company, name=brand, defaults={'code': brand[:20]})
            today = timezone.localdate()
            run = start_import_run(None, 'inspections', 'kering_healthcheck', total_rows=len(rows))
            batch, _ = InspectionBatch.objects.get_or_create(
                company=company, name=f'Kering 2026 Health Check — {brand}',
                defaults={'division': division, 'source': InspectionBatch.Source.UPLOAD,
                          'start_date': today, 'end_date': today, 'import_run': run})
        agg = {'locations': 0, 'inspections': 0, 'assets': 0, 'devices': 0, 'skipped': 0}
        for jda, entry in rows:
            if entry.get('skipped') or not entry.get('onsite_date'):
                agg['skipped'] += 1
                continue
            sched = self._upload(os.path.join(stage, 'schedule', f'{jda}.xlsx'))
            assets = self._upload(os.path.join(stage, 'assets', f'{jda}.xlsx'))
            if sched is None or assets is None:
                agg['skipped'] += 1
                self.stdout.write(self.style.WARNING(f'  {jda}: staging file missing, skipped'))
                continue
            collected_at = self._collected_at(entry['onsite_date'])
            result = import_kering_master(
                sched, assets,
                company_name=company_name, company_code=company_code,
                engineer=engineer, batch=batch,
                import_run=run, collected_at=collected_at, collected_by=engineer,
                inspection_status=StoreInspection.Status.COMPLETED,
                dry_run=dry,
            )
            s = result['stats']
            for key in agg:
                if key in s:
                    agg[key] += s[key]
        if not dry and run is not None:
            finalize_import_run(
                run, created=run.changes.count(), updated=0, skipped=agg['skipped'],
                notes=f'Kering 2026 health check import ({brand})')
            self._tighten_batch(batch)
        return agg

    @staticmethod
    def _upload(path):
        if not os.path.isfile(path):
            return None
        with open(path, 'rb') as fh:
            return SimpleUploadedFile(os.path.basename(path), fh.read())

    @staticmethod
    def _collected_at(onsite_date):
        d = onsite_date if isinstance(onsite_date, date) else date.fromisoformat(str(onsite_date)[:10])
        return timezone.make_aware(datetime.combine(d, time(12, 0)))

    def _resolve_engineer(self, username):
        if not username:
            return None
        from django.contrib.auth import get_user_model
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f'Engineer user not found: {username}')
        return user

    @staticmethod
    def _tighten_batch(batch):
        rows = StoreInspection.objects.filter(batch=batch)
        if not rows.exists():
            return
        batch.start_date = rows.order_by('inspection_date').first().inspection_date
        batch.end_date = rows.order_by('-inspection_date').first().inspection_date
        batch.save(update_fields=['start_date', 'end_date', 'updated_at'])
