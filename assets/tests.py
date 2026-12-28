from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from assets.models import Asset, AssetBrand, AssetCategory, AssetModel
from companies.models import Company, Location
from inspections.models import InspectionDevice, InspectionPhoto, StoreInspection
from rest_framework.test import APIClient
from tests.storage import IsolatedMediaTestCase, png_bytes


class AssetListSourceFilterTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username='root', email='r@x.com', password='pw')
        self.client.force_login(self.admin)
        self.company = Company.objects.create(name='Kering', code='KER')
        self.category = AssetCategory.objects.create(name='Desktop', code='DESK')
        self.brand = AssetBrand.objects.create(name='Dell', code='DELL')
        self.manual = Asset.objects.create(
            asset_number='A-MANUAL', serial_number='SN-MANUAL',
            category=self.category, brand=self.brand, company=self.company,
        )
        self.uploaded = Asset.objects.create(
            asset_number='A-UPLOAD', serial_number='PC2JP53V',
            category=self.category, brand=self.brand, company=self.company,
            source=Asset.AssetSource.INSPECTION_UPLOAD, is_pending_review=True,
        )

    def _list(self, **params):
        params.setdefault('drill_ids', ','.join([str(self.manual.pk), str(self.uploaded.pk)]))
        return self.client.get(reverse('assets:asset_list'), params)

    def test_search_by_serial_finds_uploaded_asset(self):
        response = self._list(search='PC2JP53V')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'PC2JP53V')
        self.assertNotContains(response, 'SN-MANUAL')

    def test_source_filter(self):
        response = self._list(source='inspection_upload')
        self.assertContains(response, 'PC2JP53V')
        self.assertNotContains(response, 'SN-MANUAL')

    def test_pending_review_filter(self):
        response = self._list(pending_review='1')
        self.assertContains(response, 'PC2JP53V')
        self.assertNotContains(response, 'SN-MANUAL')

    def test_confirm_review_clears_pending_flag(self):
        response = self.client.post(reverse('assets:asset_confirm_review', args=[self.uploaded.pk]))
        self.assertEqual(response.status_code, 302)
        self.uploaded.refresh_from_db()
        self.assertFalse(self.uploaded.is_pending_review)

    def test_list_renders_a_server_side_search_box(self):
        response = self.client.get(reverse('assets:asset_list'))
        self.assertContains(response, 'id="assetSearchInput"')
        self.assertNotContains(response, 'type="hidden" name="search"')

    def test_search_finds_serial_without_drill_ids(self):
        response = self.client.get(reverse('assets:asset_list'), {'search': 'PC2JP53V'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('assets:asset_detail', args=[self.uploaded.pk]))
        self.assertNotContains(response, 'SN-MANUAL')

    def test_search_finds_asset_that_has_no_serial(self):
        no_serial = Asset.objects.create(
            asset_number='A-NOSN', serial_number='',
            category=self.category, brand=self.brand, company=self.company,
        )
        detail_url = reverse('assets:asset_detail', args=[no_serial.pk])
        # Without a search it is only a grouped quantity row, not an individual asset.
        grouped = self.client.get(reverse('assets:asset_list'))
        self.assertNotContains(grouped, detail_url)
        searched = self.client.get(reverse('assets:asset_list'), {'search': 'A-NOSN'})
        self.assertContains(searched, detail_url)
        self.assertEqual(searched.context['grouped_assets'], [])


class AssetListFilterPanelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username='root2', email='r2@x.com', password='pw')
        self.client.force_login(self.admin)
        self.company = Company.objects.create(name='Kering', code='KER2')
        self.category = AssetCategory.objects.create(name='Desktop', code='DESK2')
        self.brand_a = AssetBrand.objects.create(name='Dell', code='DELL2')
        self.brand_b = AssetBrand.objects.create(name='HP', code='HP2')
        self.model_a = AssetModel.objects.create(brand=self.brand_a, name='OptiPlex', category=self.category)
        self.model_b = AssetModel.objects.create(brand=self.brand_b, name='EliteDesk', category=self.category)
        self.assignee = User.objects.create_user(username='alice', password='pw', chinese_name='张伟')
        self.dell = Asset.objects.create(
            asset_number='A-DELL', serial_number='SN-DELL', category=self.category,
            brand=self.brand_a, model=self.model_a, company=self.company,
            assigned_to=self.assignee,
        )
        self.hp = Asset.objects.create(
            asset_number='A-HP', serial_number='SN-HP', category=self.category,
            brand=self.brand_b, model=self.model_b, company=self.company,
        )

    def test_filter_panel_collapsed_without_filters_and_expanded_with_any(self):
        bare = self.client.get(reverse('assets:asset_list'))
        self.assertContains(bare, 'class="collapse" id="assetFilterPanel"')
        active_params = (
            {'search': 'SN-DELL'},
            {'brand': str(self.brand_a.pk)},
            {'model': str(self.model_a.pk)},
            {'assignee': 'alice'},
            {'drill_ids': str(self.dell.pk)},
            {'pending_review': '1'},
        )
        for params in active_params:
            response = self.client.get(reverse('assets:asset_list'), params)
            self.assertContains(response, 'class="collapse show" id="assetFilterPanel"', msg_prefix=str(params))
            self.assertTrue(response.context['filters_active'], str(params))

    def test_bulk_edit_renamed_and_collapsed_by_default(self):
        response = self.client.get(reverse('assets:asset_list'))
        self.assertContains(response, 'Batch Edit Assets')
        self.assertContains(response, 'class="collapse" id="bulkEditBody"')
        html = response.content.decode()
        # The selection badge must stay visible while the form body is collapsed.
        self.assertLess(html.index('selectedCountBadge'), html.index('id="bulkEditBody"'))

    def test_client_side_column_filters_are_gone(self):
        response = self.client.get(reverse('assets:asset_list'))
        self.assertNotContains(response, 'column-filter')
        self.assertNotContains(response, 'filterTable')
        self.assertNotContains(response, 'clearAllFilters')

    def test_brand_filter_narrows_results(self):
        response = self.client.get(reverse('assets:asset_list'), {'brand': str(self.brand_a.pk)})
        self.assertContains(response, 'A-DELL')
        self.assertNotContains(response, 'A-HP')

    def test_model_filter_narrows_results(self):
        response = self.client.get(reverse('assets:asset_list'), {'model': str(self.model_b.pk)})
        self.assertContains(response, 'A-HP')
        self.assertNotContains(response, 'A-DELL')

    def test_assignee_filter_matches_username_and_chinese_name(self):
        for value in ('alice', '张伟'):
            response = self.client.get(reverse('assets:asset_list'), {'assignee': value})
            self.assertContains(response, 'A-DELL', msg_prefix=value)
            self.assertNotContains(response, 'A-HP', msg_prefix=value)

    def test_pagination_links_keep_all_filters(self):
        Asset.objects.bulk_create([
            Asset(
                asset_number=f'P-{i:03d}', serial_number=f'SNP-{i:03d}', category=self.category,
                brand=self.brand_a, model=self.model_a, company=self.company,
                assigned_to=self.assignee,
            )
            for i in range(30)
        ])
        response = self.client.get(reverse('assets:asset_list'), {
            'brand': str(self.brand_a.pk), 'model': str(self.model_a.pk),
            'assignee': 'alice', 'source': 'manual',
        })
        html = response.content.decode()
        self.assertIn('?page=2', html)
        for needle in (
            f'brand={self.brand_a.pk}', f'model={self.model_a.pk}',
            'assignee=alice', 'source=manual', '&amp;',
        ):
            self.assertIn(needle, html)

    def test_matched_count_excludes_grouped_rows(self):
        Asset.objects.create(
            asset_number='A-NOSN2', serial_number='', category=self.category,
            brand=self.brand_a, model=self.model_a, company=self.company,
        )
        response = self.client.get(reverse('assets:asset_list'))
        self.assertEqual(response.context['matched_count'], 2)
        self.assertEqual(response.context['grouped_count'], 1)
        self.assertEqual(response.context['total_assets'], 3)


class AssetDetailInspectionPhotoTests(IsolatedMediaTestCase):
    """Asset detail shows the latest inspection's overall/serial photo in three slots."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='photo_admin', email='p@x.com', password='pw')
        cls.company = Company.objects.create(name='Kering', code='KERPH')
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPP')
        cls.brand = AssetBrand.objects.create(name='Lenovo', code='LEN')
        cls.asset = Asset.objects.create(
            asset_number='CVLR-PC2B0X17', serial_number='PC2B0X17',
            category=cls.category, brand=cls.brand, company=cls.company,
        )

    def _detail(self):
        self.client.force_login(self.admin)
        return self.client.get(reverse('assets:asset_detail', args=[self.asset.pk]))

    def _inspection(self, inspection_date):
        return StoreInspection.objects.create(
            company=self.company, jda_code='62216', brand_name='BV', store_name='Chengdu',
            inspection_date=inspection_date, status=StoreInspection.Status.COMPLETED,
        )

    def _device(self, inspection, uid='d1'):
        return InspectionDevice.objects.create(
            store_inspection=inspection, client_device_uid=uid, asset=self.asset,
            asset_id_text=self.asset.asset_number, category='Laptop', sn='PC2B0X17',
        )

    def _photo(self, inspection, device, kind, name):
        return InspectionPhoto.objects.create(
            store_inspection=inspection, device=device, kind=kind,
            image=SimpleUploadedFile(name, png_bytes()),
        )

    def test_overall_and_serial_slots_render_latest_inspection(self):
        old_insp = self._inspection(date(2026, 8, 1))
        old_photo = self._photo(
            old_insp, self._device(old_insp, 'd-old'), InspectionPhoto.Kind.OVERALL, 'old.png')
        new_insp = self._inspection(date(2026, 10, 20))
        new_dev = self._device(new_insp, 'd-new')
        overall = self._photo(new_insp, new_dev, InspectionPhoto.Kind.OVERALL, 'overall.png')
        serial = self._photo(new_insp, new_dev, InspectionPhoto.Kind.SERIAL, 'serial.png')
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, overall.thumbnail_url)
        self.assertContains(response, serial.thumbnail_url)
        self.assertNotContains(response, old_photo.thumbnail_url)
        self.assertContains(response, 'Asset ID Photo')
        self.assertContains(response, 'No photo yet', count=1)

    def test_no_inspection_photos_renders_three_placeholders(self):
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No photo yet', count=3)

    def test_overall_slot_falls_back_to_asset_photo(self):
        self.asset.photo = SimpleUploadedFile('manual.png', png_bytes())
        self.asset.save(update_fields=['photo'])
        response = self._detail()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.asset.photo.url)
        self.assertContains(response, 'No photo yet', count=2)


class AssetDetailSectionsTests(TestCase):
    """Detail page is split into Overview / Parameters / Financial cards."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='sec_admin', email='s@x.com', password='pw')
        cls.company = Company.objects.create(name='Kering', code='KERSEC')
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPS')
        cls.brand = AssetBrand.objects.create(name='Dell', code='DLLSEC')
        cls.warehouse = Location.objects.create(
            company=cls.company, name='IT WH', code='ITWH',
            location_type=Location.LocationType.IT_WAREHOUSE,
            status=Location.LocationStatus.ACTIVE,
        )
        cls.store = Location.objects.create(
            company=cls.company, name='Store 1', code='ST01',
            location_type=Location.LocationType.STORE,
            status=Location.LocationStatus.ACTIVE,
        )

    def _asset(self, **kw):
        defaults = dict(
            asset_number='SEC-001', serial_number='SN-SEC-001',
            category=self.category, brand=self.brand, company=self.company,
        )
        defaults.update(kw)
        return Asset.objects.create(**defaults)

    def _detail(self, asset):
        self.client.force_login(self.admin)
        return self.client.get(reverse('assets:asset_detail', args=[asset.pk]))

    def _inspection(self, when):
        return StoreInspection.objects.create(
            company=self.company, jda_code='62216', brand_name='BV', store_name='Chengdu',
            inspection_date=when, status=StoreInspection.Status.COMPLETED,
        )

    def test_sections_and_renamed_labels(self):
        response = self._detail(self._asset())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Overview')
        self.assertContains(response, 'Financial Information')
        self.assertContains(response, 'User:')
        self.assertContains(response, 'Device Photos')
        for gone in ('Barcode:', 'Condition:', 'Legacy Location Text:', 'Supplier:', 'Assigned To:'):
            self.assertNotContains(response, gone)

    def test_zone_row_hidden_for_non_warehouse(self):
        asset = self._asset(location=self.store, location_zone='Z1',
                            location_rack='R1', location_shelf='S1')
        self.assertNotContains(self._detail(asset), 'Zone / Rack / Shelf:')

    def test_zone_row_shown_for_it_warehouse(self):
        asset = self._asset(location=self.warehouse, location_zone='Z1',
                            location_rack='R2', location_shelf='S3')
        response = self._detail(asset)
        self.assertContains(response, 'Zone / Rack / Shelf:')
        self.assertContains(response, 'Z1 / R2 / S3')

    def test_parameters_hidden_without_collected_device(self):
        self.assertNotContains(self._detail(self._asset()), 'Parameters')

    def test_parameters_show_latest_collected_specs(self):
        from django.utils import timezone
        asset = self._asset(asset_number='SEC-002', serial_number='SN-SEC-002')
        insp = self._inspection(date(2026, 10, 20))
        InspectionDevice.objects.create(
            store_inspection=insp, client_device_uid='d1', asset=asset,
            category='Laptop', sn='SN-SEC-002',
            cpu='Intel i7', memory='16GB', hdd='512GB SSD',
            windows_version='Windows 11', collected_at=timezone.now(),
        )
        response = self._detail(asset)
        self.assertContains(response, 'Parameters')
        self.assertContains(response, 'Intel i7')
        self.assertContains(response, '16GB')
        self.assertContains(response, '512GB SSD')
        self.assertContains(response, 'Windows 11')
        self.assertContains(response, 'Data source:')

    def test_parameters_show_ios_version(self):
        from django.utils import timezone
        asset = self._asset(asset_number='SEC-003', serial_number='SN-SEC-003')
        insp = self._inspection(date(2026, 10, 21))
        InspectionDevice.objects.create(
            store_inspection=insp, client_device_uid='d1', asset=asset,
            category='IOS_Device', sn='SN-SEC-003',
            ios_version='iOS 18.1', collected_at=timezone.now(),
        )
        response = self._detail(asset)
        self.assertContains(response, 'iOS 18.1')
        self.assertNotContains(response, 'CPU:')


class AssetDetailPhotoModalTests(IsolatedMediaTestCase):
    """Clicking a device photo opens the modal viewer instead of a new tab."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='modal_admin', email='m@x.com', password='pw')
        cls.company = Company.objects.create(name='Kering', code='KERMOD')
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPM')
        cls.brand = AssetBrand.objects.create(name='Lenovo', code='LENM')
        cls.asset = Asset.objects.create(
            asset_number='MDL-001', serial_number='SN-MDL-001',
            category=cls.category, brand=cls.brand, company=cls.company,
        )
        cls.insp = StoreInspection.objects.create(
            company=cls.company, jda_code='62216', brand_name='BV', store_name='Chengdu',
            inspection_date=date(2026, 10, 20), status=StoreInspection.Status.COMPLETED,
        )
        cls.device = InspectionDevice.objects.create(
            store_inspection=cls.insp, client_device_uid='d1', asset=cls.asset,
            category='Laptop', sn='SN-MDL-001',
        )
        cls.photo = InspectionPhoto.objects.create(
            store_inspection=cls.insp, device=cls.device,
            kind=InspectionPhoto.Kind.OVERALL,
            image=SimpleUploadedFile('overall.png', png_bytes()),
        )

    def test_photo_triggers_modal_with_full_size_source(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('assets:asset_detail', args=[self.asset.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="photoViewerModal"')
        self.assertContains(response, 'data-bs-target="#photoViewerModal"')
        self.assertContains(response, 'data-full-src="' + self.photo.image.url + '"')


class AssetScanByAssetNumberTests(TestCase):
    """Label barcodes encode asset_number; the scan lookup resolves by it."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='scan_admin', email='sc@x.com', password='pw')
        cls.company = Company.objects.create(name='Kering', code='KERSC')
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPSC')
        cls.brand = AssetBrand.objects.create(name='Dell', code='DLLSC')
        cls.asset = Asset.objects.create(
            asset_number='SCAN-001', serial_number='SN-SCAN-001',
            category=cls.category, brand=cls.brand, company=cls.company,
        )

    def _client(self):
        client = APIClient()
        client.force_authenticate(self.admin)
        return client

    def test_lookup_by_asset_number(self):
        res = self._client().get('/api/v1/assets/by_asset_number/', {'asset_number': 'SCAN-001'})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.data['asset_number'], 'SCAN-001')

    def test_lookup_missing_returns_404(self):
        res = self._client().get('/api/v1/assets/by_asset_number/', {'asset_number': 'NOPE'})
        self.assertEqual(res.status_code, 404)

    def test_lookup_without_param_is_400(self):
        res = self._client().get('/api/v1/assets/by_asset_number/')
        self.assertEqual(res.status_code, 400)

    def test_serializers_drop_removed_fields(self):
        res = self._client().get(f'/api/v1/assets/{self.asset.pk}/')
        self.assertEqual(res.status_code, 200)
        for gone in ('barcode', 'condition', 'current_location'):
            self.assertNotIn(gone, res.data)

    def test_scan_page_points_at_asset_number_route(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('mobile:scan'))
        self.assertContains(response, '/api/v1/assets/by_asset_number/')
        self.assertNotContains(response, 'by_barcode')


class AssetRemovedFieldsTests(TestCase):
    """barcode / condition / current_location are gone from import + sample CSV."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(username='rm_admin', email='rm@x.com', password='pw')
        cls.company = Company.objects.create(name='Kering', code='KERRM')
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPRM')
        cls.brand = AssetBrand.objects.create(name='Dell', code='DLLRM')
        AssetModel.objects.create(brand=cls.brand, name='XPS', category=cls.category)

    def test_sample_csv_drops_removed_columns(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse('assets:sample_csv'))
        self.assertEqual(response.status_code, 200)
        header = response.content.decode().splitlines()[0]
        self.assertNotIn('barcode', header)
        self.assertNotIn('condition', header)
        self.assertIn('serial_number', header)

    def test_old_csv_columns_are_ignored(self):
        from assets.views import process_asset_row
        result = process_asset_row(
            {
                'category': 'Laptop', 'brand': 'Dell', 'model': 'XPS',
                'serial_number': 'OLD-SN-1',
                'barcode': 'BC-OLD', 'condition': 'good', 'current_location': 'Old Place',
            },
            row_num=1, company=self.company, asset_number_mode='auto',
            asset_number_prefix='', duplicate_handling='skip', user=self.admin,
        )
        self.assertTrue(result['success'], result['errors'])
        for gone in ('barcode', 'condition', 'current_location'):
            self.assertNotIn(gone, result['asset_fields'])
