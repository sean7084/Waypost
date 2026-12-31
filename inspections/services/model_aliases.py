"""Curated + mechanical normalization of Kering ``Brand-Model`` / ``Usage`` strings.

The Kering health-check spreadsheets record device model as a single free-text
``Brand-Model`` cell (col E) written inconsistently across and within stores --
``IPhone SE`` / ``iPhone se`` / ``iPhone SE (3rd generation)``, ``Lenovo-M70q`` /
``Lenovo-M70Q``, ``Zebra ZD421`` / ``Zebra-ZD421``, ``LineaPro充电器`` -- alongside
genuinely different models that must stay separate (``TM-T88V`` vs ``TM-T88VI``,
``iPad 7th`` vs ``iPad 9th``, ``RFD40`` vs ``RFD8500``).

``normalize_brand_model`` collapses casing/whitespace/dash/CJK variants of one model
onto one canonical ``<Brand>-<Model>`` string *without* touching the importer's
``_split_brand_model``: the returned brand is guaranteed hyphen-free, so the
importer's first-hyphen partition recovers brand and model intact.

Three layers, in priority order:
1. ``MODEL_ALIASES`` -- brand-scoped curated display for observed families;
2. ``MODEL_SYNONYMS`` -- brand-agnostic merges for cells that carry a product line
   but no manufacturer (``RFD 8500`` == ``RFID 8500``);
3. a deterministic mechanical fallback (``_display_model`` / ``mechanical_key``).

The mechanical key is the identity: alnum-only and casefolded, so casing/spacing/
dash variants share a key and one stored row -- but it never drops trailing digits
or roman numerals, so real generations stay distinct. There is deliberately no
fuzzy/edit-distance matching: every merge is curated or a pure case/ws/dash collapse,
so the reconciliation report shows exactly what happened. Hardware brand inference
from a cell that omits the brand is best-effort; unmatched rows fall to ``Unknown``
and are surfaced for human re-branding, which is a catalog nicety, not the retail
Division grouping used for authorization.
"""
import re
import unicodedata

# Squashed (alnum-lower) manufacturer alias -> canonical brand. Canonical brands
# never contain a hyphen (invariant, unit-tested) so ``_split_brand_model``'s first
# '-' partition stays correct. A hit here is a *separable* brand prefix, stripped
# from the model. Apple-family names are the product, not a separable brand.
BRAND_VOCAB = {
    'dell': 'Dell', 'hp': 'HP', 'hewlettpackard': 'HP', 'lenovo': 'Lenovo',
    'zebra': 'Zebra', 'epson': 'Epson', 'symbol': 'Symbol', 'motorola': 'Motorola',
    'honeywell': 'Honeywell', 'dymo': 'Dymo', 'tsc': 'TSC', 'advantek': 'Advantek',
    'canon': 'Canon', 'brother': 'Brother', 'logitech': 'Logitech',
    'microsoft': 'Microsoft', 'huawei': 'Huawei', 'samsung': 'Samsung',
    'philips': 'Philips', 'leitz': 'Leitz', 'xsl': 'XSL', 'linea': 'Linea',
    'lineapro': 'Linea', 'apac': 'APAC', 'smc': 'SMC', 'uniview': 'Uniview',
    'aisino': 'Aisino', 'aoc': 'AOC', 'thinkvision': 'Lenovo', 'eaton': 'Eaton',
    'tsinghuatongfang': 'Tsinghua Tongfang',
}

# Apple product families: the leading token is the product, so the model stays the
# whole cell and only the brand is inferred.
APPLE_FAMILY = ('iphone', 'ipad', 'ipod', 'imac', 'macmini', 'macbook')

# Leading-token CJK brand -> canonical.
CJK_BRANDS = {
    '联想': 'Lenovo', '惠普': 'HP', '爱普生': 'Epson', '斑马': 'Zebra',
    '苹果': 'Apple', '戴尔': 'Dell', '佳能': 'Canon', '兄弟': 'Brother',
    '飞利浦': 'Philips', '三星': 'Samsung', '清华同方': 'Tsinghua Tongfang',
    '罗技': 'Logitech', '微软': 'Microsoft', '华为': 'Huawei', '其他': 'Other',
}

# CJK product terms -> English, applied to the model remainder.
CJK_TERMS = {
    '充电器': 'Charger', '充电底座': 'Charger', '底座': 'Dock', '支架': 'Stand',
    '非标': 'Non-Standard', '台式': 'Desktop', '笔记本': 'Laptop', '显示器': 'Monitor',
    '打印机': 'Printer', '一体机': 'AIO',
}

# (brand_lower, model_mechanical_key) -> curated display model.
MODEL_ALIASES = {
    ('apple', 'iphonese'): 'iPhone SE',
    ('apple', 'iphonese64'): 'iPhone SE 64GB',
    ('apple', 'iphonese64g4th'): 'iPhone SE 4th Gen',
    ('apple', 'ipad7th'): 'iPad 7th Gen',
    ('apple', 'ipad8th'): 'iPad 8th Gen',
    ('apple', 'ipad9th'): 'iPad 9th Gen',
    ('apple', 'ipad10th'): 'iPad 10th Gen',
    ('apple', 'ipad1611th'): 'iPad 11th Gen',
    ('apple', 'ipadair2'): 'iPad Air 2',
    ('apple', 'ipadpro105英寸'): 'iPad Pro 10.5',
}

# Brand-agnostic model_mechanical_key -> canonical model (spelling synonyms that
# omit the manufacturer). Keeps ``RFD 8500`` and ``RFID 8500`` on one row.
MODEL_SYNONYMS = {
    'rfd8500': 'RFID 8500', 'rfid8500': 'RFID 8500', 'rfid8500plus': 'RFID 8500 Plus',
    'rfd40premiumplus': 'RFD40 Plus', 'rfd40plus': 'RFD40 Plus',
    'lineapro': 'Linea Pro', 'lineapro5': 'Linea Pro 5',
    'rfidcharger': 'RFID Charger', 'rfd40charger': 'RFD40 Charger',
    'pfd40charger': 'PFD40 Charger', '1baydropincharger': '1-BAY Drop-in Charger',
    'upssmc1000ich': 'UPS SMC1000I-CH', 'smc1000ich': 'SMC1000I-CH',
    'thinkvisiont24d4t': 'ThinkVision T24D-4T', 't24d4t': 'T24D-4T',
}

# model/whole-cell key -> brand, applied only when brand detection returned Unknown
# (Kering cells that name a product line but omit the manufacturer).
MODEL_BRAND_HINTS = {
    'rfid8500': 'Zebra', 'rfd8500': 'Zebra', 'rfidcharger': 'Zebra', 'rfd40plus': 'Zebra',
    'rfd40premiumplus': 'Zebra', 'rfd40plus': 'Zebra', 'rfd40charger': 'Zebra',
    'pfd40charger': 'Zebra', '1baydropincharger': 'Zebra', 'gt800': 'Zebra',
    'ds2208': 'Zebra', 'zd421': 'Zebra', 'zq511': 'Zebra', 'rfid8500plus': 'Zebra',
    'ls2208': 'Symbol', 't1714': 'Lenovo', 't1714a': 'Lenovo', 'te2010': 'Lenovo',
    't24d4t': 'Lenovo', 'upssmc1000ich': 'SMC', 'smc1000ich': 'SMC',
    'smart1000': 'APAC', 'smartc1000': 'APAC',
}

# Usage: casefold -> canonical (authoritative vocabulary, in display order):
# Xstore, Public, SM/VM/TM, SK/AD, Tax, AIO, A4, Label, AR/S2S/PI, Music, Network.
# Report side lowercases usage and matches 'xstore'/'label'/'aio'/'a4'
# (transforms.build_cover_page_summary_counts); those canonical values are kept
# unchanged so counts survive normalization. Legacy values are remapped
# (Black/White -> A4, standalone S2S -> AR/S2S/PI); Chinese labels are accepted
# as aliases for bulk imports.
USAGE_ALIASES = {
    'xstore': 'Xstore', '收银': 'Xstore', 'xstore收银': 'Xstore',
    'public': 'Public', 'pulic': 'Public', '公用设备': 'Public', '公用': 'Public',
    'sm/vm/tm': 'SM/VM/TM', 'sm/vtm': 'SM/VM/TM', '店长/vm/tm': 'SM/VM/TM',
    'sm': 'SM/VM/TM', 'vm': 'SM/VM/TM', 'vm/tm': 'SM/VM/TM', 'tm': 'SM/VM/TM',
    'sk/ad': 'SK/AD', '库管/ad': 'SK/AD', 'sk': 'SK/AD', 'ad': 'SK/AD',
    'stock keeper': 'SK/AD', '库管': 'SK/AD',
    'tax': 'Tax', '税控设备': 'Tax', '税控': 'Tax',
    'aio': 'AIO', '一体式打印机': 'AIO',
    'a4': 'A4', 'a4打印机': 'A4', 'black/white': 'A4', 'bw': 'A4', 'b/w': 'A4', '黑白': 'A4',
    'label': 'Label', '标签打印机': 'Label',
    'ar/s2s/pi': 'AR/S2S/PI', 'ar-s2s-pi': 'AR/S2S/PI', 'ar s2s pi': 'AR/S2S/PI',
    'ar/s6s/pi': 'AR/S2S/PI', 's2s': 'AR/S2S/PI', '盘点设备': 'AR/S2S/PI',
    'music': 'Music', '音乐播放': 'Music', '音乐': 'Music',
    'network': 'Network', '网络设备': 'Network', '网络': 'Network',
}


def _squash(text):
    """Alphanumeric-only, casefolded. Chinese ideographs count as alnum."""
    return ''.join(ch for ch in text if ch.isalnum()).lower()


def _nfkc(text):
    return unicodedata.normalize('NFKC', str(text or ''))


def _normalize_dashes(text):
    return text.replace('\u2013', '-').replace('\u2014', '-').replace('\u2010', '-')


def mechanical_key(raw):
    """Stable identity for one model: NFKC + dash-unified + alnum + casefolded."""
    return _squash(_normalize_dashes(_nfkc(raw)).strip())


def _apply_cjk_terms(text):
    for cjk, en in CJK_TERMS.items():
        text = text.replace(cjk, ' ' + en + ' ')
    return re.sub(r'\s+', ' ', text).strip()


def _display_model(raw):
    """Deterministic, readable display for an unmapped model.

    Digit-containing tokens are model codes (``m70q`` -> ``M70Q``); pure-letter
    tokens are words (``pro``/``plus`` -> ``Pro``/``Plus``). Determinism merges
    casing/spacing variants onto one row; long-tail cosmetics are fixed from the
    reconciliation report.
    """
    t = _apply_cjk_terms(re.sub(r'\s+', ' ', _normalize_dashes(_nfkc(raw))).strip())
    out = []
    for token in t.split(' '):
        if not token:
            continue
        if any(ch.isdigit() for ch in token):
            out.append(token.upper())
        else:
            out.append(token[:1].upper() + token[1:].lower())
    return ' '.join(out)


def _detect_brand(raw):
    """Return ``(brand, alias_squashed_or_None, strip_prefix)``.

    ``strip_prefix`` is False for Apple-family (matched token is the product). CJK
    brands set ``strip_prefix`` True with ``alias_squashed`` None; the caller strips
    the leading token instead.
    """
    s = _nfkc(raw).strip()
    sq = _squash(_normalize_dashes(s))
    if not sq:
        return 'Unknown', None, False
    for prefix in APPLE_FAMILY:
        if sq.startswith(prefix):
            return 'Apple', None, False
    for alias in sorted(BRAND_VOCAB, key=len, reverse=True):
        if sq.startswith(alias):
            return BRAND_VOCAB[alias], alias, True
    first = re.split(r'[-\s]', s, 1)[0]
    if first in CJK_BRANDS:
        return CJK_BRANDS[first], None, True
    return 'Unknown', None, False


def _strip_leading_brand(raw, alias_squashed):
    """Drop the leading brand token (up to its squashed length) from ``raw``."""
    if not alias_squashed:
        return raw
    acc = ''
    for i, ch in enumerate(raw):
        if ch.isalnum():
            acc += ch.lower()
        if acc == alias_squashed:
            return raw[i + 1:].lstrip(' -\t')
    return raw


def canonical_brand_model(raw):
    """Normalize one ``Brand-Model`` cell to ``(brand, model_display)``."""
    text = _nfkc(raw).strip()
    if not text:
        return 'Unknown', ''
    brand, alias, strip = _detect_brand(text)
    if strip and alias:
        remainder = _strip_leading_brand(text, alias)
    elif strip and brand in set(CJK_BRANDS.values()):
        remainder = re.split(r'[-\s]', text, 1)[-1]
    else:
        remainder = text
    remainder = (remainder or '').strip()
    if not remainder:
        return brand, ''
    key = mechanical_key(remainder)
    if brand == 'Unknown':
        brand = (MODEL_BRAND_HINTS.get(key)
                 or MODEL_BRAND_HINTS.get(mechanical_key(text))
                 or 'Unknown')
    display = (
        MODEL_ALIASES.get((brand.lower(), key))
        or MODEL_SYNONYMS.get(key)
        or MODEL_ALIASES.get((brand.lower(), mechanical_key(text)))
        or _display_model(remainder)
    )
    return brand, display


def normalize_brand_model(raw):
    """``Brand-Model`` cell -> canonical ``<Brand>-<Model>`` for the importer.

    The brand is hyphen-free by construction, so ``_split_brand_model``'s first-'-'
    partition recovers ``(brand, model)`` with no change to the importer.
    """
    brand, model = canonical_brand_model(raw)
    return brand if not model else f'{brand}-{model}'


def canonical_usage(raw):
    """Normalize a ``Usage`` cell; passthrough (ws-collapsed) when unmapped."""
    text = re.sub(r'\s+', ' ', _nfkc(raw)).strip()
    return USAGE_ALIASES.get(text.casefold(), text) if text else ''
