import { describe, it, expect, beforeEach } from 'vitest';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);

function useStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  globalThis.wx = {
    getStorageSync: (key) => (store.has(key) ? store.get(key) : ''),
    setStorageSync: (key, value) => store.set(key, value),
    removeStorageSync: (key) => store.delete(key),
  };
  return store;
}

const auth = require('./auth.js');

describe('session storage', () => {
  beforeEach(() => {
    useStorage();
  });

  it('stores the identity but never the nickname or avatar', () => {
    const store = useStorage();
    auth.storeSession({
      status: 'new_user',
      auth_token: 'access',
      refresh: 'refresh',
      user: { user_id: 'u-1', external_id: 'wx_abc', nickname: '微信用户', avatar: 'https://example.test/a.png' },
    });
    expect(store.get('auth_token')).toBe('access');
    expect(store.get('refresh_token')).toBe('refresh');
    expect(store.get('user_id')).toBe('u-1');
    expect(store.get('external_id')).toBe('wx_abc');
    expect(store.get('external_user_id')).toBe('wx_abc');
    expect(store.has('nickname')).toBe(false);
    expect(store.has('avatar')).toBe(false);
  });

  it('isLoggedIn follows the access token only', () => {
    expect(auth.isLoggedIn()).toBe(false);
    auth.storeSession({ auth_token: 'access', user: { user_id: 'u-1' } });
    expect(auth.isLoggedIn()).toBe(true);
  });

  it('getStoredUser needs a user id', () => {
    useStorage({ nickname: 'leftover' });
    expect(auth.getStoredUser()).toBeNull();
    useStorage({ user_id: 'u-1', external_user_id: 'wx_abc' });
    expect(auth.getStoredUser()).toEqual({ user_id: 'u-1', external_user_id: 'wx_abc' });
  });

  it('clearSession removes tokens, identity and the phone flag', () => {
    const store = useStorage();
    auth.storeSession({ auth_token: 'a', refresh: 'r', user: { user_id: 'u-1', external_id: 'wx_abc' } });
    auth.setHasPhone(true);
    expect(auth.hasPhone()).toBe(true);
    auth.clearSession();
    expect([...store.keys()]).toEqual([]);
    expect(auth.isLoggedIn()).toBe(false);
    expect(auth.hasPhone()).toBe(false);
  });

  it('storePhoneResult stores a merged session and ignores the plain phone response', () => {
    const store = useStorage();
    expect(auth.storePhoneResult({ status: 'success', phone: '13800138000' })).toBe(false);
    expect(store.size).toBe(0);
    expect(auth.isLoggedIn()).toBe(false);

    const merged = { status: 'ok', merged: true, auth_token: 'a2', refresh: 'r2',
      user: { user_id: 'u-2', external_id: 'sean.liu' } };
    expect(auth.storePhoneResult(merged)).toBe(true);
    expect(store.get('auth_token')).toBe('a2');
    expect(store.get('user_id')).toBe('u-2');
    expect(auth.isLoggedIn()).toBe(true);
    expect(auth.getStoredUser().external_id).toBe('sean.liu');
  });
});
