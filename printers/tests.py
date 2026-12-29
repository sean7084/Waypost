"""Tests for the printers app: renderers, label-job builders, APIs, CRUD and the local agent."""

import base64
import datetime
import http.client
import ipaddress
import json
import tempfile
import threading
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from assets.models import Asset, AssetBrand, AssetCategory, AssetModel
from companies.models import Company, Location
from oms.deliveries.models import DeliveryItem, DeliveryOrder
from oms.products.models import ProductPrice, ServiceItem
from oms.quotations.models import Quotation, QuotationItem

from .models import PrinterConfig
from .services import epl, labels, tspl, zpl
from .agent import waypost_print_agent as agent

User = get_user_model()


class PrinterConfigModelTests(SimpleTestCase):
    def test_language_and_dpi_are_derived_from_model(self):
        self.assertEqual(PrinterConfig(model='zd421_203').language, 'zpl')
        self.assertEqual(PrinterConfig(model='zd421_203').dpi, 203)
        self.assertEqual(PrinterConfig(model='gt800').language, 'epl')
        self.assertEqual(PrinterConfig(model='gt800').dpi, 203)
        self.assertEqual(PrinterConfig(model='tsc_t300a').language, 'tspl')
        self.assertEqual(PrinterConfig(model='tsc_t300a').dpi, 300)

    def test_media_mm_from_media_choice(self):
        self.assertEqual(PrinterConfig(media='70x30').media_mm, (70, 30))
        self.assertEqual(PrinterConfig(media='40x15').media_mm, (40, 15))


class LabelRendererTests(SimpleTestCase):
    RECIPIENT_DATA = {
        'name': 'Alice Zhang',
        'phone': '13800000000',
        'address': 'Room 101, Building A, 100 Logistics Road, Pudong New Area, Shanghai',
        'delivery_number': 'DO-20260101-001',
    }
    ASSET_DATA = {
        'asset_number': 'ACME-LAP-001',
        'serial_number': 'SN-001',
        'brand': 'Dell',
        'model': 'Latitude 5440',
    }

    # --- ZPL ---------------------------------------------------------------
    def test_zpl_recipient_dimensions_and_default_copy(self):
        text = zpl.render_recipient_label(
            media_mm=(70, 30), dpi=203, data=self.RECIPIENT_DATA,
        ).decode('utf-8')
        self.assertIn('^XA', text)
        self.assertIn('^XZ', text)
        self.assertIn('^PW559', text)  # 70 / 25.4 * 203 = 559.4
        self.assertIn('^LL240', text)  # 30 / 25.4 * 203 = 239.8
        self.assertIn('^FDAlice Zhang^FS', text)
        self.assertIn('^BCN', text)  # Code128 barcode
        self.assertIn('^FDDO-20260101-001^FS', text)
        self.assertIn('^PQ1,0,0,N', text)

    def test_zpl_recipient_copies(self):
        text = zpl.render_recipient_label(
            media_mm=(70, 30), dpi=203, data=self.RECIPIENT_DATA, copies=3,
        ).decode('utf-8')
        self.assertIn('^PQ3,0,0,N', text)

    def test_zpl_asset_dimensions_at_300dpi_and_copies(self):
        text = zpl.render_asset_label(
            media_mm=(40, 15), dpi=300, data=self.ASSET_DATA, copies=2,
        ).decode('utf-8')
        self.assertIn('^PW472', text)  # 40 / 25.4 * 300 = 472.4
        self.assertIn('^LL177', text)  # 15 / 25.4 * 300 = 177.2
        self.assertIn('^BCN', text)
        self.assertIn('^FDACME-LAP-001^FS', text)
        self.assertIn('^FDSN-001^FS', text)
        self.assertIn('^FDDell Latitude 5440^FS', text)
        self.assertIn('^PQ2,0,0,N', text)

    def test_zpl_escapes_control_characters_in_field_data(self):
        data = dict(self.RECIPIENT_DATA, name='ACME ^XZ ~ test \\ end')
        text = zpl.render_recipient_label(
            media_mm=(70, 30), dpi=203, data=data,
        ).decode('utf-8')
        self.assertIn('^FDACME \\^XZ \\~ test \\\\ end^FS', text)

    # --- EPL ---------------------------------------------------------------
    def test_epl_recipient_dimensions_and_copies(self):
        text = epl.render_recipient_label(
            media_mm=(70, 30), dpi=203, data=self.RECIPIENT_DATA, copies=3,
        ).decode('utf-8')
        self.assertTrue(text.startswith('N\n'))
        self.assertIn('q559', text)
        self.assertIn('Q240,16', text)  # height 240 dots, 2 mm gap = 16 dots
        self.assertIn('"Alice Zhang"', text)
        self.assertRegex(text, r'A\d+,\d+,0,3,\d+,\d+,N,"Alice Zhang"')
        self.assertRegex(text, r'B\d+,\d+,0,1,2,4,\d+,B,"DO-20260101-001"')
        self.assertTrue(text.rstrip().endswith('P3'))

    def test_epl_asset_dimensions_and_default_copy(self):
        text = epl.render_asset_label(
            media_mm=(40, 15), dpi=203, data=self.ASSET_DATA,
        ).decode('utf-8')
        self.assertTrue(text.startswith('N\n'))
        self.assertIn('q320', text)  # 40 / 25.4 * 203 = 319.7
        self.assertIn('Q120,16', text)  # 15 / 25.4 * 203 = 119.9
        self.assertIn('"ACME-LAP-001"', text)
        self.assertRegex(text, r'A\d+,\d+,0,3,\d+,\d+,N,"ACME-LAP-001"')
        self.assertRegex(text, r'B\d+,\d+,0,1,2,4,\d+,B,"ACME-LAP-001"')
        self.assertTrue(text.rstrip().endswith('P1'))

    # --- TSPL --------------------------------------------------------------
    def test_tspl_recipient_dimensions_and_copies(self):
        text = tspl.render_recipient_label(
            media_mm=(70, 30), dpi=300, data=self.RECIPIENT_DATA, copies=2,
        ).decode('utf-8')
        self.assertIn('SIZE 70 mm,30 mm', text)
        self.assertIn('GAP 2 mm,0', text)
        self.assertIn('CLS', text)
        self.assertRegex(text, r'TEXT \d+,\d+,"TSS24\.BF2",0,\d+,\d+,"Alice Zhang"')
        self.assertRegex(text, r'BARCODE \d+,\d+,"128",\d+,1,0,2,4,"DO-20260101-001"')
        self.assertTrue(text.rstrip().endswith('PRINT 2,1'))

    def test_tspl_asset_label_and_default_copy(self):
        text = tspl.render_asset_label(
            media_mm=(40, 15), dpi=300, data=self.ASSET_DATA,
        ).decode('utf-8')
        self.assertIn('SIZE 40 mm,15 mm', text)
        self.assertIn('"ACME-LAP-001"', text)
        self.assertIn('"SN-001"', text)
        self.assertIn('"128"', text)
        self.assertTrue(text.rstrip().endswith('PRINT 1,1'))

    # --- media presets -----------------------------------------------------
    def test_silver_polyester_uses_higher_darkness_and_slower_speed(self):
        polyester = labels.render_label_payload(
            language='zpl',
            label_kind='recipient',
            media_mm=(70, 30),
            dpi=203,
            data=self.RECIPIENT_DATA,
            media_material='silver_polyester',
        ).decode('utf-8')
        paper = labels.render_label_payload(
            language='zpl',
            label_kind='recipient',
            media_mm=(70, 30),
            dpi=203,
            data=self.RECIPIENT_DATA,
            media_material='paper',
        ).decode('utf-8')
        self.assertIn('^MD15', polyester)
        self.assertIn('^PR2', polyester)
        self.assertIn('^MD10', paper)
        self.assertIn('^PR4', paper)


class DeliveryFixtureTestCase(TestCase):
    """Shared delivery/printer fixture for the model-level and API tests."""

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='Acme Trading', code='ACME')
        cls.store = Location.objects.create(
            company=cls.company, name='Nanjing Deji', code='22137',
            location_type=Location.LocationType.STORE,
        )
        cls.category = AssetCategory.objects.create(name='Laptop', code='LAPTOP')
        cls.brand = AssetBrand.objects.create(name='Dell', code='DELL')
        cls.asset_model = AssetModel.objects.create(
            brand=cls.brand, name='Latitude 5440', model_number='L5440',
        )
        cls.asset = Asset.objects.create(
            category=cls.category,
            brand=cls.brand,
            model=cls.asset_model,
            company=cls.company,
            asset_number='ACME-LAP-001',
            serial_number='SN-001',
            description='Laptop',
        )
        cls.asset_no_serial = Asset.objects.create(
            category=cls.category,
            brand=cls.brand,
            company=cls.company,
            asset_number='ACME-LAP-002',
            serial_number='',
        )
        cls.quotation = Quotation.objects.create(
            quotation_number='QT-TEST-001',
            customer=cls.company,
            valid_until=datetime.date.today(),
        )
        cls.service = ServiceItem.objects.create(name='Onsite setup', unit='item')
        cls.service_price = ProductPrice.objects.create(
            service_item=cls.service, price_without_tax=Decimal('100.00'),
        )
        cls.service_quotation_item = QuotationItem.objects.create(
            quotation=cls.quotation,
            product_price=cls.service_price,
            brand_name='Acme',
            product_description='Onsite setup',
            unit='item',
            quantity=1,
            unit_price=Decimal('100.00'),
        )
        cls.delivery = DeliveryOrder.objects.create(
            quotation=cls.quotation,
            delivery_number='DO-TEST-001',
            receiver_name='Alice Zhang',
            receiver_phone='13800000000',
            delivery_address='Room 101, Building A, 100 Logistics Road, Shanghai',
        )
        cls.asset_item = DeliveryItem.objects.create(
            delivery_order=cls.delivery, asset=cls.asset,
        )
        cls.service_item_line = DeliveryItem.objects.create(
            delivery_order=cls.delivery, quotation_item=cls.service_quotation_item,
        )
        cls.no_serial_item = DeliveryItem.objects.create(
            delivery_order=cls.delivery, asset=cls.asset_no_serial,
        )
        cls.recipient_printer = PrinterConfig.objects.create(
            name='Recipient ZD421',
            purpose='recipient',
            model='zd421_203',
            ip_address='192.168.1.10',
            media='70x30',
            media_material='paper',
        )
        cls.asset_printer = PrinterConfig.objects.create(
            name='Asset TSC',
            purpose='asset',
            model='tsc_t300a',
            ip_address='192.168.1.11',
            media='40x15',
            media_material='silver_polyester',
        )
        cls.inactive_printer = PrinterConfig.objects.create(
            name='Old GT800',
            purpose='recipient',
            model='gt800',
            ip_address='192.168.1.12',
            media='70x30',
            media_material='paper',
            is_active=False,
        )
        cls.superadmin = User.objects.create_user(
            username='label_superadmin', password='pw', is_superuser=True,
        )
        cls.regular_user = User.objects.create_user(
            username='label_regular', password='pw',
        )


class LabelJobBuilderTests(DeliveryFixtureTestCase):
    def test_default_copies_per_label_kind(self):
        jobs = labels.build_label_jobs(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
        )
        recipient_jobs = [job for job in jobs if job['label_kind'] == 'recipient']
        asset_jobs = [job for job in jobs if job['label_kind'] == 'asset']
        self.assertEqual(len(recipient_jobs), 1)
        self.assertEqual(len(asset_jobs), 1)

        recipient = recipient_jobs[0]
        self.assertEqual(recipient['copies'], 1)
        self.assertEqual(recipient['host'], '192.168.1.10')
        self.assertEqual(recipient['port'], 9100)
        self.assertEqual(recipient['language'], 'zpl')
        self.assertEqual(recipient['printer_name'], 'Recipient ZD421')
        recipient_payload = base64.b64decode(recipient['payload_b64'])
        self.assertTrue(recipient_payload.startswith(b'^XA'))
        self.assertIn(b'^PQ1', recipient_payload)
        self.assertIn(b'Acme Trading', recipient_payload)
        self.assertIn(b'22137', recipient_payload)
        self.assertIn(b'Nanjing Deji', recipient_payload)

        asset = asset_jobs[0]
        self.assertEqual(asset['copies'], 2)
        self.assertEqual(asset['language'], 'tspl')
        self.assertEqual(asset['host'], '192.168.1.11')
        asset_payload = base64.b64decode(asset['payload_b64'])
        self.assertIn(b'ACME-LAP-001', asset_payload)
        self.assertIn(b'SN-001', asset_payload)
        self.assertIn(b'Dell Latitude 5440', asset_payload)
        self.assertIn(b'PRINT 2,1', asset_payload)

    def test_items_without_asset_or_serial_are_skipped(self):
        data = labels.get_label_job_data(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
        )
        self.assertEqual([job['label_kind'] for job in data['jobs']], ['recipient', 'asset'])
        skipped = {entry['item_id']: entry['reason'] for entry in data['skipped']}
        self.assertEqual(skipped[self.service_item_line.pk], 'no_asset')
        self.assertEqual(skipped[self.no_serial_item.pk], 'missing_serial_number')
        self.assertNotIn(self.asset_item.pk, skipped)

    def test_selected_item_ids_filters_asset_labels(self):
        jobs = labels.build_label_jobs(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
            selected_item_ids=[str(self.asset_item.pk)],
        )
        kind_counts = [job['label_kind'] for job in jobs]
        self.assertEqual(kind_counts.count('asset'), 1)
        self.assertEqual(kind_counts.count('recipient'), 1)

        # Empty selection means "no device lines ticked": recipient label only.
        jobs = labels.build_label_jobs(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
            selected_item_ids=[],
        )
        self.assertEqual([job['label_kind'] for job in jobs], ['recipient'])

        # Selecting only the service line skips it and emits no asset job.
        data = labels.get_label_job_data(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
            selected_item_ids=[self.service_item_line.pk],
        )
        self.assertEqual([job['label_kind'] for job in data['jobs']], ['recipient'])
        self.assertEqual(data['skipped'], [{'item_id': self.service_item_line.pk, 'reason': 'no_asset'}])

    def test_copies_are_clamped(self):
        jobs = labels.build_label_jobs(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
            recipient_copies=999,
            asset_copies=0,
        )
        by_kind = {job['label_kind']: job for job in jobs}
        self.assertEqual(by_kind['recipient']['copies'], labels.MAX_COPIES)
        self.assertEqual(by_kind['asset']['copies'], labels.MIN_COPIES)
        self.assertIn(b'^PQ50', base64.b64decode(by_kind['recipient']['payload_b64']))
        self.assertIn(b'PRINT 1,1', base64.b64decode(by_kind['asset']['payload_b64']))

        jobs = labels.build_label_jobs(
            self.delivery,
            recipient_printer=self.recipient_printer,
            asset_printer=self.asset_printer,
            recipient_copies=-5,
        )
        self.assertEqual(jobs[0]['copies'], 1)


class LabelJobsApiTests(DeliveryFixtureTestCase):
    def setUp(self):
        self.client.force_login(self.superadmin)

    def _url(self):
        return reverse('printers:delivery_label_jobs', args=[self.delivery.pk])

    def test_jobs_returned_for_permitted_user(self):
        response = self.client.get(self._url(), {
            'recipient_printer': self.recipient_printer.pk,
            'asset_printer': self.asset_printer.pk,
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([job['label_kind'] for job in data['jobs']], ['recipient', 'asset'])
        recipient = data['jobs'][0]
        self.assertEqual(recipient['copies'], 1)
        self.assertEqual(recipient['host'], '192.168.1.10')
        self.assertEqual(recipient['port'], 9100)
        self.assertEqual(recipient['language'], 'zpl')
        self.assertEqual(recipient['printer_name'], 'Recipient ZD421')
        self.assertTrue(base64.b64decode(recipient['payload_b64']).startswith(b'^XA'))
        asset = data['jobs'][1]
        self.assertEqual(asset['copies'], 2)
        self.assertEqual(asset['language'], 'tspl')
        reasons = {entry['item_id']: entry['reason'] for entry in data['skipped']}
        self.assertEqual(reasons[self.service_item_line.pk], 'no_asset')

    def test_copies_are_clamped(self):
        response = self.client.get(self._url(), {
            'recipient_printer': self.recipient_printer.pk,
            'asset_printer': self.asset_printer.pk,
            'recipient_copies': '999',
            'asset_copies': '0',
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data['jobs'][0]['copies'], 50)
        self.assertEqual(data['jobs'][1]['copies'], 1)

    def test_inactive_printer_returns_400(self):
        response = self.client.get(self._url(), {'recipient_printer': self.inactive_printer.pk})
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_missing_printer_returns_400(self):
        response = self.client.get(self._url(), {'recipient_printer': 999999})
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_printer_with_wrong_purpose_returns_400(self):
        response = self.client.get(self._url(), {'recipient_printer': self.asset_printer.pk})
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_no_printer_selected_returns_400(self):
        response = self.client.get(self._url())
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.json())

    def test_items_query_param_filters_asset_jobs(self):
        response = self.client.get(self._url(), {
            'asset_printer': self.asset_printer.pk,
            'items': str(self.asset_item.pk),
        })
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([job['label_kind'] for job in data['jobs']], ['asset'])
        self.assertEqual(data['skipped'], [])

        response = self.client.get(self._url(), {
            'asset_printer': self.asset_printer.pk,
            'items': '',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['jobs'], [])

        response = self.client.get(self._url(), {
            'asset_printer': self.asset_printer.pk,
            'items': 'not-an-id',
        })
        self.assertEqual(response.status_code, 400)

    def test_login_required(self):
        self.client.logout()
        response = self.client.get(self._url(), {'recipient_printer': self.recipient_printer.pk})
        self.assertEqual(response.status_code, 302)

    def test_user_without_order_access_forbidden(self):
        self.client.force_login(self.regular_user)
        response = self.client.get(self._url(), {'recipient_printer': self.recipient_printer.pk})
        self.assertEqual(response.status_code, 403)
        self.assertIn('error', response.json())

    def test_printers_api_lists_only_active_printers(self):
        response = self.client.get(reverse('printers:printers_api'))
        self.assertEqual(response.status_code, 200)
        printers = response.json()['printers']
        ids = {printer['id'] for printer in printers}
        self.assertIn(self.recipient_printer.pk, ids)
        self.assertIn(self.asset_printer.pk, ids)
        self.assertNotIn(self.inactive_printer.pk, ids)
        payload = next(printer for printer in printers if printer['id'] == self.asset_printer.pk)
        self.assertEqual(payload, {
            'id': self.asset_printer.pk,
            'name': 'Asset TSC',
            'purpose': 'asset',
            'model': 'tsc_t300a',
            'language': 'tspl',
            'media': '40x15',
            'media_material': 'silver_polyester',
            'ip_address': '192.168.1.11',
            'port': 9100,
        })

    def test_delivery_detail_page_includes_label_print_modal(self):
        response = self.client.get(reverse('deliveries:detail', args=[self.delivery.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="labelPrintModal"')
        self.assertContains(response, f'data-delivery-pk="{self.delivery.pk}"')
        self.assertContains(response, reverse('printers:delivery_label_jobs', args=[self.delivery.pk]))
        self.assertContains(response, reverse('printers:printers_api'))
        self.assertContains(response, 'ACME-LAP-001')


class PrinterCrudPermissionTests(DeliveryFixtureTestCase):
    def test_superadmin_can_view_list_create_form_and_edit_form(self):
        self.client.force_login(self.superadmin)
        list_response = self.client.get(reverse('printers:printer_list'))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'Recipient ZD421')
        self.assertEqual(self.client.get(reverse('printers:printer_create')).status_code, 200)
        self.assertEqual(
            self.client.get(reverse('printers:printer_update', args=[self.recipient_printer.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse('printers:printer_delete', args=[self.recipient_printer.pk])).status_code,
            200,
        )

    def test_superadmin_can_create_update_and_delete(self):
        self.client.force_login(self.superadmin)
        payload = {
            'name': 'New GT800',
            'purpose': 'recipient',
            'model': 'gt800',
            'ip_address': '192.168.1.50',
            'port': 9100,
            'media': '70x30',
            'media_material': 'silver_polyester',
            'is_active': 'on',
        }
        response = self.client.post(reverse('printers:printer_create'), payload)
        self.assertEqual(response.status_code, 302)
        printer = PrinterConfig.objects.get(name='New GT800')
        self.assertEqual(printer.language, 'epl')
        self.assertEqual(printer.dpi, 203)
        self.assertTrue(printer.is_active)

        update_payload = dict(payload, name='Renamed GT800', is_active='')
        response = self.client.post(reverse('printers:printer_update', args=[printer.pk]), update_payload)
        self.assertEqual(response.status_code, 302)
        printer.refresh_from_db()
        self.assertEqual(printer.name, 'Renamed GT800')
        self.assertFalse(printer.is_active)

        response = self.client.post(reverse('printers:printer_delete', args=[printer.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PrinterConfig.objects.filter(pk=printer.pk).exists())

    def test_non_superadmin_gets_403(self):
        self.client.force_login(self.regular_user)
        urls = [
            reverse('printers:printer_list'),
            reverse('printers:printer_create'),
            reverse('printers:printer_update', args=[self.recipient_printer.pk]),
            reverse('printers:printer_delete', args=[self.recipient_printer.pk]),
        ]
        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)

    def test_anonymous_redirected_to_login(self):
        response = self.client.get(reverse('printers:printer_list'))
        self.assertEqual(response.status_code, 302)


class PrinterTestLabelAndAgentDownloadTests(DeliveryFixtureTestCase):
    def test_test_label_returns_one_job_for_the_printer(self):
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('printers:printer_test_label', args=[self.recipient_printer.pk]))
        self.assertEqual(response.status_code, 200)
        jobs = response.json()['jobs']
        self.assertEqual(len(jobs), 1)
        job = jobs[0]
        self.assertEqual(job['host'], '192.168.1.10')
        self.assertEqual(job['port'], 9100)
        self.assertEqual(job['language'], 'zpl')
        self.assertEqual(job['label_kind'], 'test')
        payload = base64.b64decode(job['payload_b64']).decode('utf-8')
        self.assertIn('WAYPOST-TEST', payload)

    def test_test_label_requires_superadmin(self):
        self.client.force_login(self.regular_user)
        response = self.client.get(reverse('printers:printer_test_label', args=[self.recipient_printer.pk]))
        self.assertEqual(response.status_code, 403)

    def test_test_label_on_small_epl_media_uses_compact_layout(self):
        printer = PrinterConfig.objects.create(
            name='GT 800', purpose='asset', model='gt800',
            ip_address='192.168.1.20', media='40x15', media_material='silver_polyester',
        )
        self.client.force_login(self.superadmin)
        response = self.client.get(reverse('printers:printer_test_label', args=[printer.pk]))
        self.assertEqual(response.status_code, 200)
        job = response.json()['jobs'][0]
        self.assertEqual(job['language'], 'epl')
        lines = base64.b64decode(job['payload_b64']).decode('utf-8').splitlines()
        a_lines = [line for line in lines if line.startswith('A')]
        b_lines = [line for line in lines if line.startswith('B')]
        self.assertEqual(len(a_lines), 3)
        self.assertEqual(len(b_lines), 1)
        for line in a_lines:
            command = line.split('"', 1)[0]
            self.assertEqual(command.count(','), 7)  # 7 EPL2 A params
            self.assertIn(',N,"', line)
        command = b_lines[0].split('"', 1)[0]
        self.assertEqual(command.count(','), 8)  # 8 EPL2 B params
        self.assertIn(',B,"WAYPOST-TEST"', b_lines[0])

    def test_agent_download_serves_exe_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'waypost-print-agent.exe'
            exe.write_bytes(b'MZ fake exe')
            with override_settings(PRINT_AGENT_EXE_PATH=exe):
                self.client.force_login(self.regular_user)
                response = self.client.get(reverse('printers:agent_download'))
                self.assertEqual(response.status_code, 200)
                self.assertIn('attachment', response['Content-Disposition'])
                self.assertEqual(b''.join(response.streaming_content), b'MZ fake exe')

    def test_agent_download_redirects_when_not_built(self):
        with tempfile.TemporaryDirectory() as tmp:
            with override_settings(PRINT_AGENT_EXE_PATH=Path(tmp) / 'missing.exe'):
                self.client.force_login(self.superadmin)
                response = self.client.get(reverse('printers:agent_download'))
                self.assertEqual(response.status_code, 302)


class PrintAgentPolicyTests(SimpleTestCase):
    def test_only_port_9100_is_allowed(self):
        self.assertIsNone(agent.check_target('192.168.1.50', 9100))
        self.assertIn('9100', agent.check_target('192.168.1.50', 80))
        self.assertIn('9100', agent.check_target('192.168.1.50', 9101))
        self.assertIsNotNone(agent.check_target('192.168.1.50', 'not-a-port'))

    def test_private_ranges_are_allowed(self):
        for host in ('10.0.0.5', '172.16.5.4', '172.31.255.1', '192.168.0.10', '127.0.0.1'):
            self.assertIsNone(agent.check_target(host, 9100), host)

    def test_public_and_invalid_hosts_are_rejected(self):
        self.assertIsNotNone(agent.check_target('8.8.8.8', 9100))
        self.assertIsNotNone(agent.check_target('172.32.0.1', 9100))
        self.assertIsNotNone(agent.check_target('not-an-ip', 9100))
        self.assertIsNotNone(agent.check_target('', 9100))

    def test_allow_host_overrides_private_range(self):
        allowed = (ipaddress.ip_address('8.8.8.8'),)
        self.assertIsNone(agent.check_target('8.8.8.8', 9100, allowed))
        self.assertIsNotNone(agent.check_target('8.8.4.4', 9100, allowed))

    def test_build_server_refuses_non_loopback_bind(self):
        with self.assertRaises(ValueError):
            agent.build_server(host='0.0.0.0', port=0)

    def test_build_server_parses_allow_lists(self):
        server = agent.build_server(port=0, allow_origins=('https://example.test',), allow_hosts=('8.8.8.8',))
        try:
            self.assertIn('https://example.test', server.allow_origins)
            self.assertIn('https://waypost.istore-tech.cn', server.allow_origins)
            self.assertEqual(server.allow_hosts, (ipaddress.ip_address('8.8.8.8'),))
        finally:
            server.server_close()
        with self.assertRaises(ValueError):
            agent.build_server(port=0, allow_hosts=('not-an-ip',))

    def test_origin_allowlist(self):
        origins = agent.DEFAULT_ALLOWED_ORIGINS
        self.assertTrue(agent.is_origin_allowed('https://waypost.istore-tech.cn', origins))
        self.assertTrue(agent.is_origin_allowed('http://127.0.0.1:8000', origins))
        self.assertTrue(agent.is_origin_allowed('http://localhost:3000', origins))
        self.assertFalse(agent.is_origin_allowed('https://evil.example', origins))
        self.assertFalse(agent.is_origin_allowed('http://localhost.evil.example', origins))
        self.assertFalse(agent.is_origin_allowed('', origins))


class PrintAgentHttpTests(SimpleTestCase):
    def setUp(self):
        self.server = agent.build_server(port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={'poll_interval': 0.05},
            daemon=True,
        )
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())

    def _request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=3)
        try:
            payload = body.encode('utf-8') if isinstance(body, str) else body
            conn.request(method, path, body=payload, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            header_map = {key.lower(): value for key, value in response.getheaders()}
            return response.status, header_map, data
        finally:
            conn.close()

    def test_ping_returns_ok_and_version(self):
        status, _headers, data = self._request('GET', '/ping')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), {'ok': True, 'version': agent.VERSION})

    def test_cors_echoes_only_allowlisted_origins(self):
        status, headers, _data = self._request(
            'GET', '/ping', headers={'Origin': 'https://waypost.istore-tech.cn'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('access-control-allow-origin'), 'https://waypost.istore-tech.cn')

        status, headers, _data = self._request(
            'GET', '/ping', headers={'Origin': 'http://127.0.0.1:8000'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers.get('access-control-allow-origin'), 'http://127.0.0.1:8000')

        status, headers, _data = self._request(
            'GET', '/ping', headers={'Origin': 'https://evil.example'},
        )
        self.assertEqual(status, 200)
        self.assertNotIn('access-control-allow-origin', headers)

    def test_options_preflight_with_private_network(self):
        status, headers, _data = self._request('OPTIONS', '/print', headers={
            'Origin': 'https://waypost.istore-tech.cn',
            'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'content-type',
            'Access-Control-Request-Private-Network': 'true',
        })
        self.assertEqual(status, 204)
        self.assertEqual(headers.get('access-control-allow-origin'), 'https://waypost.istore-tech.cn')
        self.assertEqual(headers.get('access-control-allow-methods'), 'GET, POST, OPTIONS')
        self.assertEqual(headers.get('access-control-allow-headers'), 'Content-Type')
        self.assertEqual(headers.get('access-control-max-age'), '600')
        self.assertEqual(headers.get('access-control-allow-private-network'), 'true')

    def test_options_preflight_without_private_network_header(self):
        status, headers, _data = self._request('OPTIONS', '/print', headers={
            'Origin': 'https://waypost.istore-tech.cn',
            'Access-Control-Request-Method': 'POST',
        })
        self.assertEqual(status, 204)
        self.assertNotIn('access-control-allow-private-network', headers)

    def test_print_rejects_disallowed_port_per_job_with_400(self):
        payload_b64 = base64.b64encode(b'^XA^XZ').decode('ascii')
        body = json.dumps({'jobs': [{'host': '192.168.1.50', 'port': 9999, 'payload_b64': payload_b64}]})
        status, headers, data = self._request('POST', '/print', body=body, headers={
            'Content-Type': 'application/json',
            'Origin': 'https://waypost.istore-tech.cn',
        })
        self.assertEqual(status, 400)
        result = json.loads(data)
        self.assertIn('error', result)
        self.assertFalse(result['results'][0]['ok'])
        self.assertIn('9100', result['results'][0]['error'])
        self.assertEqual(headers.get('access-control-allow-origin'), 'https://waypost.istore-tech.cn')

    @mock.patch.object(agent, 'socket')
    def test_print_sends_payload_to_allowed_target(self, mock_socket):
        sent = {}

        class FakeSocket:
            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

            def sendall(self, data):
                sent['payload'] = data

        mock_socket.create_connection.return_value = FakeSocket()
        payload_b64 = base64.b64encode(b'^XAHELLO^XZ').decode('ascii')
        body = json.dumps({'jobs': [{'host': '192.168.1.50', 'port': 9100, 'payload_b64': payload_b64}]})
        status, _headers, data = self._request(
            'POST', '/print', body=body, headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)['results'], [{'ok': True}])
        self.assertEqual(sent['payload'], b'^XAHELLO^XZ')
        mock_socket.create_connection.assert_called_once_with(('192.168.1.50', 9100), timeout=5)

    @mock.patch.object(agent, 'socket')
    def test_policy_rejection_is_per_job_while_allowed_job_runs(self, mock_socket):
        class FakeSocket:
            def __enter__(self):
                return self

            def __exit__(self, *exc_info):
                return False

            def sendall(self, data):
                pass

        mock_socket.create_connection.return_value = FakeSocket()
        payload_b64 = base64.b64encode(b'^XA^XZ').decode('ascii')
        body = json.dumps({'jobs': [
            {'host': '8.8.8.8', 'port': 9100, 'payload_b64': payload_b64},
            {'host': '192.168.1.50', 'port': 9100, 'payload_b64': payload_b64},
        ]})
        status, _headers, data = self._request(
            'POST', '/print', body=body, headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 400)
        results = json.loads(data)['results']
        self.assertFalse(results[0]['ok'])
        self.assertIn('8.8.8.8', results[0]['error'])
        self.assertEqual(results[1], {'ok': True})
        self.assertEqual(mock_socket.create_connection.call_count, 1)

    @mock.patch.object(agent, 'socket')
    def test_connection_error_is_reported_per_job(self, mock_socket):
        mock_socket.create_connection.side_effect = OSError('refused')
        payload_b64 = base64.b64encode(b'^XA^XZ').decode('ascii')
        body = json.dumps({'jobs': [{'host': '192.168.1.50', 'port': 9100, 'payload_b64': payload_b64}]})
        status, _headers, data = self._request(
            'POST', '/print', body=body, headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 200)
        result = json.loads(data)['results'][0]
        self.assertFalse(result['ok'])
        self.assertIn('refused', result['error'])

    def test_print_rejects_invalid_json_and_shape(self):
        status, _headers, _data = self._request(
            'POST', '/print', body='not json', headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 400)
        status, _headers, _data = self._request(
            'POST', '/print', body=json.dumps({'jobs': 'nope'}), headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 400)

    def test_unknown_path_returns_404(self):
        status, _headers, _data = self._request('GET', '/nope')
        self.assertEqual(status, 404)


class HelpdeskLabelTests(SimpleTestCase):
    DATA = {
        'title': 'Kering Technologies',
        'phone': '4009629833',
        'qr_url': 'https://keringconnect.service-now.com/sp/',
    }

    def test_media_and_purpose_choices(self):
        self.assertEqual(PrinterConfig(media='70x15').media_mm, (70, 15))
        self.assertIn(('helpdesk', 'Helpdesk Label'), PrinterConfig.Purpose.choices)

    def test_zpl_helpdesk_layout(self):
        payload = zpl.render_helpdesk_label(
            media_mm=(70, 15), dpi=203, data=self.DATA, copies=3, darkness=12, speed=2,
        ).decode()
        self.assertIn('^PW559', payload)
        self.assertIn('^LL120', payload)
        # slow feed + lower heat for the solid black panel (ribbon tearing)
        self.assertIn('^MD12', payload)
        self.assertIn('^PR2', payload)
        # ~77% solid black box, reversed white text, native QR code
        self.assertIn('^GB430,120,120,B', payload)
        self.assertIn('^FR^FDKering Technologies^FS', payload)
        self.assertIn('^FR^FDIT Helpdesk: 4009629833^FS', payload)
        self.assertIn('^BQN,2,3^FDQA,https://keringconnect.service-now.com/sp/^FS', payload)
        self.assertIn('^PQ3,0,0,N', payload)

    def test_helpdesk_payload_uses_dedicated_preset_and_400_cap(self):
        payload = labels.render_label_payload(
            language='zpl', label_kind='helpdesk', media_mm=(70, 15), dpi=203,
            data=self.DATA, copies=999, media_material='paper',
        ).decode()
        # dedicated slow preset overrides the paper material preset
        self.assertIn('^MD12', payload)
        self.assertIn('^PR2', payload)
        self.assertIn('^PQ400,0,0,N', payload)

    def test_helpdesk_copies_clamp(self):
        self.assertEqual(labels.clamp_copies(999, maximum=labels.HELPDESK_MAX_COPIES), 400)
        self.assertEqual(labels.clamp_copies(0, maximum=labels.HELPDESK_MAX_COPIES), 1)
        # delivery label cap stays at 50
        self.assertEqual(labels.clamp_copies(999), 50)


class HelpdeskLabelApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.superadmin = User.objects.create_user(
            username='hd_superadmin', password='pw', is_superuser=True,
        )
        cls.regular_user = User.objects.create_user(username='hd_regular', password='pw')
        cls.helpdesk_printer = PrinterConfig.objects.create(
            name='Helpdesk ZD421', purpose='helpdesk', model='zd421_203',
            ip_address='192.168.31.45', media='70x15', media_material='silver_polyester',
        )
        cls.recipient_printer = PrinterConfig.objects.create(
            name='Recipient ZD421', purpose='recipient', model='zd421_203',
            ip_address='192.168.1.10', media='70x30', media_material='paper',
        )
        cls.inactive_helpdesk = PrinterConfig.objects.create(
            name='Old Helpdesk', purpose='helpdesk', model='zd421_203',
            ip_address='192.168.31.46', media='70x15', media_material='silver_polyester',
            is_active=False,
        )
        cls.epl_helpdesk = PrinterConfig.objects.create(
            name='EPL Helpdesk', purpose='helpdesk', model='gt800',
            ip_address='192.168.31.47', media='70x15', media_material='silver_polyester',
        )

    def test_job_for_each_variant_and_copies(self):
        self.client.force_login(self.superadmin)
        for variant, phone in (('office', '4009629833'), ('store', '4009620833')):
            res = self.client.get(reverse('printers:helpdesk_label_jobs'), {
                'printer': self.helpdesk_printer.pk, 'variant': variant, 'copies': 12,
            })
            self.assertEqual(res.status_code, 200, res.content)
            jobs = res.json()['jobs']
            self.assertEqual(len(jobs), 1)
            job = jobs[0]
            self.assertEqual(job['label_kind'], 'helpdesk')
            self.assertEqual(job['copies'], 12)
            self.assertEqual(job['host'], '192.168.31.45')
            self.assertEqual(job['port'], 9100)
            text = base64.b64decode(job['payload_b64']).decode()
            self.assertIn(f'^FDIT Helpdesk: {phone}^FS', text)
            self.assertIn('^PQ12,0,0,N', text)

    def test_copies_clamped_to_400(self):
        self.client.force_login(self.superadmin)
        res = self.client.get(reverse('printers:helpdesk_label_jobs'), {
            'printer': self.helpdesk_printer.pk, 'variant': 'office', 'copies': 9999,
        })
        self.assertEqual(res.status_code, 200)
        text = base64.b64decode(res.json()['jobs'][0]['payload_b64']).decode()
        self.assertIn('^PQ400,0,0,N', text)

    def test_invalid_variant_rejected(self):
        self.client.force_login(self.superadmin)
        res = self.client.get(reverse('printers:helpdesk_label_jobs'), {
            'printer': self.helpdesk_printer.pk, 'variant': 'bogus',
        })
        self.assertEqual(res.status_code, 400)

    def test_wrong_purpose_language_or_inactive_rejected(self):
        self.client.force_login(self.superadmin)
        for printer in (self.recipient_printer, self.epl_helpdesk, self.inactive_helpdesk):
            res = self.client.get(reverse('printers:helpdesk_label_jobs'), {
                'printer': printer.pk, 'variant': 'office',
            })
            self.assertEqual(res.status_code, 400, printer.name)

    def test_missing_or_unknown_printer_rejected(self):
        self.client.force_login(self.superadmin)
        for params in ({'variant': 'office'}, {'printer': 999999, 'variant': 'office'}):
            res = self.client.get(reverse('printers:helpdesk_label_jobs'), params)
            self.assertEqual(res.status_code, 400)

    def test_permissions(self):
        url = reverse('printers:helpdesk_label_jobs')
        params = {'printer': self.helpdesk_printer.pk, 'variant': 'office'}
        self.client.force_login(self.regular_user)
        self.assertEqual(self.client.get(url, params).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url, params).status_code, 302)

    def test_printers_page_shows_helpdesk_section(self):
        self.client.force_login(self.superadmin)
        res = self.client.get(reverse('printers:printer_list'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'id="helpdeskPrintForm"')
        self.assertContains(res, reverse('printers:helpdesk_label_jobs'))
        self.assertContains(res, '192.168.31.45')
        self.assertContains(res, 'Printer Configuration')
        hd = list(res.context['helpdesk_printers'])
        self.assertEqual([p.pk for p in hd], [self.helpdesk_printer.pk])
