import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

// Phone-number authorization is the only visible login entry; the silent
// wx.login leg stays because the phone flow (and stored-token auto-enter) needs it.

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const wxml = read('./index.wxml');
const js = read('./index.js');

describe('phone-only login entry', () => {
  it('offers the phone-number button as the only login entry', () => {
    expect(wxml).not.toContain('微信登录');
    expect(wxml).not.toContain('class="btn login-btn"');
    expect(wxml).toContain('phone-login-btn');
    expect(wxml).toContain('open-type="getPhoneNumber"');
    expect(wxml).toContain('手机号登录');
  });

  it('keeps the silent wx.login leg for the phone flow and auto-enter', () => {
    expect(js).toContain('async doLogin()');
    expect(js).toContain('auth.isLoggedIn()');
    expect(js).toContain('async loginWithCode()');
  });

  it('denial copy points back at the phone button, not the removed WeChat button', () => {
    expect(js).not.toContain('可改用微信登录');
    expect(js).toContain('已取消手机号授权，可重新点击「手机号登录」。');
    expect(js).toContain('手机号授权失败，可重新点击「手机号登录」。');
  });
});
