"""Normalize InspectionDevice.usage values to the canonical usage vocabulary.

Existing rows may hold legacy usage strings (e.g. ``public``, ``Black/White``,
``S2S``, ``TAX``, ``SK/AD/KPI``). ``import_kering_master`` normalizes new rows;
this command cleans rows that were imported before normalization existed.
Aliases (including the Chinese labels) live in
``inspections.services.model_aliases.USAGE_ALIASES``; values that match no alias
are left untouched and reported as unmapped so they can be reviewed manually.

Usage:
  python manage.py normalize_device_usage --dry-run
  python manage.py normalize_device_usage --apply
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from inspections.models import InspectionDevice
from inspections.services.model_aliases import USAGE_ALIASES, canonical_usage


class Command(BaseCommand):
    help = 'Rewrite legacy InspectionDevice.usage values to the canonical usage vocabulary.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the normalized values (default is a dry run)')
        parser.add_argument('--dry-run', action='store_true', dest='dry_run',
                            help='Report changes without writing (the default)')

    def handle(self, *args, **options):
        if options['apply'] and options['dry_run']:
            raise CommandError('--apply and --dry-run are mutually exclusive.')
        apply = options['apply']
        canonical = set(USAGE_ALIASES.values())
        changes = Counter()
        unmapped = Counter()
        total = 0
        to_update = []

        for device in InspectionDevice.objects.exclude(usage='').only('id', 'usage').iterator():
            total += 1
            old = device.usage
            new = canonical_usage(old)[:50]
            if new == old:
                if new not in canonical:
                    unmapped[old] += 1
                continue
            changes[(old, new)] += 1
            if apply:
                device.usage = new
                to_update.append(device)

        if apply and to_update:
            with transaction.atomic():
                InspectionDevice.objects.bulk_update(to_update, ['usage'])

        mode = 'APPLIED' if apply else 'DRY-RUN'
        self.stdout.write(f'[{mode}] scanned={total} rows, changed={sum(changes.values())}')
        if changes:
            self.stdout.write('Changes (old -> new):')
            for (old, new), count in sorted(changes.items(), key=lambda kv: (-kv[1], kv[0])):
                self.stdout.write(f'  {old!r} -> {new!r}  x{count}')
        else:
            self.stdout.write('Changes: none')
        if unmapped:
            self.stdout.write('Unmapped values (left untouched, review manually):')
            for value, count in sorted(unmapped.items(), key=lambda kv: (-kv[1], kv[0])):
                self.stdout.write(f'  {value!r}  x{count}')
        else:
            self.stdout.write('Unmapped values: none')
