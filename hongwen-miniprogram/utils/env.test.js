import { describe, it, expect, afterEach } from 'vitest';
import { createRequire } from 'node:module';

// config/env.js resolves its exports through a dev-only storage hook, because
// that is the only channel the DevTools automator shares with the app's own
// module instances. These tests pin the hook's contract: in dev it switches all
// three exports together and falls back whenever the override is unusable; in a
// prod build (the hand flip used for preview/upload) it must be completely inert.
const require = createRequire(import.meta.url);
const env = require('../config/env.js');

const DEV_BASE = 'http://127.0.0.1:8000/api/v1/hongwen';
const PROD_BASE = 'https://waypost.istore-tech.cn/api/v1/hongwen';
const isDev = env.ENV === 'dev';
const defaultBase = isDev ? DEV_BASE : PROD_BASE;
const originOf = (base) => base.replace(/\/api\/v1\/hongwen$/, '');

function useStorage(values) {
  const store = new Map(Object.entries(values));
  globalThis.wx = {
    getStorageSync: (key) => (store.has(key) ? store.get(key) : ''),
    setStorageSync: (key, value) => store.set(key, value),
  };
  return store;
}

const originalWx = globalThis.wx;

afterEach(() => {
  globalThis.wx = originalWx;
});

describe('config/env harness hook', () => {
  it('is inert without a wx runtime', () => {
    delete globalThis.wx;
    expect(env.API_BASE).toBe(defaultBase);
    expect(env.API_ORIGIN).toBe(originOf(defaultBase));
  });

  it.skipIf(!isDev)('moves API_BASE, API_ORIGIN and REFRESH_URL together', () => {
    useStorage({ HARNESS_API_BASE: 'http://127.0.0.1:8001/api/v1/hongwen' });
    expect(env.API_BASE).toBe('http://127.0.0.1:8001/api/v1/hongwen');
    expect(env.API_ORIGIN).toBe('http://127.0.0.1:8001');
    expect(env.REFRESH_URL).toBe('http://127.0.0.1:8001/api/v1/auth/token/refresh/');
  });

  it.skipIf(isDev)('ignores the override entirely in a prod build', () => {
    useStorage({ HARNESS_API_BASE: 'http://127.0.0.1:8001/api/v1/hongwen' });
    expect(env.API_BASE).toBe(PROD_BASE);
    expect(env.API_ORIGIN).toBe(originOf(PROD_BASE));
    expect(env.REFRESH_URL).toBe(`${originOf(PROD_BASE)}/api/v1/auth/token/refresh/`);
  });

  it('ignores an empty or non-string override', () => {
    const base = env.API_BASE;
    useStorage({ HARNESS_API_BASE: '' });
    expect(env.API_BASE).toBe(base);
    useStorage({ HARNESS_API_BASE: 8001 });
    expect(env.API_BASE).toBe(base);
  });

  it('survives a storage layer that throws', () => {
    globalThis.wx = {
      getStorageSync() {
        throw new Error('storage unavailable');
      },
    };
    expect(env.API_BASE).toBe(defaultBase);
  });
});
