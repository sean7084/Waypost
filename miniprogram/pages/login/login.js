// Login / first-launch binding. Three entry points:
//   - email + password (TOTP code when the account has 2FA enabled)
//   - phone number via WeChat getPhoneNumber (passwordless)
//   - invite code -> lookup -> confirm English name -> password -> bind
// A WeChat account already bound to a user is logged in silently on launch.
const auth = require('../../utils/auth');

Page({
  data: {
    stage: 'loading', // loading | name | pick | confirm | twofa | profile
    lookupMode: 'email', // email | phone | invite
    identifier: '',
    password: '',
    twofaToken: '',
    matches: [],
    englishName: '',
    username: '',
    profileChineseName: '',
    loading: false,
    error: '',
  },

  onLoad() {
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

  async onGetPhone(e) {
    const phoneCode = e && e.detail && e.detail.code;
    if (!phoneCode) {
      this.setData({ error: this.describePhoneAuth(e) });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const res = await auth.loginByPhone(phoneCode);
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

  // Resolve the invite code to the engineer's English name.
  async onLookup() {
    const value = (this.data.identifier || '').trim();
    if (!value) {
      this.setData({ error: '请输入邀请码' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const res = await auth.lookup({ invite_code: value });
      const matches = (res && res.matches) || [];
      if (!matches.length) {
        this.setData({ error: '未找到该邀请码，请联系管理员' });
        return;
      }
      if (matches.length === 1) {
        this.setData({
          englishName: matches[0].english_name,
          username: matches[0].username,
          stage: 'confirm',
        });
      } else {
        this.setData({ matches, stage: 'pick' });
      }
    } catch (err) {
      this.setData({ error: this.describeError(err, '查询失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  onPickMatch(e) {
    const m = this.data.matches[e.currentTarget.dataset.index];
    if (m) {
      this.setData({ englishName: m.english_name, username: m.username, stage: 'confirm', error: '' });
    }
  },

  onBackToName() {
    this.setData({ stage: 'name', password: '', error: '' });
  },

  async onInviteBind() {
    const inviteCode = (this.data.identifier || '').trim();
    if (!inviteCode) {
      this.setData({ error: '邀请码已失效，请返回重试' });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      const res = await auth.bindByInvite(inviteCode);
      this.handleCredentialResult(res);
    } catch (err) {
      this.setData({ error: this.describeError(err, '绑定失败，请重试') });
    } finally {
      this.setData({ loading: false });
    }
  },

  // Invite-code accounts are created with no contact details, so collect the
  // Chinese name and the WeChat-attested phone once before entering the list.
  afterAuth(user) {
    if (auth.needsProfile(user)) {
      this.setData({
        stage: 'profile',
        profileChineseName: user.chinese_name || '',
        error: '',
      });
      return;
    }
    this.goList();
  },

  async onGetProfilePhone(e) {
    const chineseName = (this.data.profileChineseName || '').trim();
    if (!chineseName) {
      this.setData({ error: '请填写中文名' });
      return;
    }
    const phoneCode = e && e.detail && e.detail.code;
    if (!phoneCode) {
      this.setData({ error: this.describePhoneAuth(e) });
      return;
    }
    this.setData({ loading: true, error: '' });
    try {
      await auth.completeProfile({ chinese_name: chineseName, phone_code: phoneCode });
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

  describePhoneAuth(e) {
    const msg = ((e && e.detail) || {}).errMsg || '';
    if (/deny|cancel/i.test(msg)) return '已取消手机号授权';
    if (/no permission|not permission/i.test(msg)) {
      return '小程序未获得手机号权限（需企业主体认证），请联系管理员';
    }
    if (msg) return `手机号授权失败：${msg}`;
    return '未授权手机号，请重试';
  },

  describeError(err, fallback) {
    if (err && err.networkError) return '无法连接服务器，请稍后重试';
    if (err && err.message === 'NETWORK_ERROR') return '无法连接服务器，请稍后重试';
    return (err && err.data && err.data.error) || fallback;
  },
});
