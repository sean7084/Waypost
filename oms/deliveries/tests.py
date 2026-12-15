from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from oms.deliveries import services


class _Row:
    def __init__(self, n):
        self.serial_number = n
        self.brand_name = 'Brand'
        self.product_description = 'Desc %d' % n
        self.user_brand = 'UserBrand'
        self.user_name = 'UserName'
        self.quantity = n


class _QS(list):
    def all(self):
        return self

    def order_by(self, *a):
        return self


class _FakeDelivery:
    def __init__(self, items):
        self.items = _QS(items)
        self.delivery_method = 'courier'


class DeliveryPdfRendererTests(SimpleTestCase):
    def _call(self, items):
        with mock.patch.object(services, 'render_to_string') as rts, mock.patch.object(services, 'HTML') as html_cls:
            html_cls.return_value.write_pdf.return_value = b'%PDF'
            services.render_delivery_pdf_html(_FakeDelivery(items))
            return rts.call_args.args

    def test_only_content_rows_rendered(self):
        name, ctx = self._call([_Row(1), _Row(2), _Row(3)])
        self.assertEqual(name, 'deliveries/pdf_v2_style.html')
        self.assertEqual(len(ctx['display_rows']), 3)
        self.assertIn('header_rule_path', ctx)

    def test_empty_delivery_keeps_one_blank_row(self):
        _name, ctx = self._call([])
        self.assertEqual(len(ctx['display_rows']), 1)


class DeliveryPdfTemplateTests(SimpleTestCase):
    def test_template_renders_title_and_items(self):
        delivery = SimpleNamespace(
            delivery_date=date(2026, 1, 2),
            quotation=SimpleNamespace(customer=SimpleNamespace(name='客户甲')),
            receiver_name='李四',
            receiver_phone='13800000000',
            delivery_address='上海市某区某路 1 号',
        )
        html = render_to_string('deliveries/pdf_v2_style.html', {
            'delivery': delivery,
            'display_rows': [
                {'serial_number': 1, 'brand_name': 'Brand', 'product_description': 'Desc',
                 'user_brand': 'UB', 'user_name': 'UN', 'quantity': 2},
            ],
            'delivery_method_display': '顺丰快递',
            'logo_path': 'file:///logo.png',
            'header_rule_path': 'file:///rule.png',
            'acceptance_text': '验收方式说明',
        })
        self.assertIn('签收单', html)
        self.assertIn('客户甲', html)
        self.assertIn('<th', html)
