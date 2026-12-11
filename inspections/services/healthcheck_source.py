"""Leg A: read the Kering "Done" folders, normalize, compress, stage for import.

Runs on the Windows box that can see the office SMB share (prod ECS has no route to
it). Produces a staging tree the prod legs consume without touching the share:

    staging/
      manifest.json                 # authoritative expected counts + per-store meta
      schedule/<jda>.xlsx           # single sheet, one row -> import_kering_master
      assets/<jda>.xlsx             # single sheet, normalized asset rows
      photos/<jda>/<file>.jpg       # winners, recompressed to 1920/q80
      photos/<jda>/map.json         # photo -> matched device SN / network kind
      reports/*.csv                 # human-review artifacts (dedup, ambiguity, ...)

Every data-cleaning decision lives here so the shared importer stays a dumb,
reusable consumer. This module is DB-free except for a lazy, best-effort field
length-clamp driven by ``InspectionDevice``/``StoreInspection`` metadata (prod
Postgres enforces ``max_length`` where dev SQLite does not).
"""
import io
import json
import logging
import os
import re
from datetime import date, datetime

import pandas as pd
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

from inspections.constants import (
    PHOTO_EXTENSIONS,
    is_placeholder_identifier,
    normalize_device_category,
    normalize_device_status,
)
from inspections.services.image_compression import compress_original_bytes
from inspections.services.model_aliases import canonical_usage, normalize_brand_model

LOGGER = logging.getLogger(__name__)

DONE_BRANCHES = ('BAL Done', 'BV Done', 'Gucci Done', 'YSL Done')
STORE_RE = re.compile(r'^(\d{5})\s+([A-Za-z]+)\s+(.+)$')

# Canonical header strings the importer's column candidate lists already recognise.
ASSET_HEADERS = ['STORE', 'JDA', 'Asset ID', 'Category', 'Brand-Model', 'SN',
                 'Warranty-start', 'Usage', 'Status', 'Comment', 'IP Address',
                 'CPU', 'Memory', 'HDD', 'Windows&IOS Version',
                 'Drive C Free Space', 'Intact Asset Tag']
SCHEDULE_HEADERS = ['JDA', 'Brand', 'Store Name', 'inspection_date', 'AM/PM']

# Casefolded filename substring -> InspectionPhoto.Kind literal (no-SN network shots).
NETWORK_KINDS = [
    ('配线架', 'patchpanel'), ('patch_panel', 'patchpanel'), ('patchpanel', 'patchpanel'),
    ('router', 'router'), ('switch', 'switch'),
    ('ethernet', 'speedtest_ethernet'), ('wifi', 'speedtest_wifi'), ('wIfi', 'speedtest_wifi'),
    ('机柜', 'rack1'), ('rack', 'rack1'), ('rank', 'rack1'),
    ('钱箱', 'cash_drawer'), ('cashdrawer', 'cash_drawer'), ('cash_drawer', 'cash_drawer'),
    ('issue', 'issue'),
]

_INDEX_RE = re.compile(r'[-_](\d+)$')
_HISTORY_RE = re.compile(r'_history\d+$', re.IGNORECASE)


def _alnum_upper(text):
    """Alnum-only uppercase key; strips underscores so `A_B_C` == `ABC`."""
    return ''.join(ch for ch in str(text or '') if ch.isalnum()).upper()


def _week_sort_key(week):
    m = re.search(r'(\d+)', week or '')
    return (int(m.group(1)) if m else 0, week or '')


# -- discovery ---------------------------------------------------------------
def discover_store_folders(root):
    """Walk the four Done branches; return a list of store dicts.

    Flat vs W-nested is detected by whether a child is itself a store folder, so a
    reorganised branch keeps working and the week label is available for dedup.
    """
    stores = []
    for branch in DONE_BRANCHES:
        bpath = os.path.join(root, branch)
        if not os.path.isdir(bpath):
            LOGGER.warning('Missing Done branch: %s', bpath)
            continue
        for entry in sorted(os.listdir(bpath)):
            full = os.path.join(bpath, entry)
            if not os.path.isdir(full) or entry.startswith('~$'):
                continue
            m = STORE_RE.match(entry)
            if m:
                stores.append(_store_dict(branch, entry, full, week=''))
            else:
                for sub in sorted(os.listdir(full)):
                    sp = os.path.join(full, sub)
                    ms = STORE_RE.match(sub)
                    if os.path.isdir(sp) and not sub.startswith('~$') and ms:
                        stores.append(_store_dict(branch, sub, sp, week=entry))
    return stores


def _store_dict(branch, folder_name, path, week):
    m = STORE_RE.match(folder_name)
    return {
        'jda': m.group(1), 'brand': m.group(2), 'store_name': m.group(3),
        'week': week, 'branch': branch, 'path': path, 'folder_name': folder_name,
    }


def dedup_by_jda(stores):
    """Group by JDA; pick one folder per store (latest week, then Onsite Date).

    Returns ``(chosen, dedup_report)`` where chosen maps jda -> store dict.
    """
    groups = {}
    for s in stores:
        groups.setdefault(s['jda'], []).append(s)
    chosen, report = {}, []
    for jda, group in groups.items():
        if len(group) == 1:
            chosen[jda] = group[0]
            continue
        # prefer the later week label; on ties the caller resolves via cover date later
        ranked = sorted(group, key=lambda s: _week_sort_key(s['week']), reverse=True)
        chosen[jda] = ranked[0]
        report.append({
            'jda': jda, 'picked': ranked[0]['folder_name'], 'picked_week': ranked[0]['week'],
            'candidates': ' | '.join(f"{s['week']}:{s['folder_name']}" for s in ranked),
        })
    return chosen, report


# -- workbook reading --------------------------------------------------------
def _find_report_xlsx(store_path):
    folder_name = os.path.basename(store_path.rstrip('/\\'))
    exact = os.path.join(store_path, f'{folder_name} Report Per Store.xlsx')
    if os.path.isfile(exact) and not os.path.basename(exact).startswith('~$'):
        return exact
    candidates = [os.path.join(store_path, f) for f in os.listdir(store_path)
                  if f.endswith('Report Per Store.xlsx') and not f.startswith('~$')]
    return candidates[0] if len(candidates) == 1 else None


# cover_page label groups: English + Chinese variants of each field.
_COVER_LABELS = {
    'brand': ['Brand', '品牌'],
    'store': ['Store Name', '店铺名称'],
    'jda': ['Store JDA Code', 'Store JDA  Code', 'Store JDA Code', '店铺JDA code'],
    'onsite_date': ['Onsite Date', '日期'],
    'engineer': ['Onsite Engineer', '现场工程师'],
}
_KNOWN_LABELS = {v.strip().casefold() for grp in _COVER_LABELS.values() for v in grp}


def _cell(ws, label_variants):
    """Return the value beside a cover_page label.

    The cover layout is bilingual: an English label cell, then a Chinese label cell,
    then the value -- all in one row (e.g. ``Onsite Date | 日期 | 2026-10-28``). Scan
    right past any *other* known label to the first real value; fall back to the cell
    below when a store lays labels out vertically.
    """
    wanted = {v.casefold() for v in label_variants}
    grid = [list(row) for row in ws.iter_rows(values_only=True)]
    for r, row in enumerate(grid):
        for c, v in enumerate(row):
            if isinstance(v, str) and v.strip().casefold() in wanted:
                for cc in range(c + 1, len(row)):
                    nxt = row[cc]
                    if nxt in (None, ''):
                        continue
                    if isinstance(nxt, str) and nxt.strip().casefold() in _KNOWN_LABELS:
                        continue
                    return nxt
                for rr in range(r + 1, min(r + 3, len(grid))):
                    if c < len(grid[rr]) and grid[rr][c] not in (None, ''):
                        return grid[rr][c]
                return None
    return None


def _parse_date_cell(value, epoch):
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, (int, float)) and 20000 <= float(value) <= 60000:
        try:
            d = from_excel(float(value), epoch=epoch)
            return d if isinstance(d, (date, datetime)) else None
        except Exception:
            return None
    text = str(value).strip()
    if not text:
        return None
    parsed = pd.to_datetime(text, errors='coerce')
    if parsed is None or pd.isna(parsed):
        return None
    try:
        return parsed.date()
    except Exception:
        return None


def _to_iso(value, epoch):
    d = _parse_date_cell(value, epoch)
    return d.isoformat() if d else ''


def read_store_workbook(store):
    """Return (cover_meta, asset_rows) or raise FileNotFoundError."""
    path = _find_report_xlsx(store['path'])
    if not path:
        raise FileNotFoundError(f'no unambiguous report in {store["path"]}')
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        names = wb.sheetnames
        cover = {}
        if 'cover_page' in names:
            cp = wb['cover_page']
            cover = {
                'brand': _cell(cp, _COVER_LABELS['brand']),
                'store': _cell(cp, _COVER_LABELS['store']),
                'jda': _cell(cp, _COVER_LABELS['jda']),
                'onsite_date': _to_iso(_cell(cp, _COVER_LABELS['onsite_date']), wb.epoch),
                'engineer': _cell(cp, _COVER_LABELS['engineer']),
            }
        rows = []
        if 'asset_list' in names:
            al = wb['asset_list']
            it = al.iter_rows(values_only=True)
            header = next(it, None)
            if header:
                cols = [str(h).strip() if h is not None else '' for h in header]
                for raw in it:
                    if raw is None or all(v in (None, '') for v in raw):
                        continue
                    rows.append(dict(zip(cols, raw)))
        return cover, rows
    finally:
        wb.close()


# -- normalization -----------------------------------------------------------
def _normalize_asset_row(row, jda, store_name, row_no):
    """Turn one raw asset_list dict into a clean, canonical row for staging."""
    g = lambda *keys: next((row[k] for k in keys if k in row and row[k] not in (None, '')), '')
    category = str(g('Category', '设备类型')).strip()
    brand_model = normalize_brand_model(g('Brand-Model', '设备型号', 'brand_model'))
    sn_raw = g('SN', 'sn', '序列号')
    sn = '' if is_placeholder_identifier(sn_raw) else str(sn_raw).strip()
    asset_id_raw = g('Asset ID', '资产编号', 'asset_id')
    asset_id = '' if is_placeholder_identifier(asset_id_raw) else str(asset_id_raw).strip()
    if not asset_id:
        asset_id = f'KER-{jda}-{row_no:03d}'  # dodge generate_asset_number (B2)
    return {
        'STORE': str(store_name or g('STORE') or jda)[:100],
        'JDA': jda,
        'Asset ID': asset_id[:100],
        'Category': category[:50],
        'Brand-Model': brand_model[:200],
        'SN': sn[:100],
        'Warranty-start': _to_iso(g('Warranty-start', 'Warranty Start'), 0),
        'Usage': canonical_usage(g('Usage'))[:50],
        'Status': normalize_device_status(g('Status')),
        'Comment': str(g('Comment', '备注'))[:255],
        'IP Address': str(g('IP Address', 'IP地址'))[:50],
        'CPU': str(g('CPU'))[:100],
        'Memory': str(g('Memory'))[:100],
        'HDD': str(g('HDD'))[:100],
        'Windows&IOS Version': str(g('Windows&IOS Version', 'Windows & IOS Version'))[:100],
        'Drive C Free Space': str(g('Drive C Free Space'))[:50],
        'Intact Asset Tag': _intact_tag(g('Intact Asset Tag')),
        '_synthesized': str(asset_id_raw).strip() == '' or is_placeholder_identifier(asset_id_raw),
    }


def _intact_tag(value):
    text = str(value or '').strip().casefold()
    if text in ('y', 'yes', 'true', '是'):
        return 'Y'
    if text in ('n', 'no', 'false', '否'):
        return 'N'
    return ''


# -- single-sheet workbook emission -----------------------------------------
def _one_sheet_bytes(rows, headers):
    buffer = io.BytesIO()
    frame = pd.DataFrame([{h: row.get(h, '') for h in headers} for row in rows],
                         columns=headers)
    with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
        frame.to_excel(writer, index=False, sheet_name='Sheet1')
    return buffer.getvalue()


# -- photo matching + compression -------------------------------------------
def _build_sn_index(asset_rows):
    """alnum-uppercase key per whitespace SN token -> (sn, asset_id)."""
    index = {}
    for row in asset_rows:
        for token in str(row.get('SN') or '').split():
            key = _alnum_upper(token)
            if key:
                index.setdefault(key, (row['SN'], row['Asset ID']))
        for token in str(row.get('Asset ID') or '').split():
            key = _alnum_upper(token)
            if key:
                index.setdefault(key, (row['SN'], row['Asset ID']))
    return index


def _match_photo_file(filename, sn_index):
    """Return a map entry for one Photo file, or None to skip.

    Handles dash (``<Cat><SN>-1``) and underscore (``<Cat>_<Usage>_<SN>_1``) and
    multi-SN devices via longest-alnum-substring match. Falls back to network kinds.
    """
    stem = os.path.splitext(filename)[0]
    is_history = bool(_HISTORY_RE.search(stem))
    cleaned = _HISTORY_RE.sub('', stem)
    m = _INDEX_RE.search(cleaned)
    index = int(m.group(1)) if m else None
    compact = _alnum_upper(cleaned)
    hit = None
    for key, (sn, asset_id) in sn_index.items():
        if key and key in compact:
            if hit is None or len(key) > len(hit[0]):
                hit = (key, sn, asset_id)
    if hit:
        kind = ('overall' if index == 1 else 'serial' if index == 2 else 'overall')
        return {'source': filename, 'match': 'device', 'sn': hit[1], 'asset_id': hit[2],
                'index': index or 1, 'kind': kind, 'is_history': is_history}
    low = filename.lower()
    for needle, kind in NETWORK_KINDS:
        if needle.lower() in low:
            return {'source': filename, 'match': 'network', 'kind': kind,
                    'index': index, 'is_history': is_history}
    return {'source': filename, 'match': 'unmatched', 'index': index,
            'is_history': is_history}


def _kind_sort(kind, index):
    if kind == 'overall':
        return 0 if index in (None, 1) else max(0, (index or 1) - 1)
    if kind == 'serial':
        return 1
    return 2


def process_store_photos(store, asset_rows, stage_dir, *, heic='skip', pick='largest'):
    """Compress winner photos into staging and emit ``photos/<jda>/map.json``.

    Dedup by (device-sn, kind, index) [network by (kind, index)] keeping the largest
    source file; report all candidates. Returns (map_entries, stats).
    """
    photo_dir = os.path.join(store['path'], 'Photo')
    jda = store['jda']
    staged_dir = os.path.join(stage_dir, 'photos', jda)
    entries = []
    stats = {'candidates': 0, 'winners': 0, 'unmatched': 0, 'skipped_heic': 0}
    if not os.path.isdir(photo_dir):
        os.makedirs(staged_dir, exist_ok=True)
        _write_json(os.path.join(staged_dir, 'map.json'), entries)
        return entries, stats

    sn_index = _build_sn_index(asset_rows)
    candidates = {}   # dedup key -> list of (size, entry)
    unmatched = []
    for fname in os.listdir(photo_dir):
        if fname.lower() in ('thumbs.db', 'desktop.ini', '.ds_store') or fname.startswith('~$'):
            continue
        ext = os.path.splitext(fname)[1].lower()
        if ext not in PHOTO_EXTENSIONS:
            continue
        if ext == '.heic':
            stats['skipped_heic'] += 1
            unmatched.append({'jda': jda, 'file': fname, 'reason': 'heic'})
            continue
        stats['candidates'] += 1
        match = _match_photo_file(fname, sn_index)
        if match is None or match['match'] == 'unmatched':
            stats['unmatched'] += 1
            unmatched.append({'jda': jda, 'file': fname, 'reason': 'no-sn-no-network'})
            continue
        full = os.path.join(photo_dir, fname)
        try:
            size = os.path.getsize(full)
        except OSError:
            size = 0
        if match['match'] == 'device':
            key = ('device', _alnum_upper(match['sn']), match['kind'],
                   _kind_sort(match['kind'], match['index']))
        else:
            key = ('network', match['kind'], match['index'] or 1)
        candidates.setdefault(key, []).append((size, fname, match))

    winner_count = 0
    for key, group in sorted(candidates.items()):
        # Deterministic winner: largest source first, tie-break by filename.
        group.sort(key=lambda g: (-g[0], g[1]))
        size, fname, match = group[0]
        src = os.path.join(photo_dir, fname)
        staged_name = f'{key[0]}-{key[1] or ""}-{match.get("index") or "x"}-{winner_count}.jpg'
        staged_path = os.path.join(staged_dir, staged_name)
        try:
            with open(src, 'rb') as handle:
                jpeg = compress_original_bytes(handle)
            os.makedirs(staged_dir, exist_ok=True)
            with open(staged_path, 'wb') as out:
                out.write(jpeg)
        except Exception:
            LOGGER.warning('compress failed %s', src, exc_info=True)
            unmatched.append({'jda': jda, 'file': fname, 'reason': 'decode-error'})
            continue
        match = dict(match)
        match['staged_file'] = staged_name
        match['bytes'] = len(jpeg)
        entries.append(match)
        winner_count += 1
    stats['winners'] = winner_count

    os.makedirs(staged_dir, exist_ok=True)
    _write_json(os.path.join(staged_dir, 'map.json'), entries)
    if unmatched:
        _append_rows_csv(os.path.join(stage_dir, 'reports', 'unmatched_photos.csv'),
                         unmatched, fieldnames=['jda', 'file', 'reason'])
    return entries, stats


# -- staging orchestration ---------------------------------------------------
def stage_store(store, stage_dir, *, dry_run=False, heic='skip'):
    """Normalize one store and (unless dry_run) write its staging artifacts."""
    cover, raw_rows = read_store_workbook(store)
    jda = store['jda']
    asset_rows = [
        _normalize_asset_row(r, jda, store['store_name'], idx)
        for idx, r in enumerate(raw_rows, start=1)
    ]
    sched_row = {'JDA': jda, 'Brand': store['brand'], 'Store Name': store['store_name'],
                 'inspection_date': cover.get('onsite_date') or '', 'AM/PM': 'AM'}
    entry = {
        'jda': jda, 'brand': store['brand'], 'store_name': store['store_name'],
        'week': store['week'], 'folder': store['folder_name'],
        'onsite_date': cover.get('onsite_date'), 'engineer': cover.get('engineer'),
        'device_rows': len(asset_rows), 'skipped': False,
    }
    if not cover.get('onsite_date'):
        entry['skipped'] = True
        entry['skip_reason'] = 'no onsite date'
    if not dry_run and not entry['skipped']:
        os.makedirs(os.path.join(stage_dir, 'schedule'), exist_ok=True)
        os.makedirs(os.path.join(stage_dir, 'assets'), exist_ok=True)
        with open(os.path.join(stage_dir, 'schedule', f'{jda}.xlsx'), 'wb') as fh:
            fh.write(_one_sheet_bytes([sched_row], SCHEDULE_HEADERS))
        with open(os.path.join(stage_dir, 'assets', f'{jda}.xlsx'), 'wb') as fh:
            fh.write(_one_sheet_bytes(asset_rows, ASSET_HEADERS))
        _, photo_stats = process_store_photos(store, asset_rows, stage_dir, heic=heic)
        entry['photo_winners'] = photo_stats['winners']
        entry['photo_candidates'] = photo_stats['candidates']
    return entry, asset_rows


def reconcile_models_from_stage(stage_dir, out_dir=None):
    """Build the model-reconciliation CSV straight from the staged asset sheets.

    The staged ``Brand-Model`` cells are already canonical ``<Brand>-<Model>`` with a
    hyphen-free brand, so splitting on the first '-' mirrors what the importer's
    ``_split_brand_model`` will create. This is the DB-free equivalent of
    ``report_kering_models`` -- counts of each resulting AssetModel, with the
    ``Unknown`` brand rows flagged for re-branding.
    """
    out_dir = out_dir or os.path.join(stage_dir, 'reports')
    assets_dir = os.path.join(stage_dir, 'assets')
    counts = {}
    if os.path.isdir(assets_dir):
        for name in os.listdir(assets_dir):
            if not name.endswith('.xlsx'):
                continue
            frame = pd.read_excel(os.path.join(assets_dir, name))
            for bm in frame.get('Brand-Model', pd.Series(dtype=object)).fillna(''):
                bm = str(bm).strip()
                if not bm:
                    continue
                brand, _, model = bm.partition('-')
                counts[(brand, model)] = counts.get((brand, model), 0) + 1
    rows = [{'brand': b, 'model_number': m, 'asset_count': n,
             'review': 'unknown-brand' if b == 'Unknown' else ''}
            for (b, m), n in counts.items()]
    rows.sort(key=lambda r: (-r['asset_count'], r['brand'], r['model_number']))
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, 'model_reconciliation.csv')
    if rows:
        _append_rows_csv(out_path, rows, fieldnames=['brand', 'model_number', 'asset_count', 'review'])
    return out_path, rows


def run_staging(source_root, stage_dir, *, brands=None, jda=None, limit=None,
                dry_run=False, heic='skip'):
    """Stage every (filtered) Done store; write manifest + reports. Returns summary."""
    stores = discover_store_folders(source_root)
    if brands:
        wanted = {b.upper() for b in brands}
        stores = [s for s in stores if s['brand'].upper() in wanted]
    chosen, dedup_report = dedup_by_jda(stores)
    ordered = [chosen[k] for k in sorted(chosen)]
    if jda:
        ordered = [s for s in ordered if s['jda'] == jda]
    if limit:
        ordered = ordered[:limit]

    manifest, reports = {}, {'dedup': dedup_report, 'truncations': [], 'synthesized': [],
                            'cover_mismatches': [], 'skipped': []}
    totals = {'stores': 0, 'devices': 0, 'photo_candidates': 0, 'photo_winners': 0}
    for store in ordered:
        entry, asset_rows = stage_store(store, stage_dir, dry_run=dry_run, heic=heic)
        manifest[store['jda']] = entry
        if entry.get('skipped'):
            reports['skipped'].append({'jda': store['jda'], 'reason': entry['skip_reason']})
            continue
        totals['stores'] += 1
        totals['devices'] += len(asset_rows)
        for row in asset_rows:
            if row.get('_synthesized'):
                reports['synthesized'].append({'jda': store['jda'], 'asset_id': row['Asset ID']})
        if entry.get('photo_candidates'):
            totals['photo_candidates'] += entry['photo_candidates']
            totals['photo_winners'] += entry['photo_winners']

    if not dry_run:
        os.makedirs(os.path.join(stage_dir, 'reports'), exist_ok=True)
        _write_json(os.path.join(stage_dir, 'manifest.json'),
                    {'source_root': source_root, 'totals': totals, 'stores': manifest})
        for name, rows in [('jda_dedup', reports['dedup']),
                           ('synthesized_asset_ids', reports['synthesized']),
                           ('skipped_stores', reports['skipped'])]:
            if rows:
                _append_rows_csv(os.path.join(stage_dir, 'reports', f'{name}.csv'), rows)
        _, recon_rows = reconcile_models_from_stage(stage_dir)
        reports['model_reconciliation'] = recon_rows
        totals['distinct_models'] = len(recon_rows)
        totals['unknown_brand_models'] = sum(1 for r in recon_rows if r['review'] == 'unknown-brand')
    return {'totals': totals, 'manifest': manifest, 'reports': reports}


def _write_json(path, data):
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)


def _append_rows_csv(path, rows, fieldnames=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not rows:
        return
    fieldnames = fieldnames or list(rows[0].keys())
    write_header = not os.path.exists(path)
    with open(path, 'a', newline='', encoding='utf-8-sig') as fh:
        writer = csv_writer(fh, fieldnames, write_header)
        for row in rows:
            writer.writerow({k: row.get(k, '') for k in fieldnames})


def csv_writer(fh, fieldnames, write_header):
    import csv
    writer = csv.DictWriter(fh, fieldnames=fieldnames)
    if write_header:
        writer.writeheader()
    return writer
