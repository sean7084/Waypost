"""Leg C: turn staged, already-compressed photos into ``InspectionPhoto`` rows.

Runs after Leg B so the devices exist to link against. Photos are matched to a
device by the mapping computed in Leg A (asset_id, falling back to SN), so no
filename parsing happens here. Files are read from the staging directory (input) and
written through ``FieldFile.save`` (storage API) -- never directly under MEDIA_ROOT --
so the import stays backend-agnostic. Idempotent: re-running matches the slot-keyed
``client_photo_uid`` and skips photos that already exist.

``import_kering_healthcheck_photos`` is the CLI; this module is the reusable core.
"""
import json
import logging
import os

from django.core.files.base import ContentFile
from django.db import transaction

from inspections.constants import normalize_device_category
from inspections.models import InspectionPhoto, StoreInspection
from inspections.services.photo_naming import (
    assign_photo_display_names,
    device_photo_name,
    kind_photo_name,
)
from inspections.services.thumbnails import ensure_thumbnail

LOGGER = logging.getLogger(__name__)

_NETWORK_KINDS = {
    'router': InspectionPhoto.Kind.ROUTER,
    'switch': InspectionPhoto.Kind.SWITCH,
    'speedtest_ethernet': InspectionPhoto.Kind.SPEEDTEST_ETHERNET,
    'speedtest_wifi': InspectionPhoto.Kind.SPEEDTEST_WIFI,
    'patchpanel': InspectionPhoto.Kind.PATCHPANEL,
    'rack1': InspectionPhoto.Kind.RACK1,
    'rack2': InspectionPhoto.Kind.RACK2,
    'rack3': InspectionPhoto.Kind.RACK3,
    'cash_drawer': InspectionPhoto.Kind.CASH_DRAWER,
    'issue': InspectionPhoto.Kind.ISSUE,
}


def _device_sort_index(kind, index):
    """Stable sort so ``assign_photo_display_names`` yields -1/-2/-3 per device."""
    if kind == 'serial':
        return 1
    if index and index >= 3:
        return index - 1
    return 0


def _resolve_device(inspection, entry):
    asset_id = entry.get('asset_id') or ''
    sn = entry.get('sn') or ''
    device = None
    if asset_id:
        device = inspection.devices.filter(asset_id_text=asset_id).first()
    if device is None and sn:
        device = inspection.devices.filter(sn=sn).first()
    return device


def _photo_stored(inspection, uid):
    return InspectionPhoto.objects.filter(store_inspection=inspection, client_photo_uid=uid).exists()


def import_store_photos(store_inspection, stage_dir, *, dry_run=False, replace=False):
    """Import one store's staged photos. Returns a stats dict."""
    jda = store_inspection.jda_code or (store_inspection.location.code if store_inspection.location else '')
    photo_dir = os.path.join(stage_dir, 'photos', str(jda))
    map_path = os.path.join(photo_dir, 'map.json')
    stats = {'created': 0, 'skipped_existing': 0, 'devices_missing': 0, 'thumb_failed': 0, 'unreadable': 0}
    if not os.path.isfile(map_path):
        return stats
    with open(map_path, encoding='utf-8') as fh:
        entries = json.load(fh)

    for entry in entries:
        staged = os.path.join(photo_dir, entry['staged_file'])
        if not os.path.isfile(staged):
            stats['unreadable'] += 1
            continue
        if entry['match'] == 'device':
            device = _resolve_device(store_inspection, entry)
            if device is None:
                stats['devices_missing'] += 1
                continue
            kind = (InspectionPhoto.Kind.SERIAL if entry['kind'] == 'serial'
                    else InspectionPhoto.Kind.OVERALL)
            sort = _device_sort_index(entry['kind'], entry.get('index'))
            uid = f"hc-{device.id.hex}-{kind}-{sort}"[:64]
            name = device_photo_name(device.category, device.sn, entry.get('index') or 1, '.jpg')
        else:
            device = None
            kind = _NETWORK_KINDS.get(entry['kind'])
            if kind is None:
                continue
            sort = 0
            uid = f"hc-{store_inspection.id.hex}-{kind}-{entry.get('index') or 1}"[:64]
            name = kind_photo_name(kind, entry.get('index') or 1, '.jpg')

        if not dry_run and not replace and _photo_stored(store_inspection, uid):
            stats['skipped_existing'] += 1
            continue
        if dry_run:
            stats['created'] += 1
            continue

        with open(staged, 'rb') as fh:
            data = fh.read()
        photo = InspectionPhoto(
            store_inspection=store_inspection, device=device, kind=kind,
            sort_index=sort, client_photo_uid=uid,
        )
        photo.image.save(name, ContentFile(data, name=name), save=False)
        photo.save()
        if not ensure_thumbnail(photo):
            stats['thumb_failed'] += 1
        if device is not None and device.photo_required:
            device.photo_required = False
            device.save(update_fields=['photo_required', 'updated_at'])
        stats['created'] += 1

    if not dry_run and stats['created']:
        assign_photo_display_names(store_inspection)
    return stats


def find_inspection(jda, company):
    """The StoreInspection for this import (latest date if a store has several)."""
    return (
        StoreInspection.objects.filter(company=company, location__code=str(jda))
        .order_by('-inspection_date', '-created_at')
        .first()
    )


def import_store_photos_for_jda(jda, stage_dir, company, **kwargs):
    insp = find_inspection(jda, company)
    if insp is None:
        return {'error': f'no inspection for JDA {jda}'}
    with transaction.atomic():
        return import_store_photos(insp, stage_dir, **kwargs)
