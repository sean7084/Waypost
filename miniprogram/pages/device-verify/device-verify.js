// Device verification: category-driven capture fields + photos, saved to the
// offline queue (idempotent per client_device_uid) and auto-synced right away.
// Identity fields (category / model / usage) are pickers; intact_asset_tag is
// a 是/否 tap control; SN / Asset ID accept 1D barcode scans.
const db = require('../../utils/db');
const queue = require('../../utils/queue');
const request = require('../../utils/request');
const labels = require('../../utils/labels');
const image = require('../../utils/image');
const sync = require('../../utils/sync');

const OTHER = '其他';
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const PHOTO_FIELDS = ['overall_photo', 'serial_photo'];

Page({
  data: {
    id: '',
    uid: '',
    isNew: false,
    device: {},
    fields: {},
    captureFields: [],
    requiredFlags: {},
    fieldLabels: labels.FIELD_LABELS,
    pickerRanges: {},
    pickerIndex: {},
    otherMode: {},
    categoryOptions: [],
    categoryIndex: -1,
    modelOptions: [],
    modelIndex: -1,
    modelOtherMode: false,
    usageOptions: [],
    usageIndex: -1,
    overallPhoto: '',
    serialPhoto: '',
  },

  onLoad(query) {
    this.init(query);
  },

  async init(query) {
    const id = query.id;
    const cached = db.getInspection(id);
    if (cached && cached.status === 'submitted') {
      wx.showToast({ title: '该巡检已提交，不可修改', icon: 'none' });
      setTimeout(() => wx.navigateBack(), 600);
      return;
    }
    // Pickers + required readings come from the checklist; fetch it when the
    // offline cache is empty so connected engineers get the structured form too.
    let checklist = db.getChecklist();
    if (!checklist) {
      try {
        checklist = await request.request('/inspections/checklist/');
        db.setChecklist(checklist);
      } catch (err) {
        checklist = {};
      }
    }
    checklist = checklist || {};
    this.checklist = checklist;
    let device = {};
    let uid = query.uid || '';
    const isNew = query.new === '1';

    if (isNew) {
      uid = uid || `new-${queue.uid()}`;
      device = {
        client_device_uid: uid,
        sn: query.sn ? decodeURIComponent(query.sn) : '',
        is_new_device: true,
        category: '',
        brand_model: '',
        usage: '',
      };
    } else {
      const lookup = (insp) => {
        const list = (insp && insp.devices) || [];
        return list.find((d) => d.client_device_uid === query.uid) || null;
      };
      let found = lookup(cached);
      if (!found) {
        try {
          const fresh = await request.request(`/inspections/${id}/`);
          db.setInspection(id, fresh);
          found = lookup(fresh);
        } catch (err) {
          // offline: fall through to the guard below
        }
      }
      if (!found) {
        wx.showToast({ title: '设备不在离线清单中，请先下载离线数据', icon: 'none' });
        setTimeout(() => wx.navigateBack(), 600);
        return;
      }
      device = found;
      uid = device.client_device_uid || uid;
    }

    const cat = this.buildCategoryOptions(device.category || '');
    const model = this.buildModelOptions(id, device.category || '', device.brand_model || '');
    const usage = this.buildUsageOptions(device.usage || '');
    const capture = this.buildCapture(device.category || '', device, checklist);
    this.setData({
      id,
      uid,
      isNew,
      device,
      ...capture,
      categoryOptions: cat.options,
      categoryIndex: cat.index,
      modelOptions: model.options,
      modelIndex: model.index,
      modelOtherMode: model.otherMode,
      usageOptions: usage.options,
      usageIndex: usage.index,
    });
  },

  buildCategoryOptions(current) {
    const checklist = this.checklist || {};
    const captureMap = checklist.capture_fields || {};
    const values = (checklist.category_options || Object.keys(captureMap)).slice();
    if (current && values.indexOf(current) < 0) values.push(current);
    const options = values.map((v) => ({ value: v, label: labels.categoryLabel(v) }));
    return { options, index: current ? values.indexOf(current) : -1 };
  },

  buildModelOptions(inspectionId, category, current) {
    const cached = db.getInspection(inspectionId);
    const devices = (cached && cached.devices) || [];
    const seen = {};
    const values = [];
    devices.forEach((d) => {
      if (d.is_new_device) return;
      if ((d.category || '') !== category) return;
      const m = d.brand_model || '';
      if (!m || seen[m]) return;
      seen[m] = true;
      values.push(m);
    });
    const options = values.map((v) => ({ value: v, label: v }));
    options.push({ value: OTHER, label: OTHER });
    let index = 0;
    let otherMode = false;
    if (current) {
      const found = values.indexOf(current);
      if (found >= 0) {
        index = found;
      } else {
        index = options.length - 1;
        otherMode = true;
      }
    }
    return { options, index, otherMode };
  },

  buildUsageOptions(current) {
    const checklist = this.checklist || {};
    const values = (checklist.usage_options || []).slice();
    if (current && values.indexOf(current) < 0) values.push(current);
    const options = values.map((v) => ({ value: v, label: labels.usageLabel(v) }));
    return { options, index: current ? values.indexOf(current) : -1 };
  },

  buildCapture(category, seed, checklist) {
    const captureMap = checklist.capture_fields || {};
    const optionsMap = checklist.field_options || {};
    const requiredMap = checklist.required_fields || {};
    const captureFields =
      captureMap[category] ||
      checklist.default_capture_fields ||
      ['intact_asset_tag', 'comment', 'overall_photo', 'serial_photo'];
    const requiredFields = requiredMap[category] || checklist.default_required_fields || [];
    const requiredFlags = {};
    requiredFields.forEach((f) => {
      requiredFlags[f] = true;
    });

    const fields = {};
    captureFields.forEach((f) => {
      if (PHOTO_FIELDS.indexOf(f) > -1) return;
      fields[f] = f === 'is_company_phone' ? !!seed[f] : seed[f] || '';
    });

    // Dropdown pickers: range = configured options + an "Other" escape hatch.
    const pickerRanges = {};
    const pickerIndex = {};
    const otherMode = {};
    captureFields.forEach((f) => {
      const opts = optionsMap[f];
      if (!opts) return;
      const range = opts.concat([OTHER]);
      pickerRanges[f] = range;
      const cur = fields[f];
      let idx = cur ? range.indexOf(cur) : -1;
      if (cur && idx === -1) {
        otherMode[f] = true;
        idx = range.length - 1;
      }
      pickerIndex[f] = idx >= 0 ? idx : 0;
    });

    return { captureFields, requiredFlags, fields, pickerRanges, pickerIndex, otherMode };
  },

  onCategoryChange(e) {
    const idx = Number(e.detail.value);
    const chosen = this.data.categoryOptions[idx];
    if (!chosen) return;
    const device = { ...this.data.device, category: chosen.value, brand_model: '' };
    const seed = { ...device, ...this.data.fields };
    const capture = this.buildCapture(chosen.value, seed, this.checklist || {});
    const model = this.buildModelOptions(this.data.id, chosen.value, '');
    this.setData({
      device,
      ...capture,
      categoryIndex: idx,
      modelOptions: model.options,
      modelIndex: model.index,
      modelOtherMode: model.otherMode,
    });
  },

  onModelChange(e) {
    const idx = Number(e.detail.value);
    const chosen = this.data.modelOptions[idx];
    if (!chosen) return;
    if (chosen.value === OTHER) {
      this.setData({ modelIndex: idx, modelOtherMode: true, 'device.brand_model': '' });
    } else {
      this.setData({ modelIndex: idx, modelOtherMode: false, 'device.brand_model': chosen.value });
    }
  },

  onUsageChange(e) {
    const idx = Number(e.detail.value);
    const chosen = this.data.usageOptions[idx];
    if (!chosen) return;
    this.setData({ usageIndex: idx, 'device.usage': chosen.value });
  },

  onField(e) {
    const key = e.currentTarget.dataset.field;
    this.setData({ [`fields.${key}`]: e.detail.value });
  },

  onIntactTag(e) {
    this.setData({ 'fields.intact_asset_tag': e.currentTarget.dataset.value });
  },

  onIdentity(e) {
    const key = e.currentTarget.dataset.field;
    this.setData({ [`device.${key}`]: e.detail.value });
  },

  // 1D barcode scan into SN / Asset ID.
  scanField(e) {
    const key = e.currentTarget.dataset.field;
    wx.scanCode({
      scanType: ['barCode', 'qrCode'],
      success: (res) => {
        const code = (res.result || '').trim();
        if (code) this.setData({ [`device.${key}`]: code });
      },
    });
  },

  onPickerChange(e) {
    const f = e.currentTarget.dataset.field;
    const range = this.data.pickerRanges[f] || [];
    const idx = Number(e.detail.value);
    const val = range[idx];
    if (val === OTHER) {
      this.setData({ [`otherMode.${f}`]: true, [`fields.${f}`]: '', [`pickerIndex.${f}`]: idx });
    } else {
      this.setData({ [`otherMode.${f}`]: false, [`fields.${f}`]: val, [`pickerIndex.${f}`]: idx });
    }
  },

  onCompanyPhone(e) {
    this.setData({ 'fields.is_company_phone': e.detail.value });
  },

  async choosePhoto(e) {
    const part = e.currentTarget.dataset.part; // overall_photo | serial_photo
    try {
      const [saved] = await image.pickPhotos({ count: 1 });
      this.setData({ [part]: saved });
    } catch (_e) {
      // user cancelled
    }
  },

  onSave() {
    const { fields, requiredFlags, fieldLabels } = this.data;
    const missing = [];
    Object.keys(requiredFlags).forEach((f) => {
      const v = fields[f];
      if (v === undefined || v === null || String(v).trim() === '') {
        missing.push(fieldLabels[f] || f);
      }
    });
    if (fields.is_company_phone && !EMAIL_RE.test(String(fields.user_email || '').trim())) {
      missing.push(fieldLabels.user_email || '使用者邮箱');
    }
    if (missing.length) {
      wx.showToast({ title: `请填写：${missing.join('、')}`, icon: 'none' });
      return;
    }

    const photos = [];
    if (this.data.overallPhoto) {
      photos.push({ part: 'overall_photo', kind: 'overall', filePath: this.data.overallPhoto, uid: queue.uid(), index: 1 });
    }
    if (this.data.serialPhoto) {
      photos.push({ part: 'serial_photo', kind: 'serial', filePath: this.data.serialPhoto, uid: queue.uid(), index: 2 });
    }

    const out = {
      ...this.data.fields,
      category: this.data.device.category || '',
      brand_model: this.data.device.brand_model || '',
      sn: this.data.device.sn || '',
      asset_id_text: this.data.device.asset_id_text || '',
      usage: this.data.device.usage || '',
    };
    if (this.data.isNew) out.is_new_device = true;

    queue.enqueue({
      type: 'device',
      inspectionId: this.data.id,
      client_device_uid: this.data.uid,
      dedupeKey: `device:${this.data.id}:${this.data.uid}`,
      fields: out,
      photos,
    });

    wx.showToast({ title: '已保存', icon: 'success' });
    sync.autoSync();
    setTimeout(() => wx.navigateBack(), 600);
  },
});
