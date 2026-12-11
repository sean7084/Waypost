"""Tests for the Kering 2026 health-check import (Legs A/B/C).

Pure normalizer/matcher tests are hermetic. The end-to-end tests build a tiny
staging tree in memory / temp files and exercise the real importer + photo service
against the test database, with photo storage redirected to a temp dir. A final
test runs the real "Done" store 82143 but is skipped when the office share is not
reachable, so CI stays green without the mount.
"""
import io
import json
import os
import shutil
import tempfile

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image

from companies.models import Company
from inspections.models import InspectionDevice, InspectionPhoto, StoreInspection
from inspections.services import healthcheck_source as src
from inspections.services import healthcheck_photos as photo_svc
from inspections.services.image_compression import compress_original_bytes, ORIGINAL_LONG_EDGE
from inspections.services.model_aliases import normalize_brand_model

REAL_ROOT = r'X:\Kering\2026 Kering 设备巡检'


def _redirect_media_storage(location):
    storages = dict(settings.STORAGES)
    storages['default'] = {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
        'OPTIONS': {'location': location},
    }
    return override_settings(STORAGES=storages)


class NormalizerTests(TestCase):
    def test_brand_model_merge_and_distinct(self):
        self.assertEqual(normalize_brand_model('IPhone SE'), normalize_brand_model('iphone se'))
        self.assertEqual(normalize_brand_model('Lenovo-M70q'), 'Lenovo-M70Q')
        self.assertEqual(normalize_brand_model('RFID 8500'), normalize_brand_model('RFD 8500'))
        self.assertNotEqual(normalize_brand_model('Epson TM-T88V'), normalize_brand_model('Epson TM-T88VI'))
        self.assertNotEqual(normalize_brand_model('iPad 7th'), normalize_brand_model('iPad 9th'))

    def test_normalize_asset_row(self):
        row = {'Category': 'iOS_device', 'Brand-Model': 'IPhone SE', 'SN': '  AB12 ',
               'Asset ID': '-', 'Status': 'Not in store', 'Usage': 'pulic',
               'Intact Asset Tag': '是', 'Warranty-start': '2020-01-06'}
        out = src._normalize_asset_row(row, '82143', 'Beijing SKP Men(2F)', 5)
        self.assertEqual(out['Category'], 'iOS_device')          # importer normalizes casing later
        self.assertEqual(out['Brand-Model'], 'Apple-iPhone SE')
        self.assertEqual(out['SN'], 'AB12')
        self.assertTrue(out['Asset ID'].startswith('KER-82143-005'))  # placeholder synthesized
        self.assertEqual(out['Status'], 'not_in_store')
        self.assertEqual(out['Usage'], 'Public')
        self.assertEqual(out['Intact Asset Tag'], 'Y')
        self.assertEqual(out['Warranty-start'], '2020-01-06')
        self.assertTrue(out['_synthesized'])

    def test_dedup_picks_latest_week(self):
        stores = [
            {'jda': '38103', 'brand': 'YSL', 'store_name': 'X', 'week': 'W1', 'branch': 'b', 'path': 'p1', 'folder_name': '38103 YSL X'},
            {'jda': '38103', 'brand': 'YSL', 'store_name': 'X', 'week': 'W3', 'branch': 'b', 'path': 'p2', 'folder_name': '38103 YSL X'},
            {'jda': '82105', 'brand': 'BAL', 'store_name': 'Y', 'week': '', 'branch': 'b', 'path': 'p3', 'folder_name': '82105 BAL Y'},
        ]
        chosen, report = src.dedup_by_jda(stores)
        self.assertEqual(chosen['38103']['week'], 'W3')
        self.assertEqual(len(chosen), 2)
        self.assertEqual(len(report), 1)


class PhotoMatcherTests(TestCase):
    def _index(self):
        return src._build_sn_index([
            {'SN': 'WP03762278 WP03060123', 'Asset ID': 'A1'},
            {'SN': 'PC2JP544', 'Asset ID': 'A2'},
        ])

    def test_dash_and_underscore_both_match(self):
        idx = self._index()
        m = src._match_photo_file('AR_Device_AR_S2S_PI_BRN014931UN24_1.jpg',
                                  src._build_sn_index([{'SN': 'BRN014931UN24', 'Asset ID': 'A'}]))
        self.assertEqual((m['match'], m['kind'], m['index']), ('device', 'overall', 1))
        m2 = src._match_photo_file('AR_DeviceBRN014931UN24-2.jpg',
                                   src._build_sn_index([{'SN': 'BRN014931UN24', 'Asset ID': 'A'}]))
        self.assertEqual((m2['match'], m2['kind'], m2['index']), ('device', 'serial', 2))

    def test_multi_sn_device(self):
        m = src._match_photo_file('AIO_Printer_WP03762278_WP03060123_2.jpg', self._index())
        self.assertEqual((m['match'], m['index']), ('device', 2))

    def test_network_and_unmatched(self):
        idx = self._index()
        self.assertEqual(src._match_photo_file('Switch.jpg', idx)['match'], 'network')
        self.assertEqual(src._match_photo_file('Ethernet.jpg', idx)['kind'], 'speedtest_ethernet')
        self.assertEqual(src._match_photo_file('mystery_photo.jpg', idx)['match'], 'unmatched')


class CompressionTests(TestCase):
    def test_shrinks_only_and_jpeg(self):
        buf = io.BytesIO()
        Image.new('RGB', (4000, 3000), (10, 20, 30)).save(buf, format='PNG')
        buf.seek(0)
        out = compress_original_bytes(buf)
        im = Image.open(io.BytesIO(out))
        self.assertLessEqual(max(im.size), ORIGINAL_LONG_EDGE)
        self.assertEqual(im.format, 'JPEG')

    def test_small_image_not_enlarged(self):
        buf = io.BytesIO()
        Image.new('RGB', (300, 200)).save(buf, format='PNG')
        buf.seek(0)
        im = Image.open(io.BytesIO(compress_original_bytes(buf)))
        self.assertLessEqual(max(im.size), 300)

    def test_matches_miniprogram_capture_constants(self):
        """Server import cap must equal the client capture cap (no drift)."""
        from inspections.services.image_compression import ORIGINAL_QUALITY
        js = os.path.join(settings.BASE_DIR, 'miniprogram', 'utils', 'image.js')
        if not os.path.isfile(js):
            self.skipTest('miniprogram image.js not present')
        text = open(js, encoding='utf-8').read()
        self.assertIn(f'MAX_LONG_EDGE = {ORIGINAL_LONG_EDGE}', text)
        self.assertIn(f'QUALITY = {ORIGINAL_QUALITY}', text)


def _make_asset_rows():
    return [
        {'STORE': 'S', 'JDA': '90001', 'Asset ID': 'A1', 'Category': 'Desktop',
         'Brand-Model': 'Lenovo-M70Q', 'SN': 'SNDESK1', 'Warranty-start': '2020-01-01',
         'Usage': 'Xstore', 'Status': 'in_store', 'Comment': '', 'IP Address': '10.0.0.1',
         'CPU': 'Intel i5', 'Memory': '16 GB', 'HDD': '256 GB',
         'Windows&IOS Version': 'Windows 11', 'Drive C Free Space': '100 GB',
         'Intact Asset Tag': 'Y'},
        {'STORE': 'S', 'JDA': '90001', 'Asset ID': 'A2', 'Category': 'IOS_Device',
         'Brand-Model': 'Apple-iPad 9th Gen', 'SN': 'SNIPAD2', 'Warranty-start': '',
         'Usage': 'AR/S2S/PI', 'Status': 'not_in_store', 'Comment': '', 'IP Address': '',
         'CPU': '', 'Memory': '', 'HDD': '', 'Windows&IOS Version': '17.5',
         'Drive C Free Space': '', 'Intact Asset Tag': ''},
    ]


class EndToEndTests(TestCase):
    def setUp(self):
        self.stage = tempfile.mkdtemp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.stage, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        os.makedirs(os.path.join(self.stage, 'schedule'))
        os.makedirs(os.path.join(self.stage, 'assets'))
        os.makedirs(os.path.join(self.stage, 'photos', '90001'))

    def _stage_files(self):
        sched = {'JDA': '90001', 'Brand': 'Gucci', 'Store Name': 'Test Gucci',
                 'inspection_date': '2026-09-01', 'AM/PM': 'AM'}
        with open(os.path.join(self.stage, 'schedule', '90001.xlsx'), 'wb') as fh:
            fh.write(src._one_sheet_bytes([sched], src.SCHEDULE_HEADERS))
        with open(os.path.join(self.stage, 'assets', '90001.xlsx'), 'wb') as fh:
            fh.write(src._one_sheet_bytes(_make_asset_rows(), src.ASSET_HEADERS))

    def _import_devices(self):
        from inspections.services.kering_import import import_kering_master
        from django.utils import timezone
        collected_at = timezone.make_aware(__import__('datetime').datetime(2026, 9, 1, 12, 0))
        return import_kering_master(
            SimpleUploadedFile('90001.xlsx', open(os.path.join(self.stage, 'schedule', '90001.xlsx'), 'rb').read()),
            SimpleUploadedFile('90001.xlsx', open(os.path.join(self.stage, 'assets', '90001.xlsx'), 'rb').read()),
            company_name='Kering', company_code='KER',
            collected_at=collected_at, inspection_status=StoreInspection.Status.COMPLETED,
            dry_run=False,
        )

    def test_leg_b_stamps_devices_in_store(self):
        self._stage_files()
        self._import_devices()
        insp = StoreInspection.objects.get(jda_code='90001')
        self.assertEqual(insp.status, StoreInspection.Status.COMPLETED)
        self.assertEqual(insp.devices.count(), 2)
        # B1 canary: in_store devices must carry collected_at (else reports "Not In Store").
        for dev in insp.devices.filter(status='in_store'):
            self.assertIsNotNone(dev.collected_at)
        # Status column honored, not hardcoded.
        self.assertTrue(insp.devices.filter(status='not_in_store').exists())
        # Readings round-tripped; version split by category.
        ipad = insp.devices.get(sn='SNIPAD2')
        self.assertEqual(ipad.ios_version, '17.5')
        self.assertEqual(ipad.windows_version, '')

    def test_leg_b_dry_run_writes_nothing(self):
        self._stage_files()
        with open(os.path.join(self.stage, 'manifest.json'), 'w', encoding='utf-8') as fh:
            json.dump({'stores': {'90001': {'jda': '90001', 'brand': 'Gucci',
                                            'onsite_date': '2026-09-01', 'skipped': False,
                                            'device_rows': 2, 'photo_winners': 0}}}, fh)
        from django.core.management import call_command
        before = Company.objects.count()
        call_command('import_kering_healthcheck', '--from-stage',
                     '--stage-dir', self.stage, '--dry-run')
        self.assertFalse(Company.objects.filter(name='Kering').exists())
        self.assertEqual(Company.objects.count(), before)
        self.assertEqual(StoreInspection.objects.count(), 0)

    def test_leg_c_creates_photos_idempotent(self):
        self._stage_files()
        self._import_devices()
        insp = StoreInspection.objects.get(jda_code='90001')
        dev = insp.devices.get(sn='SNDESK1')
        # one staged compressed jpeg + a map entry, and a network photo
        buf = io.BytesIO()
        Image.new('RGB', (500, 400), (200, 10, 10)).save(buf, format='JPEG')
        with open(os.path.join(self.stage, 'photos', '90001', 'p1.jpg'), 'wb') as fh:
            fh.write(buf.getvalue())
        entries = [
            {'staged_file': 'p1.jpg', 'match': 'device', 'sn': 'SNDESK1', 'asset_id': 'A1',
             'kind': 'overall', 'index': 1, 'bytes': 100},
            {'staged_file': 'p1.jpg', 'match': 'device', 'sn': 'SNDESK1', 'asset_id': 'A1',
             'kind': 'serial', 'index': 2, 'bytes': 100},
            {'staged_file': 'p1.jpg', 'match': 'network', 'kind': 'router', 'index': 1},
        ]
        with open(os.path.join(self.stage, 'photos', '90001', 'map.json'), 'w', encoding='utf-8') as fh:
            json.dump(entries, fh)
        company = Company.objects.get(name='Kering')
        with _redirect_media_storage(self.media):
            res = photo_svc.import_store_photos(insp, self.stage)
            self.assertEqual(res['created'], 3)
            self.assertEqual(InspectionPhoto.objects.filter(store_inspection=insp).count(), 3)
            overall = insp.photos.get(kind=InspectionPhoto.Kind.OVERALL, device=dev)
            self.assertTrue(overall.image.name.endswith('.jpg'))
            self.assertTrue(overall.display_name.endswith('-1.jpg'))
            # thumbnail derivative present
            from inspections.services.thumbnails import thumbnail_storage_name
            from django.core.files.storage import default_storage
            self.assertTrue(default_storage.exists(thumbnail_storage_name(overall)))
            # idempotent re-run
            res2 = photo_svc.import_store_photos(insp, self.stage)
            self.assertEqual(res2['created'], 0)
            self.assertEqual(res2['skipped_existing'], 3)

    def test_real_store_82143(self):
        if not os.path.isdir(os.path.join(REAL_ROOT, 'BAL Done')):
            self.skipTest('office share not reachable')
        stores = src.discover_store_folders(REAL_ROOT)
        one = [s for s in stores if s['jda'] == '82143'][0]
        stage = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, stage, ignore_errors=True)
        entry, rows = src.stage_store(one, stage)
        self.assertEqual(entry['device_rows'], 16)
        self.assertEqual(len(rows), 16)
        self.assertTrue(entry['onsite_date'].startswith('2026-'))
        self.assertGreaterEqual(entry['photo_winners'], 20)
        from inspections.services.kering_import import import_kering_master
        from django.utils import timezone
        sched = SimpleUploadedFile('s.xlsx', open(os.path.join(stage, 'schedule', '82143.xlsx'), 'rb').read())
        assets = SimpleUploadedFile('a.xlsx', open(os.path.join(stage, 'assets', '82143.xlsx'), 'rb').read())
        collected_at = timezone.make_aware(
            __import__('datetime').datetime(2026, 10, 28, 12, 0))
        with _redirect_media_storage(tempfile.mkdtemp()):
            import_kering_master(sched, assets, collected_at=collected_at,
                                 inspection_status=StoreInspection.Status.COMPLETED)
            insp = StoreInspection.objects.get(jda_code='82143')
            self.assertEqual(insp.devices.count(), 16)
            res = photo_svc.import_store_photos_for_jda('82143', stage, Company.objects.get(name='Kering'))
            self.assertGreater(res['created'], 20)
            # B1 canary: no in_store device left uncollected.
            self.assertEqual(
                insp.devices.filter(status='in_store', collected_at__isnull=True).count(), 0)
            # most stores yield overall+serial per device -> well over half the devices photographed
            self.assertGreaterEqual(
                InspectionPhoto.objects.filter(store_inspection=insp, device__isnull=False).count(), 15)
