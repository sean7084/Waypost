"""Server-side recompression of imported original photos to the Waypost budget.

The miniprogram compresses at capture (long-edge 1920 / JPEG q80 --
``miniprogram/utils/image.js``), but a one-time bulk import brings in raw camera
photos (~2 MB) that never pass through that client. This module applies the SAME
target server-side so imported media is indistinguishable from captured media in
size and legibility. The Pillow recipe is shared with thumbnail rendering:
``thumbnails.render_thumbnail_bytes`` delegates here, so there is exactly one
EXIF/alpha/resize/encode path in the app.

HEIC is intentionally not handled: Pillow 12 cannot decode it and ``pillow-heif`` is
not a dependency (13 HEIC files exist in the whole Kering tree; the import skips and
reports them for one-time manual conversion). Callers pass only decodable formats.
"""
import io

from PIL import Image, ImageFile, ImageOps

# Some archived Kering photos are truncated by a few trailing bytes (the JPEG
# footer is missing). PIL raises on these by default; salvaging the decodable
# majority is better than dropping the whole device photo, and the loss is
# imperceptible after the 1920 recompress.
ImageFile.LOAD_TRUNCATED_IMAGES = True

# Must match the client capture constants in miniprogram/utils/image.js (14-15); a
# hygiene test asserts this so the two never drift.
ORIGINAL_LONG_EDGE = 1920
ORIGINAL_QUALITY = 80


def normalize_and_encode(f, long_edge, quality):
    """Open file-like ``f``, EXIF-orient, flatten alpha on white, shrink to
    ``long_edge``, re-encode as JPEG. Returns bytes.

    Raises on undecodable input -- callers decide the policy (thumbnail rendering
    catches; the import reports and skips). ``thumbnail()`` is shrink-only and
    preserves aspect, so small originals are only quality-recompressed, never
    enlarged.
    """
    with Image.open(f) as image:
        image = ImageOps.exif_transpose(image)
        if image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info):
            # JPEG has no alpha; compositing onto white beats PIL's black drop.
            flattened = Image.new('RGB', image.size, (255, 255, 255))
            rgba = image.convert('RGBA')
            flattened.paste(rgba, mask=rgba.getchannel('A'))
            image = flattened
        elif image.mode != 'RGB':
            image = image.convert('RGB')
        image.thumbnail((long_edge, long_edge))
        buffer = io.BytesIO()
        image.save(buffer, format='JPEG', quality=quality, optimize=True)
    return buffer.getvalue()


def compress_original_bytes(f):
    """Recompress an original to the 1920 / q80 import target; returns JPEG bytes."""
    return normalize_and_encode(f, ORIGINAL_LONG_EDGE, ORIGINAL_QUALITY)
