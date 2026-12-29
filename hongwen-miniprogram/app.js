// App entry for 泓问.
//
// Login is driven by pages/index (wx.login -> /auth/wx_login); the app object
// only restores the stored profile so any page can read getApp().globalData
// without touching storage itself. Token refresh / expiry is handled centrally
// by utils/request.js.
//
// Forced updates are two-layered:
//   1. wx.getUpdateManager() checks/downloads a new package in the background
//      and prompts a restart once ready (WeChat's native release channel).
//   2. The backend /client-config policy sets globalData.versionBlocked when
//      this build is below min_version, so pages re-show a blocking modal and
//      skip business loading until the client is upgraded.
const api = require('./utils/api');
const auth = require('./utils/auth');
const env = require('./config/env');
const { isVersionBelow } = require('./utils/version');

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
    this.globalData.userInfo = auth.getStoredUser();
    this.globalData.hasPhone = auth.hasPhone();
    this.updateReady = false;
    this.updateManager = createUpdateManager(this);
    this.checkVersionGate();
  },

  // Called by pages/index after a successful login.
  syncSession() {
    this.globalData.userInfo = auth.getStoredUser();
    this.globalData.hasPhone = auth.hasPhone();
  },

  // Ask the backend whether this build is still allowed. Network/backend errors
  // (and an unset min_version) never block launch; only an explicit
  // force_update policy does.
  checkVersionGate() {
    return api
      .getClientConfig()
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
    hasPhone: false,
    versionBlocked: false,
  },
});
