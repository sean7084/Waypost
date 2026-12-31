// Inspection detail: progress, expected device picker, barcode scan,
// offline cache download (progress + persisted indicator), result-aware submit.
const request = require('../../utils/request');
const db = require('../../utils/db');
const sync = require('../../utils/sync');
const labels = require('../../utils/labels');

// Detail readings shown on each recorded device. They are visible by default;
// the engineer can hide any of them and the choice persists across inspections.
const DETAIL_COLUMNS = [
  { key: 'windows_version', label: 'Windows 版本' },
  { key: 'ios_version', label: 'iOS 版本' },
  { key: 'ip_address', label: 'IP 地址' },
  { key: 'cpu', label: 'CPU' },
  { key: 'memory', label: '内存' },
  { key: 'hdd', label: '硬盘' },
  { key: 'drive_c_free_space', label: 'C盘可用空间' },
  { key: 'comment', label: '备注' },
];
const COLUMN_PREF_KEY = 'device_detail_columns';

function loadColumnPrefs() {
  const stored = wx.getStorageSync(COLUMN_PREF_KEY) || {};
  const prefs = {};
  DETAIL_COLUMNS.forEach((col) => {
    prefs[col.key] = stored[col.key] !== false;
  });
  return prefs;
}

function formatTime(ts) {
  const d = new Date(ts);
  const pad = (n) => (n < 10 ? `0${n}` : `${n}`);
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

Page({
  data: {
    id: '', inspection: null, devices: [], recorded: [], recordedCount: 0, expectedTotal: 0,
    loading: false, offline: false,
    colToggles: DETAIL_COLUMNS, colPrefs: {}, showCols: false,
    downloading: false, downloadProgress: 0, downloadedAt: '',
    showPicker: false, pickerCats: [], pickerCatIndex: -1,
    pickerModels: [], pickerModelIndex: -1,
    pickerSns: [], pickerSnIndex: -1,
    showSyncModal: false,
  },

  onLoad(query) {
    this.setData({ id: query.id, colPrefs: loadColumnPrefs() });
    this.loadDownloadMeta();
  },

  onShow() {
    this.load();
  },

  loadDownloadMeta() {
    const meta = db.getDownloadMeta(this.data.id);
    this.setData({ downloadedAt: meta && meta.downloadedAt ? formatTime(meta.downloadedAt) : '' });
  },

  async load() {
    this.setData({ loading: true });
    try {
      const detail = await request.request(`/inspections/${this.data.id}/`);
      db.setInspection(this.data.id, detail);
      this.setData({ inspection: detail, devices: detail.devices || [], offline: false });
      // Auto-record the arriving time when the FE first opens a planned inspection.
      if (detail && detail.status === 'planned') {
        try { await request.request(`/inspections/${this.data.id}/start/`, { method: 'POST' }); } catch (e) { /* ignore */ }
      }
    } catch (err) {
      const cached = db.getInspection(this.data.id);
      if (cached) {
        this.setData({ inspection: cached, devices: cached.devices || [], offline: true });
      }
    } finally {
      this.setData({ loading: false });
      this.computeCounts();
      this.loadDownloadMeta();
    }
  },

  // Blind count (盲盘): the master/expected asset list is hidden. Show only the
  // recorded/expected progress plus the engineer's own recorded entries so they
  // can review/correct them without seeing what is still outstanding.
  computeCounts() {
    const all = this.data.devices || [];
    const recorded = all.filter((d) => d.collected_at);
    const expectedTotal = all.filter((d) => !d.is_new_device).length;
    this.setData({ recorded, recordedCount: recorded.length, expectedTotal });
  },

  isSubmitted() {
    return !!(this.data.inspection && this.data.inspection.status === 'submitted');
  },

  ensureEditable() {
    if (this.isSubmitted()) {
      wx.showToast({ title: '该巡检已提交，不可修改', icon: 'none' });
      return false;
    }
    return true;
  },

  // Cache checklist + this inspection so the engineer can work without signal.
  async downloadOffline() {
    if (this.data.downloading) return;
    this.setData({ downloading: true, downloadProgress: 10 });
    try {
      const checklist = await request.request('/inspections/checklist/');
      db.setChecklist(checklist);
      this.setData({ downloadProgress: 50 });
      const detail = await request.request(`/inspections/${this.data.id}/`);
      db.setInspection(this.data.id, detail);
      const meta = { downloadedAt: Date.now(), deviceCount: (detail.devices || []).length };
      db.setDownloadMeta(this.data.id, meta);
      this.setData({
        inspection: detail,
        devices: detail.devices || [],
        offline: false,
        downloadProgress: 100,
        downloadedAt: formatTime(meta.downloadedAt),
        showPicker: false,
      });
      this.computeCounts();
      wx.showToast({ title: '已下载，可离线巡检', icon: 'success' });
    } catch (err) {
      this.setData({ downloadProgress: 0 });
      wx.showToast({ title: '下载失败（离线）', icon: 'none' });
    } finally {
      this.setData({ downloading: false });
    }
  },

  expectedDevices() {
    return (this.data.devices || []).filter((d) => !d.is_new_device);
  },

  togglePicker() {
    if (!this.ensureEditable()) return;
    if (!this.data.showPicker) {
      if (!this.expectedDevices().length) {
        wx.showModal({
          title: '暂无可选设备',
          content: '没有可选的预期设备，请先下载离线数据。',
          confirmText: '下载',
          success: (r) => { if (r.confirm) this.downloadOffline(); },
        });
        return;
      }
      this.resetPicker();
    }
    this.setData({ showPicker: !this.data.showPicker });
  },

  resetPicker() {
    const expected = this.expectedDevices();
    const seen = {};
    const cats = [];
    expected.forEach((d) => {
      if (!d.category || seen[d.category]) return;
      seen[d.category] = true;
      cats.push({ value: d.category, label: labels.categoryLabel(d.category) });
    });
    this.setData({
      pickerCats: cats, pickerCatIndex: -1,
      pickerModels: [], pickerModelIndex: -1,
      pickerSns: [], pickerSnIndex: -1,
    });
  },

  onPickCategory(e) {
    if (!this.ensureEditable()) return;
    const idx = Number(e.detail.value);
    const chosen = this.data.pickerCats[idx];
    if (!chosen) return;
    const expected = this.expectedDevices().filter((d) => d.category === chosen.value);
    const seen = {};
    const models = [];
    expected.forEach((d) => {
      const m = d.brand_model || '';
      if (!m || seen[m]) return;
      seen[m] = true;
      models.push({ value: m, label: m });
    });
    this.setData({
      pickerCatIndex: idx,
      pickerModels: models, pickerModelIndex: -1,
      pickerSns: [], pickerSnIndex: -1,
    });
  },

  onPickModel(e) {
    if (!this.ensureEditable()) return;
    const idx = Number(e.detail.value);
    const chosen = this.data.pickerModels[idx];
    if (!chosen) return;
    const cat = this.data.pickerCats[this.data.pickerCatIndex];
    const devices = this.expectedDevices().filter(
      (d) => d.category === cat.value && (d.brand_model || '') === chosen.value
    );
    const sns = devices.map((d) => ({
      value: d.client_device_uid,
      label: d.sn || d.asset_id_text || '（无序列号）',
    }));
    this.setData({ pickerModelIndex: idx, pickerSns: sns, pickerSnIndex: -1 });
  },

  onPickSn(e) {
    if (!this.ensureEditable()) return;
    const idx = Number(e.detail.value);
    const chosen = this.data.pickerSns[idx];
    if (!chosen) return;
    this.setData({ pickerSnIndex: idx, showPicker: false });
    this.openDeviceByUid(chosen.value);
  },

  scan() {
    if (!this.ensureEditable()) return;
    wx.scanCode({
      success: (res) => {
        const code = (res.result || '').trim();
        const match = this.data.devices.find(
          (d) => (d.sn && d.sn === code) || (d.asset_id_text && d.asset_id_text === code)
        );
        if (match) {
          this.openDeviceByUid(match.client_device_uid);
        } else {
          wx.showModal({
            title: '未找到设备',
            content: `条码 ${code} 不在预期清单中，作为新设备登记？`,
            success: (r) => {
              if (r.confirm) this.addDevice(code);
            },
          });
        }
      },
    });
  },

  openDevice(e) {
    if (!this.ensureEditable()) return;
    this.openDeviceByUid(e.currentTarget.dataset.uid);
  },

  openDeviceByUid(uid) {
    wx.navigateTo({ url: `/pages/device-verify/device-verify?id=${this.data.id}&uid=${uid}` });
  },

  addDevice(code) {
    if (!this.ensureEditable()) return;
    const sn = typeof code === 'string' ? code : '';
    const query = sn ? `&sn=${encodeURIComponent(sn)}` : '';
    wx.navigateTo({ url: `/pages/device-verify/device-verify?id=${this.data.id}&new=1${query}` });
  },

  // Show/hide the detail-column chooser panel.
  toggleCols() {
    this.setData({ showCols: !this.data.showCols });
  },

  onToggleCol(e) {
    const key = e.currentTarget.dataset.key;
    const stored = wx.getStorageSync(COLUMN_PREF_KEY) || {};
    stored[key] = !!e.detail.value;
    wx.setStorageSync(COLUMN_PREF_KEY, stored);
    this.setData({ colPrefs: loadColumnPrefs() });
  },

  // 完成并提交: flush the queue, then refresh the inspection and only claim
  // success when the server reports it submitted.
  async finishAndSubmit() {
    wx.showLoading({ title: '提交中…' });
    let result;
    try {
      result = await sync.flush();
    } catch (err) {
      wx.hideLoading();
      wx.showToast({ title: '提交失败，请重试', icon: 'none' });
      return;
    }
    wx.hideLoading();
    if (result.remaining > 0 || result.failed > 0) {
      wx.showToast({
        title: result.networkHeld ? '网络不可用，改动已保存待同步' : `${result.remaining} 项未同步，请重试`,
        icon: 'none',
      });
      this.setData({ showSyncModal: true });
      return;
    }
    try {
      const detail = await request.request(`/inspections/${this.data.id}/`);
      db.setInspection(this.data.id, detail);
      this.setData({ inspection: detail, devices: detail.devices || [], offline: false });
      this.computeCounts();
      if (detail && detail.status === 'submitted') {
        wx.showToast({ title: '已提交', icon: 'success' });
        setTimeout(() => wx.reLaunch({ url: '/pages/inspections/inspections' }), 800);
        return;
      }
      wx.showToast({ title: '尚未签字，请先完成签字确认', icon: 'none' });
      setTimeout(() => wx.navigateTo({ url: `/pages/signoff/signoff?id=${this.data.id}` }), 800);
    } catch (err) {
      wx.showToast({ title: '已同步，状态刷新失败，请稍后重试', icon: 'none' });
    }
  },

  onSyncModalClose() {
    this.setData({ showSyncModal: false });
    this.load();
  },

  onSynced() {
    this.load();
  },

  goHome() {
    wx.reLaunch({ url: '/pages/inspections/inspections' });
  },

  goPage(e) {
    const page = e.currentTarget.dataset.page;
    wx.navigateTo({ url: `/pages/${page}/${page}?id=${this.data.id}` });
  },
});
