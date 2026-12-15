"""Services for quotation PDF rendering.

The Excel-template writer that used to live here (``fill_quotation_template`` and
its LibreOffice converter) had no call sites left: quotation PDFs are produced by
``render_quotation_pdf_html`` from an HTML template through WeasyPrint, which
returns bytes and never touches the filesystem. It was deleted rather than
converted, because its output landed in ``MEDIA_ROOT/quotations/generated/``.
"""

from pathlib import Path
from decimal import Decimal

from django.conf import settings
from django.template.loader import render_to_string

from weasyprint import HTML

from oms.quotations.template_registry import get_quotation_template_definition


def _build_pdf_display_row(item, index):
    unit_price_with_tax = item.unit_price * (Decimal('1.00') + (item.tax_rate / Decimal('100.00')))
    return {
        'index': index,
        'model_number': item.model_number,
        'brand_name': item.brand_name,
        'product_description': item.product_description,
        'user_brand': item.user_brand,
        'user_name': item.user_name,
        'unit': item.unit,
        'unit_price': item.unit_price,
        'unit_price_with_tax': unit_price_with_tax,
        'quantity': item.quantity,
        'line_total_without_tax': item.line_total_without_tax,
        'line_total_with_tax': item.line_total_with_tax,
        'tax_amount': item.tax_amount,
    }


def _build_empty_pdf_display_row(index):
    return {
        'index': index,
        'model_number': '',
        'brand_name': '',
        'product_description': '',
        'user_brand': '',
        'user_name': '',
        'unit': '',
        'unit_price': '',
        'unit_price_with_tax': '',
        'quantity': '',
        'line_total_without_tax': '',
        'line_total_with_tax': '',
        'tax_amount': '',
    }


def _build_pdf_display_rows(items, minimum_rows=1):
    rows = [_build_pdf_display_row(item, index) for index, item in enumerate(items, start=1)]
    while len(rows) < minimum_rows:
        rows.append(_build_empty_pdf_display_row(len(rows) + 1))
    return rows


def _build_pdf_section_totals(items):
    total_without_tax = Decimal('0.00')
    total_tax = Decimal('0.00')
    total_with_tax = Decimal('0.00')

    for item in items:
        total_without_tax += item.line_total_without_tax
        total_tax += item.tax_amount
        total_with_tax += item.line_total_with_tax

    vat_percent = Decimal('0.00')
    if total_without_tax:
        vat_percent = (total_tax / total_without_tax) * Decimal('100.00')

    return {
        'total_without_tax': total_without_tax,
        'total_tax': total_tax,
        'total_with_tax': total_with_tax,
        'vat_percent': vat_percent,
    }


def split_quotation_items_for_pdf(ordered_items):
    hardware_items = [item for item in ordered_items if not getattr(item, 'service_item_id', None)]
    service_items = [item for item in ordered_items if getattr(item, 'service_item_id', None)]
    return {
        'hardware_items': hardware_items,
        'service_items': service_items,
        'hardware_display_rows': _build_pdf_display_rows(hardware_items),
        'service_display_rows': _build_pdf_display_rows(service_items),
        'hardware_totals': _build_pdf_section_totals(hardware_items),
        'service_totals': _build_pdf_section_totals(service_items),
    }


def resolve_quotation_pdf_template(quotation, template_code=None):
    return get_quotation_template_definition(template_code or quotation.pdf_template)


def render_quotation_pdf_html(quotation, template_code=None, items=None):
    """Render quotation PDF bytes from Django HTML template (LibreOffice-free path).

    ``items`` lets callers (e.g. the default-template preview) pass a ready list of
    line items instead of requiring a saved quotation with persisted related rows.
    """
    if items is not None:
        ordered_items = list(items)
    else:
        ordered_items = list(quotation.items.all().order_by('id'))
    pdf_sections = split_quotation_items_for_pdf(ordered_items)
    template_definition = resolve_quotation_pdf_template(quotation, template_code=template_code)

    vat_percent = Decimal('0.00')
    if quotation.total_without_tax:
        vat_percent = (quotation.total_tax / quotation.total_without_tax) * Decimal('100')

    context = {
        'quotation': quotation,
        'items': ordered_items,
        'vat_percent': vat_percent,
        'template_definition': template_definition,
        'remarks_text': quotation.get_effective_remarks(ordered_items=ordered_items),
        'logo_path': (Path(settings.BASE_DIR) / 'static' / 'images' / 'quotation_template_logo.png').resolve().as_uri(),
        'header_rule_path': (Path(settings.BASE_DIR) / 'static' / 'images' / 'quotation_header_rule.png').resolve().as_uri(),
        'seal_path': (Path(settings.BASE_DIR) / 'static' / 'images' / 'sample_contact_seal.png').resolve().as_uri(),
        'prepared_by_company': settings.COMPANY_NAME_ZH,
    }
    context.update(pdf_sections)
    html = render_to_string(template_definition['template_path'], context)
    return HTML(string=html, base_url=str(settings.BASE_DIR)).write_pdf()


def build_sample_quotation(template_code):
    """Construct a transient (unsaved) quotation + line items for template preview.

    Nothing is written to the DB: the default-template preview must render all three
    styles with representative data without creating rows in production. The caller
    passes the returned items to ``render_quotation_pdf_html(..., items=items)``.
    """
    import datetime

    from django.utils import timezone

    from companies.models import Company
    from .models import Quotation, QuotationItem

    today = datetime.date.today()
    customer = Company(name='示例客户 Sample Client', code='DEMO')
    quotation = Quotation(
        quotation_number='QT-DEMO-0001',
        customer=customer,
        quotation_date=today,
        valid_until=today + datetime.timedelta(days=30),
        status=Quotation.QuotationStatus.SENT,
        pdf_template=template_code,
        remarks='',
        attn='张三',
        tel='13800000000',
        created_at=timezone.now(),
    )

    def _make_item(brand, desc, model, unit, qty, price, *, service=False):
        item = QuotationItem(
            quotation=quotation,
            brand_name=brand,
            product_description=desc,
            model_number=model,
            unit=unit,
            quantity=qty,
            unit_price=Decimal(str(price)),
            tax_rate=Decimal('13.00'),
        )
        item.price_without_tax = item.unit_price * item.quantity
        item.tax_amount = item.price_without_tax * (item.tax_rate / Decimal('100.00'))
        item.line_total_without_tax = item.price_without_tax
        item.line_total_with_tax = item.price_without_tax + item.tax_amount
        if service:
            # Sentinel id so split_quotation_items_for_pdf routes this row to services
            # without needing a persisted ServiceItem.
            item.service_item_id = 1
        return item

    items = [
        _make_item('Lenovo', 'ThinkPad X1 Carbon 商用笔记本', 'X1C-G12', '台', 2, '9800.00'),
        _make_item('Logitech', '无线鼠标 M650', 'M650', '个', 5, '299.00'),
        _make_item('服务', '现场部署与调试服务', '', '项', 1, '1500.00', service=True),
    ]

    quotation.total_without_tax = sum((i.line_total_without_tax for i in items), Decimal('0.00'))
    quotation.total_tax = sum((i.tax_amount for i in items), Decimal('0.00'))
    quotation.total_with_tax = sum((i.line_total_with_tax for i in items), Decimal('0.00'))
    return quotation, items
