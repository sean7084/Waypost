from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from assets.models import Asset, AssetBrand, AssetCategory, AssetModel
from companies.models import Company
from inspections.models import InspectionDevice, InspectionPhoto, StoreInspection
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
