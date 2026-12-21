"""Link onsite-uploaded inspection devices to registered assets."""
from assets.models import Asset

from .kering_import import _ensure_asset


def ensure_asset_for_device(device):
    """Create (or reuse) the Asset for a device row and link it back.

    Reuses the master-import helper so category/brand/model normalisation,
    placeholder filtering and asset-number collision handling stay identical.
    Idempotent: ``get_or_create`` keys on ``(company, serial_number)``.
    """
    if device.asset_id or not (device.sn or '').strip():
        return device.asset
    inspection = device.store_inspection
    company = inspection.company
    if company is None:
        return None
    asset = _ensure_asset(
        company=company,
        inspection=inspection,
        category_raw=device.category,
        brand_model=device.brand_model,
        sn=device.sn,
        asset_id=device.asset_id_text,
        warranty_start=device.warranty_start,
        stats={'categories': 0, 'brands': 0, 'models': 0, 'assets': 0},
        recorder=lambda *args, **kwargs: None,
        source=Asset.AssetSource.INSPECTION_UPLOAD,
        pending_review=True,
    )
    device.asset = asset
    device.save(update_fields=['asset', 'updated_at'])
    return asset
