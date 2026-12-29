// Login / first-launch binding. Two entry points:
//   - email + password (TOTP code when the account has 2FA enabled)
//   - phone number typed manually (passwordless; temporary until the MP is certified)
// A WeChat account already bound to a user is logged in silently on launch.
const auth = require('../../utils/auth');

Page({
  data: {
    stage: 'loading', // loading | name | twofa | profile
    lookupMode: 'email', // email | phone
    identifier: '',
    password: '',
    twofaToken: '',
    englishName: '',
    username: '',
    profileChineseName: '',
    profilePhone: '',
    loading: false,
    error: '',
  },

  onShow() {
    const app = getApp();
    if (app && app.globalData && app.globalData.versionBlocked) app.showVersionBlockedModal();
  },

  onLoad() {
    const app = getApp();
    if (app && app.globalData && app.globalData.versionBlocked) {
      app.showVersionBlockedModal();
      return;
    }
    // Try a silent login; if the openid is already bound, skip straight to the list.
    auth
      .seamlessLogin()
      .then((result) => this.handleSeamless(result))
      .catch((err) => this.setData({
        stage: 'name',
        error: this.describeError(err, '无法连接服务器，请稍后重试'),
      }));
  },

  handleSeamless(result) {
    if (!result) {
      this.setData({ stage: 'name' });
      return;
    }
    if (result.twoFactorRequired) {
      this.goTwoFactor(result);
      return;
    }
    this.afterAuth(result);
  },

  onSetMode(e) {
    this.setData({
      lookupMode: e.currentTarget.dataset.mode,
      identifier: '',
      password: '',
      error: '',
    });
  },

  onInput(e) {
    this.setData({ [e.currentTarget.dataset.field]: e.detail.value, error: '' });
  },

  async onEmailLogin() {
    const email = (this.data.identifier || '').trim();
    const password = this.data.password || '';
    if (!email) {
      this.setData({ error: '请输入邮箱' });
      return;
    }
    if (!password) {
      this.setData({ error: '请输入密码' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const res = await auth.loginByEmail(email, password);
      this.handleCredentialResult(res);
    } catch (err) {
      this.setData({ error: this.describeError(err, '登录失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  async onPhoneLogin() {
    const phone = (this.data.identifier || '').trim();
    if (!phone) {
      this.setData({ error: '请输入手机号' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const res = await auth.loginByPhone(phone);
      this.handleCredentialResult(res);
    } catch (err) {
      this.setData({ error: this.describeError(err, '手机号登录失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  handleCredentialResult(res) {
    if (res && res.twoFactorRequired) {
      this.goTwoFactor(res);
      return;
    }
    this.afterAuth(res.user);
  },

  goTwoFactor(res) {
    this.setData({
      stage: 'twofa',
      username: res.username || '',
      englishName: res.englishName || '',
      twofaToken: '',
      password: '',
      error: '',
    });
  },

  async onSubmitTwoFa() {
    const token = (this.data.twofaToken || '').trim();
    if (!token) {
      this.setData({ error: '请输入验证码' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const user = await auth.submitTwoFactor(token);
      this.afterAuth(user);
    } catch (err) {
      this.setData({ error: this.describeError(err, '验证失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  onBackToName() {
    this.setData({ stage: 'name', password: '', error: '' });
  },

  // Phone-created accounts have no contact details yet, so collect the
  // Chinese name and phone once before entering the list.
  afterAuth(user) {
    if (auth.needsProfile(user)) {
      this.setData({
        stage: 'profile',
        profileChineseName: user.chinese_name || '',
        profilePhone: user.phone_number || '',
        error: '',
      });
      return;
    }
    this.goList();
  },

  async onSaveProfile() {
    const chineseName = (this.data.profileChineseName || '').trim();
    if (!chineseName) {
      this.setData({ error: '请填写中文名' });
      return;
    }
    const phone = (this.data.profilePhone || '').trim();
    if (!phone) {
      this.setData({ error: '请输入手机号' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      await auth.completeProfile({ chinese_name: chineseName, phone });
      this.goList();
    } catch (err) {
      this.setData({ error: this.describeError(err, '保存失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  goList() {
    wx.reLaunch({ url: '/pages/inspections/inspections' });
  },

  describeError(err, fallback) {
    if (err && err.networkError) return '无法连接服务器，请稍后重试';
    if (err && err.message === 'NETWORK_ERROR') return '无法连接服务器，请稍后重试';
    return (err && err.data && err.data.error) || fallback;
  },
});
