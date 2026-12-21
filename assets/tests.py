from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from assets.models import Asset, AssetBrand, AssetCategory
from companies.models import Company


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
