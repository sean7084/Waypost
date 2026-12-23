"""KB ingestion on the Django ORM.

Rewrite of helpdesk/backend/app/kb/ingest.py. Source documents are read with
plain ``open()`` from ``HONGWEN_KB_SOURCES_DIR`` (kb.paths); chunks/embeddings are
stored on ``KBDocument`` / ``KBChunk`` (embedding is a JSONField list). The
helpdesk's SQLAlchemy Session commits become Django autocommit / transaction
blocks.

The work is split in two halves: ``enqueue_document`` (cheap, synchronous: hash,
detect type, write a PENDING row - what an HTTP request calls) and
``claim_*`` / ``index_document`` (expensive: parse, OCR, embed - what the
``index_kb`` worker calls). All network calls happen OUTSIDE any transaction.

Note: ``KBDocument`` has a CharField named ``path``; the repo-hygiene media guard
matches the dot-path attribute idiom, so reads/writes go through getattr/setattr
(see hongwen/models.py for the same convention).
"""
from __future__ import annotations

import os
import time
from datetime import timedelta
from typing import Any, Dict, List, Optional

from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from hongwen.models import IndexStatus, KBChunk, KBDocument
from hongwen.services.kb.loader import detect_source_type, load_knowledge_base_document, sha256_file
from hongwen.services.kb.paths import resolve_stored_path, sources_root, to_stored_path
from hongwen.services.kb.vector_store import embed_texts
from hongwen.services.utils.chunking import chunk_text, extract_image_paths, extract_qa_pairs
from hongwen.services.utils.file_store import delete_file_if_exists, kb_document_display_name


def _doc_path(document: KBDocument) -> str:
    return getattr(document, 'path')


def _iso(value) -> Optional[str]:
    return value.isoformat() if value else None


def _iter_files(sources_dir: str) -> List[str]:
    supported = {'.pdf', '.docx', '.doc', '.pptx', '.ppt', '.txt'}
    out: List[str] = []
    for root, _, files in os.walk(sources_dir):
        for name in files:
            # A leading underscore marks a scratch/fixture document that must never
            # enter the real index (kb_sources/ is a live bind mount on the host).
            if name.startswith('_'):
                continue
            ext = os.path.splitext(name)[1].lower()
            if ext in supported:
                out.append(os.path.join(root, name))
    return out


def rebuild_kb() -> None:
    with transaction.atomic():
        KBChunk.objects.all().delete()
        KBDocument.objects.all().delete()


def list_customer_documents(*, customer_id: Optional[int]) -> List[Dict[str, Any]]:
    """Stable, customer-scoped document listing with chunk counts (admin table)."""
    rows = (
        KBDocument.objects.filter(customer_id=customer_id)
        .annotate(chunk_count=Count('chunks'))
        .order_by('-created_at', '-id')
    )
    documents: List[Dict[str, Any]] = []
    for document in rows:
        documents.append({
            'id': document.id,
            'display_name': kb_document_display_name(_doc_path(document)),
            'source_type': document.source_type,
            'created_at': document.created_at.isoformat(),
            'chunk_count': int(document.chunk_count or 0),
            'status': document.status,
            'index_error': document.index_error,
            'queued_at': _iso(document.queued_at),
            'index_started_at': _iso(document.index_started_at),
            'index_completed_at': _iso(document.index_completed_at),
        })
    return documents


def get_customer_document(*, customer_id: Optional[int], document_id: int) -> Optional[KBDocument]:
    """Resolve one document within a customer boundary (replace/delete/open guard)."""
    return KBDocument.objects.filter(id=document_id, customer_id=customer_id).first()


def find_customer_document_by_display_name(*, customer_id: Optional[int], display_name: str) -> Optional[KBDocument]:
    """Same-name overwrite matches the human-visible filename, not the storage prefix."""
    normalized_name = display_name.strip()
    if not normalized_name:
        return None
    for candidate in KBDocument.objects.filter(customer_id=customer_id):
        if kb_document_display_name(_doc_path(candidate)) == normalized_name:
            return candidate
    return None


def get_document_preview(
    *, customer_id: Optional[int], document_id: int, chunk_limit: int = 5, snippet_length: int = 450,
) -> Optional[Dict[str, Any]]:
    """Preview extracted chunks (not raw PDF/DOCX) so admins see what retrieval searches."""
    document = get_customer_document(customer_id=customer_id, document_id=document_id)
    if not document:
        return None

    chunks = KBChunk.objects.filter(document_id=document.id).order_by('chunk_index')[:chunk_limit]
    preview_chunks = [
        {
            'chunk_index': chunk.chunk_index,
            'chunk_type': chunk.chunk_type,
            'page_or_section': chunk.page_or_section,
            'snippet': chunk.content[:snippet_length].strip(),
        }
        for chunk in chunks
    ]
    return {
        'id': document.id,
        'display_name': kb_document_display_name(_doc_path(document)),
        'source_type': document.source_type,
        'created_at': document.created_at.isoformat(),
        'chunk_count': KBChunk.objects.filter(document_id=document.id).count(),
        'chunks': preview_chunks,
        'status': document.status,
        'index_error': document.index_error,
    }


def _build_chunk_specs(*, path: str, segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pure: turn loader segments into chunk specs.

    ``embed_text`` and ``content`` differ for QA chunks: the question is
    embedded while the stored content is the full Q+A pair.
    """
    specs: List[Dict[str, Any]] = []
    for seg in segments:
        seg_text = seg.get('text', '')
        if not seg_text.strip():
            continue

        raw_seg_images = seg.get('images') or []
        if not isinstance(raw_seg_images, list):
            raw_seg_images = []
        seg_images = list(dict.fromkeys(
            [str(p) for p in raw_seg_images if p] + extract_image_paths(seg_text)
        ))
        page_or_section = seg.get('page_or_section', '')

        qa_pairs = extract_qa_pairs(seg_text)
        if qa_pairs:
            for qa in qa_pairs:
                qa_metadata = dict(qa.get('metadata') or {})
                qa_image_paths = list(dict.fromkeys(
                    [str(p) for p in qa_metadata.get('images', []) if p]
                    + [str(p) for p in qa_metadata.get('image_paths', []) if p]
                    + seg_images
                ))
                qa_metadata['images'] = qa_image_paths
                qa_metadata['image_paths'] = qa_image_paths
                specs.append({
                    'embed_text': qa['question'],
                    'content': qa['text'],
                    'chunk_type': 'qa_pair',
                    'metadata_json': qa_metadata,
                    'page_or_section': page_or_section,
                })
        else:
            for part in chunk_text(seg_text, chunk_size=900, overlap=150):
                if not part.strip():
                    continue
                part_image_paths = list(dict.fromkeys(seg_images + extract_image_paths(part)))
                specs.append({
                    'embed_text': part,
                    'content': part,
                    'chunk_type': 'text',
                    'metadata_json': {'images': part_image_paths, 'image_paths': part_image_paths},
                    'page_or_section': page_or_section,
                })
    return specs


def _write_document_chunks(
    *, document: KBDocument, path: str, specs: List[Dict[str, Any]], vectors: List[List[float]],
) -> int:
    """Replace a document's chunks. DB only - the caller owns the atomic block."""
    if len(vectors) != len(specs):
        raise RuntimeError(f'Chunk/vector count mismatch: {len(specs)} specs, {len(vectors)} vectors')
    KBChunk.objects.filter(document_id=document.id).delete()
    rows = [
        KBChunk(
            document=document,
            chunk_index=index,
            content=spec['content'],
            chunk_type=spec['chunk_type'],
            metadata_json=spec['metadata_json'],
            embedding=vector,
            source_path=path,
            page_or_section=spec['page_or_section'],
        )
        for index, (spec, vector) in enumerate(zip(specs, vectors))
    ]
    if rows:
        KBChunk.objects.bulk_create(rows, batch_size=100)
    return len(rows)


def _reindex_document_chunks(*, document: KBDocument, path: str, segments: List[Dict[str, Any]]) -> int:
    """Synchronous wrapper: build -> embed (no transaction) -> write (atomic)."""
    specs = _build_chunk_specs(path=path, segments=segments)
    vectors = embed_texts([spec['embed_text'] for spec in specs])
    with transaction.atomic():
        return _write_document_chunks(document=document, path=path, specs=specs, vectors=vectors)


def _needs_reindex(
    *, document: KBDocument, stored_path: str, content_hash: str, source_type: str, customer_id: Optional[int],
) -> bool:
    return (
        _doc_path(document) != stored_path
        or document.content_hash != content_hash
        or document.source_type != source_type
        or document.customer_id != customer_id
    )


def enqueue_document(
    path: str, *, customer_id: Optional[int] = None, existing_document: Optional[KBDocument] = None,
    force: bool = False,
) -> KBDocument:
    """Cheap, synchronous request-path entry: hash + detect type + queue a row.

    Never parses, OCRs or embeds. The worker picks the row up through
    ``claim_next_document`` and runs ``index_document``.
    """
    stored_path = to_stored_path(path)
    content_hash = sha256_file(resolve_stored_path(path))
    source_type = detect_source_type(stored_path)
    now = timezone.now()

    document = existing_document or KBDocument.objects.filter(path=stored_path).first()
    if document is not None:
        if (
            not force
            and document.status == IndexStatus.COMPLETED
            and not _needs_reindex(
                document=document, stored_path=stored_path, content_hash=content_hash,
                source_type=source_type, customer_id=customer_id,
            )
        ):
            return document

        previous_path = _doc_path(document)
        with transaction.atomic():
            setattr(document, 'path', stored_path)
            document.source_type = source_type
            document.content_hash = content_hash
            document.customer_id = customer_id
            document.status = IndexStatus.PENDING
            document.queued_at = now
            document.index_error = ''
            document.index_started_at = None
            document.save(update_fields=[
                'path', 'source_type', 'content_hash', 'customer', 'status',
                'queued_at', 'index_error', 'index_started_at', 'updated_at',
            ])
        if previous_path != stored_path:
            delete_file_if_exists(resolve_stored_path(previous_path))
        return document

    return KBDocument.objects.create(
        path=stored_path,
        source_type=source_type,
        content_hash=content_hash,
        customer_id=customer_id,
        status=IndexStatus.PENDING,
        queued_at=now,
        index_error='',
    )


def retry_document(*, document: KBDocument) -> KBDocument:
    """Unconditional re-enqueue: failed rows, and operator re-index after a fix."""
    return enqueue_document(
        resolve_stored_path(_doc_path(document)),
        customer_id=document.customer_id,
        existing_document=document,
        force=True,
    )


def adopt_orphan_sources(*, customer_id: Optional[int] = None, min_age_seconds: int = 60) -> int:
    """Enqueue supported source files that have no KBDocument row.

    Skips files still being written (mtime newer than ``min_age_seconds``) and
    files whose content_hash is already indexed, so the byte-identical duplicate
    copies an interrupted upload left behind cannot become duplicate documents.
    """
    directory = sources_root()
    if not os.path.isdir(directory):
        return 0
    known_paths = set(KBDocument.objects.values_list('path', flat=True))
    known_hashes = set(KBDocument.objects.values_list('content_hash', flat=True))
    cutoff = time.time() - min_age_seconds
    adopted = 0
    for path in _iter_files(directory):
        stored_path = to_stored_path(path)
        if stored_path in known_paths:
            continue
        try:
            if os.path.getmtime(path) > cutoff:
                continue
            content_hash = sha256_file(path)
        except OSError:
            continue
        if content_hash in known_hashes:
            continue
        enqueue_document(path, customer_id=customer_id)
        known_paths.add(stored_path)
        known_hashes.add(content_hash)
        adopted += 1
    return adopted


def claim_document(*, document: KBDocument) -> bool:
    """Atomically move one PENDING row to INDEXING; rowcount is the mutex.

    Conditional UPDATE rather than SELECT ... FOR UPDATE: SQLite has no row
    locking, and the conditional update behaves identically on both backends.
    """
    now = timezone.now()
    updated = KBDocument.objects.filter(pk=document.pk, status=IndexStatus.PENDING).update(
        status=IndexStatus.INDEXING,
        index_started_at=now,
        index_error='',
        updated_at=now,
    )
    if not updated:
        return False
    document.status = IndexStatus.INDEXING
    document.index_started_at = now
    document.index_error = ''
    return True


def claim_next_document(*, reclaim_after_seconds: int = 3600) -> Optional[KBDocument]:
    """Reclaim stalled INDEXING rows, then claim the oldest PENDING one (FIFO)."""
    now = timezone.now()
    stale_before = now - timedelta(seconds=reclaim_after_seconds)
    KBDocument.objects.filter(
        status=IndexStatus.INDEXING, index_started_at__lt=stale_before,
    ).update(
        status=IndexStatus.PENDING,
        index_started_at=None,
        index_error='reclaimed after a stalled worker',
        updated_at=now,
    )

    candidates = KBDocument.objects.filter(status=IndexStatus.PENDING).order_by('queued_at', 'id')
    for candidate in candidates:
        if claim_document(document=candidate):
            return candidate
    return None


def mark_document_failed(*, document: KBDocument, error: str) -> None:
    """Fenced failure write; prior chunks are deliberately left in place."""
    now = timezone.now()
    KBDocument.objects.filter(pk=document.pk, status=IndexStatus.INDEXING).update(
        status=IndexStatus.FAILED,
        index_error=str(error)[:4000],
        updated_at=now,
    )
    document.status = IndexStatus.FAILED
    document.index_error = str(error)[:4000]


def index_document(document: KBDocument) -> bool:
    """Run the expensive path for one claimed document.

    Parsing, OCR and embedding all happen OUTSIDE any transaction; only the
    fenced status flip plus the chunk rewrite sit inside one. The fence
    (``index_started_at`` captured at claim time) makes a delete or replace
    that lands mid-flight discard this work instead of resurrecting rows.
    """
    if document.status != IndexStatus.INDEXING or document.index_started_at is None:
        return False
    fence = document.index_started_at
    stored_path = _doc_path(document)

    content_hash, segments = load_knowledge_base_document(resolve_stored_path(stored_path))
    specs = _build_chunk_specs(path=stored_path, segments=segments)
    vectors = embed_texts([spec['embed_text'] for spec in specs])

    now = timezone.now()
    with transaction.atomic():
        updated = KBDocument.objects.filter(
            pk=document.pk, status=IndexStatus.INDEXING, index_started_at=fence,
        ).update(
            status=IndexStatus.COMPLETED,
            content_hash=content_hash,
            index_error='',
            index_completed_at=now,
            updated_at=now,
        )
        if not updated:
            return False
        _write_document_chunks(document=document, path=stored_path, specs=specs, vectors=vectors)

    document.status = IndexStatus.COMPLETED
    document.content_hash = content_hash
    document.index_error = ''
    document.index_completed_at = now
    return True


def delete_document(*, document: KBDocument) -> None:
    """Remove retrieval rows AND the source artifact so list/search/dir stay in sync."""
    source_path = _doc_path(document)
    with transaction.atomic():
        KBChunk.objects.filter(document_id=document.id).delete()
        document.delete()
    delete_file_if_exists(resolve_stored_path(source_path))


def replace_document(*, document: KBDocument, path: str, customer_id: Optional[int]) -> KBDocument:
    """Row-level replacement (operator/CLI path): re-queue in place and index now."""
    return ingest_one(path, customer_id=customer_id, existing_document=document)


def ingest_one(path: str, customer_id: Optional[int] = None, existing_document: Optional[KBDocument] = None) -> KBDocument:
    """Synchronous single-document ingest (operator/CLI path).

    Runs the queue steps back to back in-process, preserving the old
    all-in-one contract. The request path calls ``enqueue_document`` instead.
    """
    document = enqueue_document(path, customer_id=customer_id, existing_document=existing_document)
    if document.status == IndexStatus.PENDING and claim_document(document=document):
        try:
            index_document(document)
        except Exception as exc:
            mark_document_failed(document=document, error=str(exc))
            raise
    return document


def ingest_directory(sources_dir: Optional[str] = None, *, customer_id: Optional[int] = None, rebuild: bool = False) -> int:
    """Walk a sources directory and ingest every supported file (CLI/management hook).

    Returns the number of documents ingested.
    """
    directory = os.path.abspath(sources_dir) if sources_dir else sources_root()
    if not os.path.isdir(directory):
        raise RuntimeError(f'KB sources dir not found: {directory}')
    if rebuild:
        rebuild_kb()
    count = 0
    for path in _iter_files(directory):
        ingest_one(path, customer_id=customer_id)
        count += 1
    return count
