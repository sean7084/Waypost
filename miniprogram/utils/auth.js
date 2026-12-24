// Authentication: WeChat seamless login + first-launch binding to a staff account.
// Login options on the login page: email + password, phone number (typed manually).
const request = require('./request');

const USER_KEY = 'mp_user';

function getUser() {
  return wx.getStorageSync(USER_KEY) || null;
}
function setUser(user) {
  if (user) wx.setStorageSync(USER_KEY, user);
}
function clearSession() {
  request.clearTokens();
  wx.removeStorageSync(USER_KEY);
}

function wxLoginCode() {
  return new Promise((resolve, reject) => {
    wx.login({
      success: (res) => (res.code ? resolve(res.code) : reject(new Error('NO_CODE'))),
      fail: reject,
    });
  });
}

// Shared shape of every credential endpoint: either tokens + user, or a
// two-factor challenge that is completed through submitTwoFactor().
function absorbAuthResult(data) {
  if (data && data.two_factor_required && !data.access) {
    return {
      twoFactorRequired: true,
      username: data.username || '',
      englishName: data.english_name || '',
    };
  }
  request.setTokens(data.access, data.refresh);
  setUser(data.user);
  return { user: data.user };
}

// Returns the user when the openid is already bound, a 2FA marker when the
// bound account has 2FA enabled, or null when the client should show the login screen.
async function seamlessLogin() {
  const code = await wxLoginCode();
  const data = await request.request('/auth/wechat/login/', {
    method: 'POST',
    data: { code },
    auth: false,
  });
  if (!data || !data.bound) return null;
  if (data.two_factor_required) {
    return {
      twoFactorRequired: true,
      username: data.username || '',
      englishName: data.english_name || '',
    };
  }
  request.setTokens(data.access, data.refresh);
  setUser(data.user);
  return data.user;
}

// Email + password (+ TOTP when enabled) login.
async function loginByEmail(email, password) {
  const code = await wxLoginCode();
  const data = await request.request('/auth/wechat/email-login/', {
    method: 'POST',
    data: { code, email, password },
    auth: false,
  });
  return absorbAuthResult(data);
}

// Passwordless login by phone number. The number is typed manually for now
// (temporary until the mini program is certified and getPhoneNumber returns).
async function loginByPhone(phone) {
  const code = await wxLoginCode();
  const data = await request.request('/auth/wechat/phone-login/', {
    method: 'POST',
    data: { code, phone },
    auth: false,
  });
  return absorbAuthResult(data);
}

// Complete a two-factor challenge with a fresh wx.login code and a TOTP or
// backup token. Returns the signed-in user.
async function submitTwoFactor(token) {
  const code = await wxLoginCode();
  const data = await request.request('/auth/wechat/2fa/', {
    method: 'POST',
    data: { code, token },
    auth: false,
  });
  request.setTokens(data.access, data.refresh);
  setUser(data.user);
  return data.user;
}

// Reuse a cached session when present, otherwise try a silent WeChat login.
async function ensureSession() {
  if (request.getAccess() && getUser()) return getUser();
  return seamlessLogin();
}

// A phone-created account has no contact details yet, so the client collects
// them once after binding.
function needsProfile(user) {
  if (!user) return false;
  return !(user.chinese_name || '').trim() || !(user.phone_number || '').trim();
}

// Fill in the signed-in engineer's own blank details. The call is safe to repeat.
async function completeProfile(payload) {
  const data = await request.request('/auth/wechat/profile/', { method: 'POST', data: payload });
  if (data && data.user) setUser(data.user);
  return data;
}

module.exports = {
  getUser, setUser, clearSession, seamlessLogin, loginByEmail, loginByPhone,
  submitTwoFactor, ensureSession, needsProfile, completeProfile,
};
