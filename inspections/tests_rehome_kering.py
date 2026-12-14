"""Tests for the rehome_kering_to_subbrands command.

Fixtures are built through the *real* Program-A importer so the umbrella company,
per-brand Division, Location, StoreInspection and Asset all carry the same shape
production has -- no hand-guessed required fields for the moved rows.
"""
import datetime
from io import StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from assets.models import Asset
from companies.models import Company, Division, Location
from inspections.models import StoreInspection
from inspections.services import healthcheck_source as src
from inspections.services.kering_import import import_kering_master
from inspections.tests_healthcheck_import import _make_asset_rows


def _import_umbrella():
    sched = {'JDA': '90001', 'Brand': 'Gucci', 'Store Name': 'Test Gucci',
             'inspection_date': '2026-09-01', 'AM/PM': 'AM'}
    sched_file = SimpleUploadedFile(
        's.xlsx', src._one_sheet_bytes([sched], src.SCHEDULE_HEADERS))
    asset_file = SimpleUploadedFile(
        'a.xlsx', src._one_sheet_bytes(_make_asset_rows(), src.ASSET_HEADERS))
    import_kering_master(
        sched_file, asset_file,
        company_name='Kering', company_code='KER',
        collected_at=timezone.make_aware(datetime.datetime(2026, 9, 1, 12, 0)),
        inspection_status=StoreInspection.Status.COMPLETED,
        dry_run=False,
    )


class RehomeKeringTests(TestCase):
    def setUp(self):
        _import_umbrella()
        self.ker = Company.objects.get(code='KER')
        self.gucci = Company.objects.create(name='Gucci', code='Gucci')
        self.div = Division.objects.get(company=self.ker, name='Gucci')

    def _under_ker(self):
        return (
            Location.objects.filter(company=self.ker).count(),
            Asset.objects.filter(company=self.ker).count(),
            StoreInspection.objects.filter(company=self.ker).count(),
        )

    def test_dry_run_changes_nothing(self):
        before = self._under_ker()
        self.assertGreater(sum(before), 0, "fixture should have umbrella rows")
        call_command('rehome_kering_to_subbrands', stdout=StringIO())
        self.assertEqual(self._under_ker(), before)
        self.assertEqual(Location.objects.filter(company=self.gucci).count(), 0)

    def test_apply_repoints_and_clears_division(self):
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        self.assertEqual(self._under_ker(), (0, 0, 0))
        moved_locs = Location.objects.filter(company=self.gucci)
        self.assertTrue(moved_locs.exists())
        self.assertTrue(all(loc.division_id is None for loc in moved_locs))
        self.assertTrue(Asset.objects.filter(company=self.gucci, division__isnull=True).exists())
        self.assertTrue(StoreInspection.objects.filter(company=self.gucci).exists())

    def test_apply_is_idempotent(self):
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        after_first = self._under_ker()
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        self.assertEqual(self._under_ker(), after_first)

    def test_unmatched_division_is_left_in_place(self):
        bad = Division.objects.create(company=self.ker, name='Nope Brand', code='Nope')
        Location.objects.create(name='Orphan Store', name_en='Orphan',
                                company=self.ker, division=bad)
        out = StringIO()
        call_command('rehome_kering_to_subbrands', stdout=out)
        self.assertIn('UNMATCHED', out.getvalue())

        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        # the unmatched store stays under the umbrella; the Gucci store moved away
        self.assertTrue(Location.objects.filter(
            company=self.ker, name='Orphan Store', division=bad).exists())
        self.assertEqual(Location.objects.filter(company=self.gucci).count(), 1)

    def test_set_group_skips_without_field(self):
        # On main Company has no parent_company yet -> --set-group must warn, not crash.
        out = StringIO()
        call_command('rehome_kering_to_subbrands', '--apply', '--set-group', 'KER',
                     stdout=out)
        if not any(f.name == 'parent_company' for f in Company._meta.get_fields()):
            self.assertIn('parent_company', out.getvalue())
