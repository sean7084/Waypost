"""EPL2 (Eltron Programming Language) label renderers.

Pure functions: plain values in, raw printer ``bytes`` out. No database or
Django access happens in this module.

Target printer: Zebra GT800 203 dpi (``gt800``), which speaks EPL2. EPL2 is a
legacy single-byte command language, so text is written as UTF-8 bytes with the
usual codepage limits for non-Latin (CJK) characters; embedded double quotes and
line breaks are sanitised because EPL2 string arguments are delimited by ``"``.

Commands emitted::

    N                       clear image buffer
    q<width dots>           form width
    Q<height dots>,<gap>    label length and gap in dots
    D<darkness>             print density (optional, from media preset)
    S<speed>                print speed in ips (optional, from media preset)
    A<x>,<y>,0,<font>,<h>,<w>,N,"text"
    B<x>,<y>,0,1,<narrow>,<wide>,<height>,B,"barcode"
    P<copies>               print, with native copy count

``P`` takes the copy count directly (``P1``, ``P2``, ...), so the label block is
emitted once and the printer repeats it.
"""

DOTS_PER_INCH = 25.4
EPL_GAP_MM = 2
# Font 3 is EPL2's 12x20-dot internal bitmap font; h/w arguments are integer
# multipliers of that base size.
EPL_FONT = 3
EPL_FONT_BASE_HEIGHT = 20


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


def sanitize_epl_text(value):
    """EPL2 text is delimited by double quotes; strip anything that breaks it."""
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
    """Font 3 multiplier (1..10) nearest to the requested text height."""
    return max(1, min(10, int(round(float(target_dots) / EPL_FONT_BASE_HEIGHT))))


def _header_lines(width_dots, height_dots, dpi, darkness, speed):
    gap_dots = mm_to_dots(EPL_GAP_MM, dpi)
    lines = ['N', f'q{width_dots}', f'Q{height_dots},{gap_dots}']
    if darkness is not None:
        lines.append(f'D{int(darkness)}')
    if speed is not None:
        lines.append(f'S{int(speed)}')
    return lines


def _text_command(x, y, text, target_height):
    mult = _multiplier_for_height(target_height)
    # EPL2 ``A`` takes 7 numeric params: x,y,rot,font,h-mult,v-mult,reverse.
    return f'A{x},{y},0,{EPL_FONT},{mult},{mult},N,"{sanitize_epl_text(text)}"'


def render_recipient_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the recipient label in EPL2."""
    width_mm, height_mm = parse_media_mm(media_mm)
    width_dots = mm_to_dots(width_mm, dpi)
    height_dots = mm_to_dots(height_mm, dpi)

    margin = max(2, int(round(width_dots * 0.04)))
    usable_width = max(100, width_dots - 2 * margin)

    name_target = max(14, int(round(height_dots * 0.15)))
    phone_target = max(12, int(round(height_dots * 0.11)))
    address_target = max(10, int(round(height_dots * 0.09)))

    addresses = _wrap_text(data.get('address', ''), max(8, int(usable_width / 16)), max_lines=2)

    lines = _header_lines(width_dots, height_dots, dpi, darkness, speed)
    cursor_y = max(4, int(round(height_dots * 0.05)))
    lines.append(_text_command(margin, cursor_y, data.get('name', ''), name_target))
    cursor_y += EPL_FONT_BASE_HEIGHT * _multiplier_for_height(name_target) + max(4, int(round(height_dots * 0.03)))
    lines.append(_text_command(margin, cursor_y, data.get('phone', ''), phone_target))
    cursor_y += EPL_FONT_BASE_HEIGHT * _multiplier_for_height(phone_target) + max(4, int(round(height_dots * 0.03)))
    address_mult = _multiplier_for_height(address_target)
    for line in addresses:
        lines.append(_text_command(margin, cursor_y, line, address_target))
        cursor_y += EPL_FONT_BASE_HEIGHT * address_mult + 2

    gap = max(4, int(round(height_dots * 0.02)))
    barcode_y = cursor_y + gap
    reserve_below = max(14, int(round(height_dots * 0.12)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))
    # EPL2 ``B`` takes 8 numeric params: x,y,rot,type,narrow,wide,height,human.
    lines.append(
        f'B{margin},{barcode_y},0,1,2,4,{barcode_h},B,'
        f'"{sanitize_epl_text(data.get("delivery_number", ""))}"'
    )
    lines.append(f'P{max(1, int(copies))}')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def render_asset_label(*, media_mm, dpi, data, copies=1, darkness=None, speed=None):
    """Render the asset label in EPL2."""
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

    lines = _header_lines(width_dots, height_dots, dpi, darkness, speed)
    cursor_y = max(3, int(round(height_dots * 0.04)))
    lines.append(_text_command(margin, cursor_y, asset_number, number_target))
    cursor_y += EPL_FONT_BASE_HEIGHT * _multiplier_for_height(number_target) + max(2, int(round(height_dots * 0.02)))
    lines.append(_text_command(margin, cursor_y, data.get('serial_number', ''), serial_target))
    cursor_y += EPL_FONT_BASE_HEIGHT * _multiplier_for_height(serial_target) + max(2, int(round(height_dots * 0.02)))
    lines.append(_text_command(margin, cursor_y, brand_model, brand_target))
    cursor_y += EPL_FONT_BASE_HEIGHT * _multiplier_for_height(brand_target)

    gap = max(2, int(round(height_dots * 0.03)))
    barcode_y = cursor_y + gap
    reserve_below = max(14, int(round(height_dots * 0.12)))
    barcode_h = int(round(height_dots * 0.28))
    barcode_h = max(20, min(barcode_h, height_dots - barcode_y - reserve_below))
    barcode_h = min(barcode_h, max(20, height_dots - barcode_y))
    lines.append(
        f'B{margin},{barcode_y},0,1,2,4,{barcode_h},B,'
        f'"{sanitize_epl_text(asset_number)}"'
    )
    lines.append(f'P{max(1, int(copies))}')
    return ('\n'.join(lines) + '\n').encode('utf-8')
