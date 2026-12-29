// 泓问 homepage: browse-first intro + sample Q&A, with login as a voluntary
// action (wx.login -> /auth/wx_login -> chat).
//
// WeChat review requires that a visitor can browse and experience the service
// before any authorization is requested, so a first-time visitor is never sent
// through a login gate: the intro and the samples are static client content
// (pages/index/samples.js) and login happens only when the button is tapped.
// Phone and profile authorization are optional and live on the chat page.
const api = require('../../utils/api');
const auth = require('../../utils/auth');
const samples = require('./samples');

function wxLoginCode() {
  return new Promise((resolve, reject) => {
    wx.login({ success: resolve, fail: reject });
  });
}

Page({
  data: {
    loading: false,
    navigating: false,
    loggedOut: false,
    loginPrompt: '手机号登录后可使用完整问答服务。',
    statusError: '',
    scopeTitle: samples.SCOPE_TITLE,
    scopeSub: samples.SCOPE_SUB,
    aiNotice: samples.AI_NOTICE,
    sampleHint: samples.SAMPLE_HINT,
    features: samples.FEATURES,
    sampleMessages: samples.SAMPLE_MESSAGES,
  },

  onShow() {
    const app = getApp();
    if (app && app.globalData && app.globalData.versionBlocked) app.showVersionBlockedModal();
  },

  onLoad(options) {
    const app = getApp();
    if (app && app.globalData && app.globalData.versionBlocked) {
      app.showVersionBlockedModal();
      return;
    }
    if (options && options.loggedOut === '1') {
      this.setData({
        loggedOut: true,
        loginPrompt: '已退出登录。可重新登录，或继续浏览本页介绍与示例。',
      });
      return;
    }
    // A stored session means this device already chose to log in, so entering
    // the chat is not a forced authorization. New visitors stay here.
    if (auth.isLoggedIn()) this.doLogin();
  },

  // Surface the backend's `detail` (string or DRF error list) instead of a
  // generic failure, so a disabled account or a bad code is actionable.
  resolveStatusError(error, fallback = '登录失败，请重试。') {
    const payload = error && typeof error === 'object' ? error.data : null;
    if (payload && Array.isArray(payload.detail) && payload.detail.length) {
      const first = payload.detail[0] || {};
      if (first.msg) return String(first.msg);
      if (first.message) return String(first.message);
    }
    if (payload && typeof payload.detail === 'string' && payload.detail.trim()) return payload.detail.trim();
    if (payload && typeof payload.error === 'string' && payload.error.trim()) return payload.error.trim();
    if (payload && typeof payload.message === 'string' && payload.message.trim()) return payload.message.trim();
    if (error && typeof error.errMsg === 'string' && error.errMsg.trim()) return error.errMsg.trim();
    if (error && typeof error.message === 'string' && error.message.trim()) return error.message.trim();
    const statusCode = Number(error && error.statusCode);
    if (statusCode) return `请求失败 (${statusCode})`;
    return fallback;
  },

  async doLogin() {
    this.setData({ loading: true, navigating: false, statusError: '' });
    try {
      const res = await this.loginWithCode();
      this.setData({ loading: false });
      this.finishLogin(res);
    } catch (e) {
      this.reportLoginFailure(e);
    }
  },

  // The visible login entry: the native phone-number authorization.
  // Identity is still the WeChat openid - /auth/get-phone is Bearer-authenticated,
  // so the wx.login leg has to run first and the phone number is attached to the
  // account it creates. Refusing creates no session at all and keeps the visitor
  // on this page.
  async onPhoneLogin(e) {
    const detail = e && e.detail ? e.detail : {};
    if (detail.errMsg !== 'getPhoneNumber:ok') {
      const denied = String(detail.errMsg || '').indexOf('deny') >= 0;
      this.setData({
        loading: false,
        statusError: denied ? '已取消手机号授权，可重新点击「手机号登录」。' : '手机号授权失败，可重新点击「手机号登录」。',
      });
      return;
    }

    this.setData({ loading: true, navigating: false, statusError: '' });
    try {
      const res = await this.loginWithCode();
      auth.storeSession(res);
      this.syncAppSession();
      let activeRes = res;
      try {
        const phoneRes = await api.getPhone({ code: detail.code });
        // An attested phone may have merged this login into an existing account; the
        // response then re-mints the session for the survivor.
        if (auth.storePhoneResult(phoneRes)) activeRes = phoneRes;
        auth.setHasPhone(true);
        this.syncAppSession();
      } catch (_e) {
        // The number is a contact convenience, not a precondition for chatting.
        wx.showToast({ title: '手机号未附加', icon: 'none' });
      }
      this.setData({ loading: false });
      this.finishLogin(activeRes);
    } catch (err) {
      this.reportLoginFailure(err);
    }
  },

  async loginWithCode() {
    const loginRes = await wxLoginCode();
    if (!loginRes || !loginRes.code) throw new Error('微信登录未返回有效 code');
    return api.wxLogin(loginRes.code);
  },

  reportLoginFailure(error) {
    console.error('[hongwen] login failed', error);
    this.setData({
      loading: false,
      navigating: false,
      loginPrompt: '登录失败，可重新登录，或继续浏览本页介绍与示例。',
      statusError: this.resolveStatusError(error),
    });
  },

  syncAppSession() {
    const app = getApp();
    if (app && typeof app.syncSession === 'function') app.syncSession();
  },

  finishLogin(data) {
    auth.storeSession(data);
    this.syncAppSession();
    this.setData({ loading: false, navigating: true });
    // redirectTo (not navigateTo): leaving the spent login page on the stack
    // would give the back button a dead end.
    wx.redirectTo({
      url: '/pages/chat/chat',
      fail: (err) => {
        console.error('[hongwen] navigate to chat failed', err);
        this.setData({ navigating: false, statusError: '进入聊天失败，请重试。' });
      },
    });
  },
});
