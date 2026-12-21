"""TSPL/TSPL2 label renderers for the TSC T-300A (300 dpi).

Pure functions: plain values in, raw printer ``bytes`` out. No database or
Django access happens in this module.

Commands emitted::

    SIZE <w> mm,<h> mm
    GAP 2 mm,0
    SPEED <speed>            (optional, from media preset)
    DENSITY <darkness>       (optional, from media preset)
    CLS
    TEXT x,y,"font",rotation,x-mult,y-mult,"text"
    BARCODE x,y,"128",height,human_readable,rotation,narrow,wide,"data"
    PRINT <copies>,1

``PRINT <copies>,1`` repeats the label natively, so the label block is emitted
once. Coordinates are printer dots (300 dpi); the built-in scalable Simplified
Chinese font ``TSS24.BF2`` has a 24x24-dot base size, scaled by x/y multipliers.
"""

DOTS_PER_INCH = 25.4
TSPL_GAP_MM = 2
TSPL_FONT = 'TSS24.BF2'
TSPL_FONT_BASE_HEIGHT = 24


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


def sanitize_tspl_text(value):
    """TSPL string arguments are double quoted; strip anything that breaks them."""
    text = str(value if value is not None else '')
    text = text.replace('\r', ' ').replace('\n', ' ')
    return text.replace('"', "'")


def _wrap_text(value, max_chars, max_lines=2):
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


def _multiplier_for_height(target_dots):
    """Font multiplier (1..10) nearest to the requested text height."""
    return max(1, min(10, int(round(float(target_dots) / TSPL_FONT_BASE_HEIGHT))))


def _format_mm(value):
    return f'{float(value):g}'


def _header_lines(width_mm, height_mm, darkness, speed):
    lines = [
        f'SIZE {_format_mm(width_mm)} mm,{_format_mm(height_mm)} mm',
        f'GAP {TSPL_GAP_MM} mm,0',
    ]
    if speed is not None:
        lines.append(f'SPEED {int(speed)}')
    if darkness is not None:
        lines.append(f'DENSITY {int(darkness)}')
    lines.append('CLS')
    return lines


def _text_command(x, y, text, target_height):
    mult = _multiplier_for_height(target_height)
    return (
        f'TEXT {x},{y},"{TSPL_FONT}",0,{mult},{mult},'
        f'"{sanitize_tspl_text(text)}"'
    )


def render_recipient_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the recipient label in TSPL."""
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    margin = max(2, int(round(width_dots * 0.04)))
    usable_width = max(100, width_dots - 2 * margin)

    name_target = max(14, int(round(height_dots * 0.15)))
    phone_target = max(12, int(round(height_dots * 0.11)))
    address_target = max(10, int(round(height_dots * 0.09)))

    addresses = _wrap_text(data.get('address', ''), max(8, int(usable_width / 14)), max_lines=2)

    lines = _header_lines(width_mm, height_mm, darkness, speed)
    cursor_y = max(4, int(round(height_dots * 0.05)))
    lines.append(_text_command(margin, cursor_y, data.get('name', ''), name_target))
    cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(name_target) + max(4, int(round(height_dots * 0.03)))
    lines.append(_text_command(margin, cursor_y, data.get('phone', ''), phone_target))
    cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(phone_target) + max(4, int(round(height_dots * 0.03)))
    for line in addresses:
        lines.append(_text_command(margin, cursor_y, line, address_target))
        cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(address_target) + 2

    gap = max(4, int(round(height_dots * 0.02)))
    barcode_y = cursor_y + gap
    reserve_below = max(16, int(round(height_dots * 0.10)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))
    lines.append(
        f'BARCODE {margin},{barcode_y},"128",{barcode_h},1,0,2,4,'
        f'"{sanitize_tspl_text(data.get("delivery_number", ""))}"'
    )
    lines.append(f'PRINT {max(1, int(copies))},1')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def render_asset_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the asset label in TSPL."""
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    margin = max(2, int(round(width_dots * 0.04)))
    asset_number = str(data.get('asset_number') or '')
    brand_model = ' '.join(
        part for part in (str(data.get('brand') or ''), str(data.get('model') or '')) if part
    )

    number_target = max(14, int(round(height_dots * 0.14)))
    serial_target = max(12, int(round(height_dots * 0.10)))
    brand_target = max(10, int(round(height_dots * 0.085)))

    lines = _header_lines(width_mm, height_mm, darkness, speed)
    cursor_y = max(3, int(round(height_dots * 0.04)))
    lines.append(_text_command(margin, cursor_y, asset_number, number_target))
    cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(number_target) + max(2, int(round(height_dots * 0.02)))
    lines.append(_text_command(margin, cursor_y, data.get('serial_number', ''), serial_target))
    cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(serial_target) + max(2, int(round(height_dots * 0.02)))
    lines.append(_text_command(margin, cursor_y, brand_model, brand_target))
    cursor_y += TSPL_FONT_BASE_HEIGHT * _multiplier_for_height(brand_target)

    gap = max(2, int(round(height_dots * 0.03)))
    barcode_y = cursor_y + gap
    reserve_below = max(16, int(round(height_dots * 0.10)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))
    lines.append(
        f'BARCODE {margin},{barcode_y},"128",{barcode_h},1,0,2,4,'
        f'"{sanitize_tspl_text(asset_number)}"'
    )
    lines.append(f'PRINT {max(1, int(copies))},1')
    return ('\n'.join(lines) + '\n').encode('utf-8')
