"""ZPL (Zebra Programming Language) label renderers.

Pure functions: inputs are plain values (media size in mm, dpi, a data dict and
copy count) and the output is the raw ``bytes`` stream written to the printer's
TCP port 9100. No database or Django access happens in this module.

Target printer: Zebra ZD421 203 dpi (``zd421_203``), recipient label 70x30 mm
and asset label 40x15 mm.
"""

DOTS_PER_INCH = 25.4


def mm_to_dots(mm, dpi):
    """Convert a millimetre length to printer dots at ``dpi``."""
    return int(round(float(mm) / DOTS_PER_INCH * float(dpi)))


def parse_media_mm(media_mm):
    """Accept ``(width_mm, height_mm)`` or a ``'<w>x<h>'`` string."""
    if isinstance(media_mm, str):
        width, _sep, height = media_mm.lower().partition('x')
        return float(width), float(height)
    width, height = media_mm
    return float(width), float(height)


def escape_zpl(value):
    """Escape ZPL control characters in ``^FD`` field data.

    ``^`` (command prefix) and ``~`` (control prefix) are prefixed with the
    backslash escape, and a literal backslash is doubled first so input like
    ``\\^`` cannot accidentally form an escape sequence. CR/LF are flattened to
    spaces because a line break would terminate the field early.
    """
    text = str(value if value is not None else '')
    text = text.replace('\r', ' ').replace('\n', ' ')
    text = text.replace('\\', '\\\\')
    text = text.replace('^', '\\^')
    text = text.replace('~', '\\~')
    return text


def _wrap_text(value, max_chars, max_lines=2):
    """Greedy wrap of ``value`` into at most ``max_lines`` lines."""
    text = ' '.join(str(value or '').split())
    if not text:
        return ['']
    lines = []
    remaining = text
    while remaining and len(lines) < max_lines:
        if len(remaining) <= max_chars:
            lines.append(remaining)
            remaining = ''
            break
        cut = remaining.rfind(' ', 0, max_chars + 1)
        if cut <= 0:
            cut = max_chars
        lines.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    return lines or ['']


def _header_lines(width_dots, height_dots, darkness, speed):
    lines = ['^XA', f'^PW{width_dots}', f'^LL{height_dots}', '^CI28']
    # Darkness (print heat) and speed come from the media preset in labels.py:
    # silver polyester needs more heat and a slower feed than plain paper.
    if darkness is not None:
        lines.append(f'^MD{int(darkness)}')
    if speed is not None:
        lines.append(f'^PR{int(speed)}')
    return lines


def _barcode_module_width(width_dots):
    """Pick a Code128 module width that fits the label width."""
    return 2 if width_dots >= 400 else 1


def render_recipient_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the 70x30 mm recipient label (name, phone, address, barcode)."""
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    margin = max(2, int(round(width_dots * 0.04)))
    usable_width = max(100, width_dots - 2 * margin)

    name = escape_zpl(data.get('name', ''))
    phone = escape_zpl(data.get('phone', ''))
    delivery_number = escape_zpl(data.get('delivery_number', ''))

    name_h = max(16, int(round(height_dots * 0.15)))
    name_y = max(4, int(round(height_dots * 0.05)))
    phone_h = max(12, int(round(height_dots * 0.11)))
    phone_y = name_y + name_h + max(4, int(round(height_dots * 0.04)))
    address_h = max(10, int(round(height_dots * 0.09)))
    address_y = phone_y + phone_h + max(4, int(round(height_dots * 0.04)))
    line_step = address_h + max(2, int(round(height_dots * 0.02)))

    # ZPL font A0 glyph width is roughly 0.6 * height dots.
    address_chars = max(8, int(usable_width / max(1.0, address_h * 0.6)))
    address_lines = _wrap_text(data.get('address', ''), address_chars, max_lines=2)
    address_bottom = address_y + (len(address_lines) - 1) * line_step + address_h

    gap = max(4, int(round(height_dots * 0.02)))
    barcode_y = address_bottom + gap
    reserve_below = max(14, int(round(height_dots * 0.14)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))

    lines = _header_lines(width_dots, height_dots, darkness, speed)
    lines.append(f'^FO{margin},{name_y}^A0N,{name_h},{name_h}^FD{name}^FS')
    lines.append(f'^FO{margin},{phone_y}^A0N,{phone_h},{phone_h}^FD{phone}^FS')
    for index, line in enumerate(address_lines):
        lines.append(
            f'^FO{margin},{address_y + index * line_step}'
            f'^A0N,{address_h},{address_h}^FD{escape_zpl(line)}^FS'
        )
    module = _barcode_module_width(width_dots)
    lines.append(
        f'^FO{margin},{barcode_y}^BY{module},2,{barcode_h}'
        f'^BCN,{barcode_h},Y,N,N^FD{delivery_number}^FS'
    )
    # ZPL prints copies natively: ^PQ<quantity>,<pause>,<replicates>,<override>.
    lines.append(f'^PQ{max(1, int(copies))},0,0,N')
    lines.append('^XZ')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def render_asset_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the 40x15 mm asset label (asset number, serial, brand/model, barcode)."""
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    margin = max(2, int(round(width_dots * 0.04)))

    asset_number_raw = data.get('asset_number', '')
    asset_number = escape_zpl(asset_number_raw)
    serial = escape_zpl(data.get('serial_number', ''))
    brand = escape_zpl(data.get('brand', ''))
    model = escape_zpl(data.get('model', ''))
    brand_model = escape_zpl(' '.join(part for part in (str(data.get('brand') or ''), str(data.get('model') or '')) if part))

    number_h = max(14, int(round(height_dots * 0.14)))
    number_y = max(3, int(round(height_dots * 0.04)))
    serial_h = max(12, int(round(height_dots * 0.10)))
    serial_y = number_y + number_h + max(2, int(round(height_dots * 0.02)))
    brand_h = max(10, int(round(height_dots * 0.085)))
    brand_y = serial_y + serial_h + max(2, int(round(height_dots * 0.02)))
    brand_bottom = brand_y + brand_h

    gap = max(2, int(round(height_dots * 0.03)))
    barcode_y = brand_bottom + gap
    reserve_below = max(14, int(round(height_dots * 0.14)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))

    lines = _header_lines(width_dots, height_dots, darkness, speed)
    lines.append(f'^FO{margin},{number_y}^A0N,{number_h},{number_h}^FD{asset_number}^FS')
    lines.append(f'^FO{margin},{serial_y}^A0N,{serial_h},{serial_h}^FD{serial}^FS')
    lines.append(f'^FO{margin},{brand_y}^A0N,{brand_h},{brand_h}^FD{brand_model}^FS')
    module = _barcode_module_width(width_dots)
    lines.append(
        f'^FO{margin},{barcode_y}^BY{module},2,{barcode_h}'
        f'^BCN,{barcode_h},Y,N,N^FD{asset_number}^FS'
    )
    lines.append(f'^PQ{max(1, int(copies))},0,0,N')
    lines.append('^XZ')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def render_helpdesk_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the 70x15 mm IT Helpdesk label: black panel with reversed text + QR.

    Left ~77% is a solid black box carrying two white (``^FR`` reversed) lines
    "Kering Technologies" / "IT Helpdesk: <phone>"; the right ~23% is a native
    ``^BQ`` QR code on the white stock. The large black area is why the caller
    passes a slow speed/darkness preset (see ``HELPDESK_PRESET`` in labels.py).
    """
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    black_w = int(round(width_dots * 0.77))

    title = escape_zpl(data.get('title', 'Kering Technologies'))
    phone = escape_zpl(data.get('phone', ''))
    subtitle = escape_zpl(f'IT Helpdesk: {phone}')
    qr_url = escape_zpl(data.get('qr_url', ''))

    text_h = max(12, int(round(height_dots * 0.26)))
    text_x = max(6, int(round(black_w * 0.06)))
    title_y = max(4, int(round(height_dots * 0.14)))
    subtitle_y = max(title_y + text_h + 4, int(round(height_dots * 0.55)))

    lines = _header_lines(width_dots, height_dots, darkness, speed)
    # Solid black panel: thickness equal to the height fills the box.
    lines.append(f'^FO0,0^GB{black_w},{height_dots},{height_dots},B^FS')
    # ^FR reverses the field so the glyphs print white over the black panel.
    lines.append(f'^FO{text_x},{title_y}^A0N,{text_h},{text_h}^FR^FD{title}^FS')
    lines.append(f'^FO{text_x},{subtitle_y}^A0N,{text_h},{text_h}^FR^FD{subtitle}^FS')

    qr_region = max(1, width_dots - black_w)
    mag = max(2, height_dots // 40)
    qr_x = black_w + max(4, int(round(qr_region * 0.08)))
    qr_y = max(2, int(round(height_dots * 0.06)))
    lines.append(f'^FO{qr_x},{qr_y}^BQN,2,{mag}^FDQA,{qr_url}^FS')

    lines.append(f'^PQ{max(1, int(copies))},0,0,N')
    lines.append('^XZ')
    return ('\n'.join(lines) + '\n').encode('utf-8')
