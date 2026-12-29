// App entry. Attempts a silent WeChat login on launch; pages handle the
// "not yet bound" case by routing to the bind/login screen.
//
// Forced updates have two layers: wx.getUpdateManager() (WeChat's native
// package update) and the backend /inspections/client-config minimum-version
// gate, which sets globalData.versionBlocked for pages to re-show the modal.
const auth = require('./utils/auth');
const request = require('./utils/request');
const env = require('./config/env');
const { isVersionBelow } = require('./utils/version');

const CLIENT_CONFIG_PATH = '/inspections/client-config';

function createUpdateManager(app) {
  if (typeof wx === 'undefined' || typeof wx.getUpdateManager !== 'function') return null;
  try {
    const manager = wx.getUpdateManager();
    manager.onCheckForUpdate(() => {});
    manager.onUpdateReady(() => {
      app.updateReady = true;
      wx.showModal({
        title: '更新提示',
        content: '新版本已经准备好，是否重启应用？',
        showCancel: false,
        confirmText: '立即更新',
        success: () => {
          try {
            manager.applyUpdate();
          } catch (_e) {
            // Best-effort: the next cold start boots the downloaded package anyway.
          }
        },
      });
    });
    manager.onUpdateFailed(() => {
      wx.showModal({
        title: '更新提示',
        content: '新版本下载失败，请删除当前小程序后重新搜索打开。',
        showCancel: false,
        confirmText: '知道了',
      });
    });
    return manager;
  } catch (_e) {
    return null;
  }
}

App({
  onLaunch() {
    this.updateReady = false;
    this.updateManager = createUpdateManager(this);
    this.checkVersionGate();
    auth.ensureSession().catch(() => {
      // Silent login failed (offline or unbound). Pages will prompt as needed.
    });
  },

  // Network/backend errors and an unset min_version never block launch; only an
  // explicit force_update policy does.
  checkVersionGate() {
    return request
      .request(CLIENT_CONFIG_PATH, { method: 'GET', auth: false })
      .then((config) => {
        const payload = config && typeof config === 'object' ? config : {};
        const minVersion = String(payload.min_version || '').trim();
        const forceUpdate = Boolean(payload.force_update);
        if (forceUpdate && isVersionBelow(env.VERSION, minVersion)) {
          this.globalData.versionBlocked = true;
          this.showVersionBlockedModal();
          return true;
        }
        return false;
      })
      .catch(() => false);
  },

  showVersionBlockedModal() {
    wx.showModal({
      title: '版本过低',
      content: '当前版本过低，请更新到最新版本后使用。',
      showCancel: false,
      confirmText: '立即更新',
      success: () => {
        if (this.updateReady && this.updateManager && typeof this.updateManager.applyUpdate === 'function') {
          try {
            this.updateManager.applyUpdate();
            return;
          } catch (_e) {
            // Fall through to the manual re-open instructions.
          }
        }
        wx.showModal({
          title: '版本过低',
          content: '请删除当前小程序后重新搜索打开，获取最新版本。',
          showCancel: false,
          confirmText: '知道了',
        });
      },
    });
  },

  globalData: {
    userInfo: null,
    versionBlocked: false,
  },
});
