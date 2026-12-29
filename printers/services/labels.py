"""Label rendering service.

Turns a delivery order plus two :class:`printers.models.PrinterConfig` rows into
print jobs for the local print agent. The agent receives ``{host, port,
payload_b64}`` jobs and writes the decoded bytes to the printer over raw TCP;
Django never opens a socket to the office LAN (the Aliyun server cannot reach
it anyway).

The low-level renderers in ``zpl.py`` / ``epl.py`` / ``tspl.py`` are pure
functions; the builders here only read model attributes and hand plain values
to those renderers.
"""

import base64

from . import epl, tspl, zpl

MIN_COPIES = 1
MAX_COPIES = 50
DEFAULT_RECIPIENT_COPIES = 1
DEFAULT_ASSET_COPIES = 2

# IT Helpdesk "400" labels: black panel + QR, 70x15 mm silver polyester.
# Two variants differ only by the hotline printed on the second line.
HELPDESK_MAX_COPIES = 400
HELPDESK_TITLE = 'Kering Technologies'
HELPDESK_QR_URL = 'https://keringconnect.service-now.com/sp/'
HELPDESK_VARIANTS = {
    'office': '4009629833',
    'store': '4009620833',
}
# Large solid-black panel: lower heat and a slow feed to stop the ribbon tearing.
HELPDESK_PRESET = (12, 2)

# Print settings per media material: ``media_material -> language -> (darkness, speed)``.
# Silver polyester ("亚银纸") is a smooth synthetic stock that needs more print
# heat (higher darkness) and a slower feed (lower speed, ips) than plain paper
# for the transfer to bond evenly; paper runs cooler and faster.
MEDIA_PRESETS = {
    'silver_polyester': {
        'zpl': (15, 2),
        'epl': (15, 2),
        'tspl': (12, 2),
    },
    'paper': {
        'zpl': (10, 4),
        'epl': (10, 4),
        'tspl': (8, 4),
    },
}

RENDERERS = {
    ('zpl', 'recipient'): zpl.render_recipient_label,
    ('zpl', 'asset'): zpl.render_asset_label,
    ('zpl', 'helpdesk'): zpl.render_helpdesk_label,
    ('epl', 'recipient'): epl.render_recipient_label,
    ('epl', 'asset'): epl.render_asset_label,
    ('tspl', 'recipient'): tspl.render_recipient_label,
    ('tspl', 'asset'): tspl.render_asset_label,
}


def clamp_copies(value, default=DEFAULT_RECIPIENT_COPIES, maximum=MAX_COPIES):
    """Clamp a copy count to 1..``maximum``; unusable values fall back to ``default``."""
    try:
        copies = int(value)
    except (TypeError, ValueError):
        copies = default
    return max(MIN_COPIES, min(maximum, copies))


def media_preset(language, media_material):
    """Return ``(darkness, speed)`` for a language/material pair, or ``(None, None)``."""
    return MEDIA_PRESETS.get(media_material, {}).get(language, (None, None))


def render_label_payload(*, language, label_kind, media_mm, dpi, data, copies=1, media_material='paper'):
    """Render one label kind to raw printer bytes, applying the media preset."""
    renderer = RENDERERS.get((language, label_kind))
    if renderer is None:
        raise ValueError(f'Unsupported printer language/label kind: {language!r}/{label_kind!r}')
    if label_kind == 'helpdesk':
        darkness, speed = HELPDESK_PRESET
        maximum = HELPDESK_MAX_COPIES
    else:
        darkness, speed = media_preset(language, media_material)
        maximum = MAX_COPIES
    return renderer(
        media_mm=media_mm,
        dpi=dpi,
        data=data,
        copies=clamp_copies(copies, maximum=maximum),
        darkness=darkness,
        speed=speed,
    )


def build_recipient_label_data(delivery):
    """Recipient label lines: customer/brand, JDA code (or user), location name.

    Mirrors the legacy label layout: line 1 the client/brand, line 2 the store
    JDA code (falling back to the line's user when present), line 3 the store
    name. Falls back to the delivery's receiver fields when the quotation has
    no customer/location yet.
    """
    customer = delivery.quotation.customer if delivery.quotation_id else None
    location = customer.locations.order_by('name').first() if customer is not None else None
    first_item = delivery.items.first()
    user_name = (first_item.user_name or '') if first_item is not None else ''
    jda_code = (location.code or '') if location is not None else ''
    return {
        'name': (customer.name if customer is not None else '') or delivery.receiver_name or '',
        'phone': jda_code or user_name,
        'address': (location.name if location is not None else '') or delivery.delivery_address or '',
        'delivery_number': delivery.delivery_number or '',
    }


def build_asset_label_data(item):
    """Extract the asset-label fields from a DeliveryItem (needs a linked asset)."""
    asset = item.asset if getattr(item, 'asset_id', None) else None
    serial_number = getattr(item, 'serial_number', '') or ''
    brand_name = getattr(item, 'brand_name', '') or ''
    product_description = getattr(item, 'product_description', '') or ''
    if asset is None:
        return {
            'asset_number': '',
            'serial_number': serial_number,
            'brand': brand_name,
            'model': product_description,
        }

    brand = brand_name or (asset.brand.name if asset.brand_id else '')
    model_name = ''
    if asset.model_id:
        asset_model = asset.model
        model_name = getattr(asset_model, 'name', '') or getattr(asset_model, 'model_number', '') or ''
    if not model_name:
        model_name = product_description
    return {
        'asset_number': asset.asset_number or '',
        'serial_number': serial_number or asset.serial_number or '',
        'brand': brand,
        'model': model_name,
    }


def _job_dict(printer, *, label_kind, copies, payload):
    return {
        'host': str(printer.ip_address),
        'port': int(printer.port),
        'language': printer.language,
        'label_kind': label_kind,
        'copies': copies,
        'payload_b64': base64.b64encode(payload).decode('ascii'),
        'printer_name': printer.name,
    }


def _normalize_selected_ids(selected_item_ids):
    if selected_item_ids is None:
        return None
    normalized = set()
    for value in selected_item_ids:
        try:
            normalized.add(int(value))
        except (TypeError, ValueError):
            continue
    return normalized


def _build_jobs_and_skipped(
    delivery,
    *,
    recipient_printer,
    asset_printer,
    recipient_copies,
    asset_copies,
    selected_item_ids,
):
    jobs = []
    skipped = []

    if recipient_printer is not None:
        recipient_copies = clamp_copies(recipient_copies, DEFAULT_RECIPIENT_COPIES)
        payload = render_label_payload(
            language=recipient_printer.language,
            label_kind='recipient',
            media_mm=recipient_printer.media_mm,
            dpi=recipient_printer.dpi,
            data=build_recipient_label_data(delivery),
            copies=recipient_copies,
            media_material=recipient_printer.media_material,
        )
        jobs.append(_job_dict(
            recipient_printer,
            label_kind='recipient',
            copies=recipient_copies,
            payload=payload,
        ))

    if asset_printer is not None:
        asset_copies = clamp_copies(asset_copies, DEFAULT_ASSET_COPIES)
        selected = _normalize_selected_ids(selected_item_ids)
        items = delivery.items.select_related('asset', 'asset__brand', 'asset__model').all()
        for item in items:
            if selected is not None and item.pk not in selected:
                continue
            if not item.asset_id:
                skipped.append({'item_id': item.pk, 'reason': 'no_asset'})
                continue
            data = build_asset_label_data(item)
            if not data['asset_number']:
                skipped.append({'item_id': item.pk, 'reason': 'missing_asset_number'})
                continue
            if not data['serial_number']:
                skipped.append({'item_id': item.pk, 'reason': 'missing_serial_number'})
                continue
            payload = render_label_payload(
                language=asset_printer.language,
                label_kind='asset',
                media_mm=asset_printer.media_mm,
                dpi=asset_printer.dpi,
                data=data,
                copies=asset_copies,
                media_material=asset_printer.media_material,
            )
            jobs.append(_job_dict(
                asset_printer,
                label_kind='asset',
                copies=asset_copies,
                payload=payload,
            ))

    return jobs, skipped


def build_label_jobs(
    delivery,
    *,
    recipient_printer,
    asset_printer,
    recipient_copies=DEFAULT_RECIPIENT_COPIES,
    asset_copies=DEFAULT_ASSET_COPIES,
    selected_item_ids=None,
):
    """Build the agent job list for a delivery.

    ``selected_item_ids`` (DeliveryItem pks) limits which device lines receive
    asset labels; ``None`` means all lines, an empty list means none.
    """
    jobs, _skipped = _build_jobs_and_skipped(
        delivery,
        recipient_printer=recipient_printer,
        asset_printer=asset_printer,
        recipient_copies=recipient_copies,
        asset_copies=asset_copies,
        selected_item_ids=selected_item_ids,
    )
    return jobs


def get_label_job_data(
    delivery,
    *,
    recipient_printer=None,
    asset_printer=None,
    recipient_copies=DEFAULT_RECIPIENT_COPIES,
    asset_copies=DEFAULT_ASSET_COPIES,
    selected_item_ids=None,
):
    """API-shaped result: ``{'jobs': [...], 'skipped': [...]}``."""
    jobs, skipped = _build_jobs_and_skipped(
        delivery,
        recipient_printer=recipient_printer,
        asset_printer=asset_printer,
        recipient_copies=recipient_copies,
        asset_copies=asset_copies,
        selected_item_ids=selected_item_ids,
    )
    return {'jobs': jobs, 'skipped': skipped}


TEST_BARCODE = 'WAYPOST-TEST'


def build_test_label_job(printer):
    """Build a single test-label job for one printer (the printers page button)."""
    width_mm, height_mm = printer.media_mm
    if height_mm < 20:
        # Small media (40x15): use the compact 3-line asset layout.
        label_kind = 'asset'
        data = {
            'asset_number': TEST_BARCODE,
            'serial_number': printer.name or '',
            'brand': f'{printer.model.upper()} {printer.language.upper()}',
            'model': f'{printer.dpi}dpi {width_mm}x{height_mm}mm',
        }
    else:
        label_kind = 'recipient'
        data = {
            'name': printer.name or '',
            'phone': f'{printer.get_model_display()} / {printer.language.upper()} / {printer.dpi}dpi',
            'address': f'{printer.ip_address}:{printer.port}  {width_mm}x{height_mm}mm {printer.media_material}',
            'delivery_number': TEST_BARCODE,
        }
    payload = render_label_payload(
        language=printer.language,
        label_kind=label_kind,
        media_mm=printer.media_mm,
        dpi=printer.dpi,
        data=data,
        copies=1,
        media_material=printer.media_material,
    )
    return _job_dict(printer, label_kind='test', copies=1, payload=payload)


def build_helpdesk_label_job(printer, *, variant='office', copies=1):
    """Build the batch helpdesk-label job for one printer (one job, ``^PQ`` copies)."""
    phone = HELPDESK_VARIANTS.get(variant)
    if phone is None:
        raise ValueError(f'Unknown helpdesk label variant: {variant!r}')
    copies = clamp_copies(copies, default=1, maximum=HELPDESK_MAX_COPIES)
    data = {
        'title': HELPDESK_TITLE,
        'phone': phone,
        'qr_url': HELPDESK_QR_URL,
    }
    payload = render_label_payload(
        language=printer.language,
        label_kind='helpdesk',
        media_mm=printer.media_mm,
        dpi=printer.dpi,
        data=data,
        copies=copies,
        media_material=printer.media_material,
    )
    return _job_dict(printer, label_kind='helpdesk', copies=copies, payload=payload)
