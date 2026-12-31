// Simplified-Chinese labels for device capture fields (JS side).
// The .wxs module (utils/i18n.wxs) handles category/usage VALUE translation in
// WXML; this map provides the field LABELS used by form logic + rendering.
const FIELD_LABELS = {
  sn: '序列号',
  asset_id_text: '资产编号',
  usage: '用途',
  category: '类别',
  brand_model: '型号',
  ip_address: 'IP 地址',
  cpu: 'CPU',
  memory: '内存',
  hdd: '硬盘',
  windows_version: 'Windows 版本',
  ios_version: 'iOS 版本',
  drive_c_free_space: 'C盘可用空间',
  intact_asset_tag: '资产标签完整',
  comment: '备注',
  is_company_phone: '公司手机',
  user_email: '使用者邮箱',
};

// Display maps mirrored from utils/i18n.wxs so JS-built picker ranges can show
// Chinese labels (WXS modules are not loadable from JS). Keep in sync.
const CATEGORY_ZH = {
  desktop: '台式机',
  laptop: '笔记本',
  monitor: '显示器',
  printer: '打印机',
  scanner: '扫码枪',
  ios_device: '苹果设备',
  ar_device: 'AR 设备',
  other: '其他',
};

const USAGE_ZH = {
  xstore: 'XStore收银',
  public: '公用设备',
  'sm/vm/tm': '店长/VM/TM',
  'sk/ad': '库管/AD',
  tax: '税控设备',
  aio: '一体式打印机',
  a4: 'A4打印机',
  label: '标签打印机',
  'ar/s2s/pi': '盘点设备',
  music: '音乐播放',
  network: '网络设备',
};

const USAGE_PHRASE_ZH = {
  'black/white': 'A4打印机',
};

const USAGE_TOKEN_ZH = {
  xstore: 'XStore收银',
  public: '公用设备',
  sm: '店长',
  vm: 'VM',
  tm: 'TM',
  sk: '库管',
  ad: 'AD',
  tax: '税控设备',
  aio: '一体式打印机',
  a4: 'A4打印机',
  label: '标签打印机',
  music: '音乐播放',
  network: '网络设备',
  kpi: 'KPI展示电脑/显示屏',
  personal: '个人',
  sd: '店铺主管',
  dm: '部门主管',
  wh: '仓库',
};

function categoryLabel(v) {
  const key = String(v || '').trim().toLowerCase();
  if (!key) return '';
  return CATEGORY_ZH[key] || v;
}

function usageLabel(v) {
  const raw = String(v || '').trim();
  if (!raw) return '';
  const key = raw.toLowerCase();
  if (USAGE_ZH[key]) return USAGE_ZH[key];
  if (USAGE_PHRASE_ZH[key]) return USAGE_PHRASE_ZH[key];
  if (raw.indexOf('/') > -1) {
    return raw.split('/').map((p) => USAGE_TOKEN_ZH[p.trim().toLowerCase()] || p).join('/');
  }
  return USAGE_TOKEN_ZH[key] || raw;
}

module.exports = { FIELD_LABELS, categoryLabel, usageLabel };
