"""Tests for the brand-based rehome_kering_to_subbrands command.

Fixtures are built through the real importer so the umbrella client, its store locations,
inspections (carrying the free-text ``brand_name``) and assets have exactly the shape
production gets from a Kering import.
"""
import datetime
import os
import tempfile
from io import StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from assets.models import Asset
from companies.models import Company, Location
from inspections.models import InspectionBatch, StoreInspection
from inspections.services import healthcheck_source as src
from inspections.services.kering_import import import_kering_master
from inspections.tests_healthcheck_import import _make_asset_rows

STAGE_ROOT = tempfile.mkdtemp(prefix="rehome_stage_")


def _xlsx(rows, headers, name):
    path = os.path.join(STAGE_ROOT, name)
    with open(path, "wb") as fh:
        fh.write(src._one_sheet_bytes(rows, headers))
    return SimpleUploadedFile(name, open(path, "rb").read())


def _import_schedule(brand, jda='90001'):
    sched = {'JDA': jda, 'Brand': brand, 'Store Name': 'Test Store',
             'inspection_date': '2026-09-01', 'AM/PM': 'AM'}
    import_kering_master(
        _xlsx([sched], src.SCHEDULE_HEADERS, 'sched_%s.xlsx' % brand),
        _xlsx(_make_asset_rows(), src.ASSET_HEADERS, 'assets_%s.xlsx' % brand),
        company_name='Kering', company_code='KER',
        collected_at=timezone.make_aware(datetime.datetime(2026, 9, 1, 12, 0)),
        inspection_status=StoreInspection.Status.COMPLETED,
        dry_run=False,
    )


class RehomeByBrandTests(TestCase):
    def setUp(self):
        _import_schedule('Gucci')
        self.ker = Company.objects.get(code='KER')
        self.gucci = Company.objects.create(name='Gucci', code='Gucci')

    def _under_ker(self):
        return (StoreInspection.objects.filter(company=self.ker).count(),
                Location.objects.filter(company=self.ker).count(),
                Asset.objects.filter(company=self.ker).count())

    def test_importer_records_brand_and_no_division_model(self):
        insp = StoreInspection.objects.get(jda_code='90001')
        self.assertEqual(insp.brand_name, 'Gucci')
        self.assertFalse(hasattr(insp, 'division'))

    def test_dry_run_changes_nothing(self):
        before = self._under_ker()
        self.assertGreater(sum(before), 0, "fixture should have umbrella rows")
        out = StringIO()
        call_command('rehome_kering_to_subbrands', stdout=out)
        self.assertEqual(self._under_ker(), before)
        self.assertEqual(Location.objects.filter(company=self.gucci).count(), 0)
        self.assertIn('DRY-RUN', out.getvalue())

    def test_apply_moves_everything_to_matched_client(self):
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        self.assertEqual(self._under_ker(), (0, 0, 0))
        self.assertTrue(Location.objects.filter(company=self.gucci).exists())
        self.assertTrue(Asset.objects.filter(company=self.gucci).exists())
        self.assertTrue(StoreInspection.objects.filter(company=self.gucci).exists())

    def test_apply_is_idempotent(self):
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        after = self._under_ker()
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        self.assertEqual(self._under_ker(), after)

    def test_unmatched_brand_is_left_in_place(self):
        loc = Location.objects.create(name='Mystery Store', company=self.ker,
                                      location_type='store')
        insp = StoreInspection.objects.create(
            company=self.ker, location=loc, brand_name='NoSuchBrand',
            jda_code='99999', inspection_date=datetime.date(2026, 9, 2),
            status=StoreInspection.Status.PLANNED)
        out = StringIO()
        call_command('rehome_kering_to_subbrands', stdout=out)
        self.assertIn('UNMATCHED', out.getvalue())

        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        insp.refresh_from_db()
        loc.refresh_from_db()
        self.assertEqual(insp.company_id, self.ker.id)
        self.assertEqual(loc.company_id, self.ker.id)
        self.assertEqual(StoreInspection.objects.filter(company=self.gucci).count(), 1)

    def test_batch_follows_when_wholly_one_brand(self):
        insp = StoreInspection.objects.get(jda_code='90001')
        batch = InspectionBatch.objects.create(
            name='Gucci only', company=self.ker, brand='Gucci',
            start_date=datetime.date(2026, 9, 1), end_date=datetime.date(2026, 9, 14))
        insp.batch = batch
        insp.save()
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        batch.refresh_from_db()
        self.assertEqual(batch.company_id, self.gucci.id)

    def test_mixed_batch_stays_on_umbrella(self):
        insp = StoreInspection.objects.get(jda_code='90001')
        batch = InspectionBatch.objects.create(
            name='Mixed', company=self.ker,
            start_date=datetime.date(2026, 9, 1), end_date=datetime.date(2026, 9, 14))
        insp.batch = batch
        insp.save()
        other = StoreInspection.objects.create(
            company=self.ker, brand_name='NoSuchBrand', jda_code='99998',
            inspection_date=datetime.date(2026, 9, 3),
            status=StoreInspection.Status.PLANNED, batch=batch)
        call_command('rehome_kering_to_subbrands', '--apply', stdout=StringIO())
        batch.refresh_from_db()
        other.refresh_from_db()
        insp.refresh_from_db()
        self.assertEqual(batch.company_id, self.ker.id)
        self.assertEqual(other.company_id, self.ker.id)
        self.assertEqual(insp.company_id, self.gucci.id)
