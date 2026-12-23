"""Optional OCR for KB-embedded images (PDF/DOCX ingestion).

Direct port of helpdesk/backend/app/utils/ocr.py. Requires the system
``tesseract`` binary plus ``pytesseract`` + ``Pillow``; when any is missing the
helper returns an empty string so ingestion never fails on OCR.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Tesseract's default is ``eng``, which is both slow and near-useless on the
# Chinese screenshots that dominate the operator manuals. The image carries
# tesseract-ocr-chi-sim for the same reason.
OCR_LANGUAGES = 'chi_sim+eng'
# Per-image backstop, not a document budget: tesseract cost grows with pixels,
# and one pathological page once ran for minutes.
OCR_TIMEOUT_SECONDS = 60
OCR_MAX_EDGE_PIXELS = 2000
OCR_MIN_EDGE_PIXELS = 32


def ocr_image_bytes(image_bytes: bytes, *, lang: str = OCR_LANGUAGES,
                    timeout: int = OCR_TIMEOUT_SECONDS) -> str:
    try:
        import io

        import pytesseract
        from PIL import Image

        img = Image.open(io.BytesIO(image_bytes))
        img.load()
        width, height = img.size
        if width < OCR_MIN_EDGE_PIXELS or height < OCR_MIN_EDGE_PIXELS:
            # Icons and bullets carry no searchable text; skipping them avoids
            # a tesseract subprocess per glyph.
            return ''
        if max(width, height) > OCR_MAX_EDGE_PIXELS:
            # Shrink-only and aspect-preserving; OCR cost scales with pixels.
            img.thumbnail((OCR_MAX_EDGE_PIXELS, OCR_MAX_EDGE_PIXELS), Image.Resampling.LANCZOS)
        # Tesseract performs better on grayscale.
        img = img.convert('L')
        text = pytesseract.image_to_string(img, lang=lang, timeout=timeout)
        return text.strip()
    except Exception as exc:
        # OCR is optional; failure must not stop ingestion. One line per failure:
        # a traceback per image would bury the log on image-heavy manuals.
        logger.warning('KB OCR failed (%s): %s', type(exc).__name__, exc)
        return ''
