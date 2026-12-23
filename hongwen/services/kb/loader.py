"""KB source-document loading: PDF (PyMuPDF), DOCX (python-docx), PPTX (python-pptx), TXT, with OCR.

Legacy .ppt decks have no native parser: they are converted to PDF with
LibreOffice first and then go through the PDF loader.

Port of helpdesk/backend/app/kb/loader.py. Source files are read with plain
``open()`` from ``HONGWEN_KB_SOURCES_DIR`` (operator-managed, not media). Extracted
images are persisted through private storage (``save_kb_asset_bytes``) rather
than the helpdesk's public ``uploads/kb_assets`` directory.
"""
from __future__ import annotations

import hashlib
import logging
import tempfile
import time
from typing import Any, Dict, List, Literal, Tuple

from hongwen.services.utils.file_store import save_kb_asset_bytes

logger = logging.getLogger(__name__)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def detect_source_type(path: str) -> Literal['pdf', 'docx', 'txt', 'pptx', 'ppt']:
    lower = path.lower()
    if lower.endswith('.pdf'):
        return 'pdf'
    if lower.endswith('.docx') or lower.endswith('.doc'):
        return 'docx'
    if lower.endswith('.pptx'):
        return 'pptx'
    if lower.endswith('.ppt'):
        return 'ppt'
    if lower.endswith('.txt'):
        return 'txt'
    raise ValueError(f'Unsupported knowledge base file type: {path}')


def save_kb_image(img_bytes: bytes, ext: str) -> str:
    """Save a KB-extracted image to private storage; return its relative path."""
    return save_kb_asset_bytes(img_bytes, ext, subdir='kb_assets')


class _DocumentImages:
    """One stored asset + one OCR call per unique image blob, per document.

    PDFs emit one image block per *placement*, so a logo repeated on 129 pages
    used to mean 129 tesseract subprocesses and 129 uuid-named copies of the
    same bytes. Keying on the blob's sha256 collapses both.
    """

    def __init__(self) -> None:
        self._seen: Dict[str, Tuple[str, str]] = {}
        self.unique = 0
        self.duplicates = 0
        self.ocr_seconds = 0.0

    def add(self, img_bytes: bytes, ext: str) -> Tuple[str, str]:
        key = hashlib.sha256(img_bytes).hexdigest()
        cached = self._seen.get(key)
        if cached is not None:
            self.duplicates += 1
            return cached

        # Function-local on purpose: tests patch the attribute on the ocr
        # module, and a module-level binding here would silently stop
        # intercepting (and start running real tesseract in the suite).
        from hongwen.services.utils.ocr import ocr_image_bytes

        img_path = save_kb_image(img_bytes, ext)
        started = time.monotonic()
        # Preserves the original per-image isolation: an OCR fault must leave
        # the saved asset in place and never abort the document.
        try:
            ocr_text = ocr_image_bytes(img_bytes)
        except Exception:
            ocr_text = ''
        self.ocr_seconds += time.monotonic() - started
        self.unique += 1
        result = (img_path, ocr_text)
        self._seen[key] = result
        return result


def load_txt(path: str) -> List[Dict[str, Any]]:
    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
        text = f.read()
    return [{'page_or_section': 'full', 'text': text, 'images': []}]


def load_pdf(path: str) -> List[Dict[str, Any]]:
    """Extract text and embedded images from a PDF, inserting markdown image links."""
    import fitz  # PyMuPDF

    segments: List[Dict[str, Any]] = []
    images = _DocumentImages()

    with fitz.open(path) as doc:
        for page_idx in range(doc.page_count):
            page = doc.load_page(page_idx)

            # Blocks keep some ordering between text and images.
            blocks = page.get_text('dict')['blocks']
            combined_text = ''
            page_images: List[str] = []

            for b in blocks:
                if b['type'] == 0:  # text block
                    for line in b['lines']:
                        for span in line['spans']:
                            combined_text += span['text']
                    combined_text += '\n'
                elif b['type'] == 1:  # image block
                    try:
                        img_path, ocr_text = images.add(b['image'], b['ext'])
                        if img_path not in page_images:
                            page_images.append(img_path)
                        combined_text += f'\n![screenshot]({img_path})\n'

                        # OCR the image as hidden text for searchability (optional).
                        if ocr_text:
                            combined_text += f'\n[OCR: {ocr_text}]\n'
                    except Exception as exc:
                        logger.warning(
                            'KB PDF image extraction failed on page %s: %s', page_idx + 1, exc
                        )

            segments.append({'page_or_section': f'page_{page_idx + 1}', 'text': combined_text, 'images': page_images})

    logger.info(
        'KB loaded %s: %d page(s), %d unique image(s), %d duplicate placement(s), OCR %.1fs',
        path, len(segments), images.unique, images.duplicates, images.ocr_seconds,
    )
    return segments


def load_docx(path: str) -> List[Dict[str, Any]]:
    """Extract paragraph text and images from a DOCX."""
    import docx

    d = docx.Document(path)
    combined_text = ''
    doc_images: List[str] = []
    images = _DocumentImages()

    # python-docx does not easily interleave images and text in order; paragraphs
    # first, then images appended (a simplification carried over from helpdesk).
    for p in d.paragraphs:
        combined_text += p.text + '\n'

    for rel in d.part.rels.values():
        if 'image' not in rel.target_ref:
            continue
        # Per-image isolation: one bad relationship must not abort the rest.
        try:
            img_part = rel.target_part
            ext = img_part.content_type.split('/')[-1]
            img_path, ocr_text = images.add(img_part.blob, ext)
            if img_path not in doc_images:
                doc_images.append(img_path)
            combined_text += f'\n![screenshot]({img_path})\n'

            if ocr_text:
                combined_text += f'\n[OCR: {ocr_text}]\n'
        except Exception as exc:
            logger.warning('KB DOCX image extraction failed for %s: %s', rel.target_ref, exc)

    logger.info(
        'KB loaded %s: %d unique image(s), %d duplicate placement(s), OCR %.1fs',
        path, images.unique, images.duplicates, images.ocr_seconds,
    )
    return [{'page_or_section': 'docx', 'text': combined_text, 'images': doc_images}]


def _iter_pptx_shapes(shapes):
    """Yield leaf shapes, recursing into group shapes."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if getattr(shape, 'shape_type', None) == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_pptx_shapes(shape.shapes)
        else:
            yield shape


def load_pptx(path: str) -> List[Dict[str, Any]]:
    """Extract slide text, tables and pictures from a PPTX (speaker notes excluded)."""
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    prs = Presentation(path)
    segments: List[Dict[str, Any]] = []
    images = _DocumentImages()

    for slide_idx, slide in enumerate(prs.slides):
        combined_text = ''
        slide_images: List[str] = []

        for shape in _iter_pptx_shapes(slide.shapes):
            # Per-shape isolation: one bad shape must not abort the slide/document.
            try:
                if getattr(shape, 'has_text_frame', False):
                    for paragraph in shape.text_frame.paragraphs:
                        combined_text += paragraph.text + '\n'
                if getattr(shape, 'has_table', False):
                    for row in shape.table.rows:
                        for cell in row.cells:
                            combined_text += cell.text + '\n'
                if getattr(shape, 'shape_type', None) == MSO_SHAPE_TYPE.PICTURE:
                    img = shape.image
                    img_path, ocr_text = images.add(img.blob, img.ext)
                    if img_path not in slide_images:
                        slide_images.append(img_path)
                    combined_text += f'\n![screenshot]({img_path})\n'

                    if ocr_text:
                        combined_text += f'\n[OCR: {ocr_text}]\n'
            except Exception as exc:
                logger.warning(
                    'KB PPTX shape extraction failed on slide %s: %s', slide_idx + 1, exc
                )

        segments.append({'page_or_section': f'slide_{slide_idx + 1}', 'text': combined_text, 'images': slide_images})

    logger.info(
        'KB loaded %s: %d slide(s), %d unique image(s), %d duplicate placement(s), OCR %.1fs',
        path, len(segments), images.unique, images.duplicates, images.ocr_seconds,
    )
    return segments


def _load_ppt_via_libreoffice(path: str) -> List[Dict[str, Any]]:
    """Convert a legacy .ppt deck to PDF in a temp dir, then reuse the PDF loader."""
    from utils.generated_documents import convert_office_to_pdf

    with tempfile.TemporaryDirectory(prefix='kb-ppt-') as tmpdir:
        converted = convert_office_to_pdf(path, tmpdir)
        if not converted:
            raise ValueError(
                'Legacy .ppt files need LibreOffice Impress to convert; '
                'conversion failed or LibreOffice is unavailable'
            )
        return load_pdf(converted)


def load_knowledge_base_document(path: str) -> Tuple[str, List[Dict[str, Any]]]:
    """Return (content_hash, segments); segments carry page_or_section/text/images."""
    source_type = detect_source_type(path)
    file_hash = sha256_file(path)

    if source_type == 'txt':
        segments = load_txt(path)
    elif source_type == 'pdf':
        segments = load_pdf(path)
    elif source_type == 'docx':
        segments = load_docx(path)
    elif source_type == 'pptx':
        segments = load_pptx(path)
    elif source_type == 'ppt':
        segments = _load_ppt_via_libreoffice(path)
    else:
        raise ValueError('unreachable')

    return file_hash, segments
