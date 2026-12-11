"""Emit the Kering model catalog for human review (decision: curated + review).

After ``import_kering_master`` populates ``AssetBrand``/``AssetModel`` from the
canonicalized ``Brand-Model`` column, this lists every model with its asset count so a
reviewer can confirm the merges were right and re-brand the ``Unknown-*`` rows (many
Kering cells omit the manufacturer, e.g. ``RFID 8500`` -> ``Unknown-RFID 8500``).

Usage:
  python manage.py report_kering_models --out tmp/kering_models.csv
"""
import csv
import os

from django.core.management.base import BaseCommand
from django.db.models import Count

from assets.models import Asset, AssetModel


class Command(BaseCommand):
    help = 'List the canonical Kering AssetModel catalog with counts for review.'

    def add_arguments(self, parser):
        parser.add_argument('--company-name', default='Kering')
        parser.add_argument('--out', default='tmp/kering_models.csv')

    def handle(self, *args, **opts):
        models = (
            AssetModel.objects
            .filter(assets__company__name=opts['company_name'])
            .select_related('brand')
            .annotate(asset_count=Count('assets', distinct=True))
            .order_by('-asset_count', 'brand__name', 'model_number')
        )
        rows = [
            {
                'brand': m.brand.name if m.brand else '',
                'model_number': m.model_number or '',
                'asset_count': m.asset_count,
                'review': 'unknown-brand' if (m.brand and m.brand.name == 'Unknown') else '',
            }
            for m in models
        ]
        os.makedirs(os.path.dirname(opts['out']) or '.', exist_ok=True)
        with open(opts['out'], 'w', newline='', encoding='utf-8-sig') as fh:
            writer = csv.DictWriter(fh, fieldnames=['brand', 'model_number', 'asset_count', 'review'])
            writer.writeheader()
            writer.writerows(rows)
        unknown = sum(1 for r in rows if r['review'] == 'unknown-brand')
        self.stdout.write(self.style.SUCCESS(
            f'Wrote {len(rows)} models to {opts["out"]}; {unknown} under Unknown brand to re-brand. '
            f'Total Kering assets: {Asset.objects.filter(company__name=opts["company_name"]).count()}'))
