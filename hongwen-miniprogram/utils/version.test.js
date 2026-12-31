import { readFileSync } from 'node:fs';
import { describe, it, expect } from 'vitest';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { compareVersions, isVersionBelow } = require('./version.js');
const env = require('../config/env.js');
const api = require('./api.js');

const read = (rel) => readFileSync(new URL(rel, import.meta.url), 'utf8');
const packageJson = JSON.parse(read('../package.json'));

describe('compareVersions', () => {
  it('compares numeric segments, not lexicographic strings', () => {
    expect(compareVersions('1.0.10', '1.0.9')).toBe(1);
    expect(compareVersions('1.0.9', '1.0.10')).toBe(-1);
    expect(compareVersions('1.2.0', '1.10.0')).toBe(-1);
  });

  it('returns 0 for equal or equivalent versions', () => {
    expect(compareVersions('1.0.5', '1.0.5')).toBe(0);
    expect(compareVersions('1.0', '1.0.0')).toBe(0);
    expect(compareVersions('v1.0.5', '1.0.5')).toBe(0);
    expect(compareVersions(' 1.0.5 ', '1.0.5')).toBe(0);
  });

  it('treats missing segments as zero', () => {
    expect(compareVersions('1.0', '1.0.1')).toBe(-1);
    expect(compareVersions('1.1', '1.0.9')).toBe(1);
    expect(compareVersions('', '0.0.1')).toBe(-1);
  });

  it('handles malformed segments defensively', () => {
    expect(compareVersions('1.x.5', '1.0.5')).toBe(0);
    expect(compareVersions(null, '1.0.0')).toBe(-1);
    expect(compareVersions(undefined, undefined)).toBe(0);
  });
});

describe('isVersionBelow', () => {
  it('is false when no minimum is configured', () => {
    expect(isVersionBelow('1.0.5', '')).toBe(false);
    expect(isVersionBelow('1.0.5', '   ')).toBe(false);
    expect(isVersionBelow('1.0.5', null)).toBe(false);
  });

  it('flags only a strictly lower current version', () => {
    expect(isVersionBelow('1.0.4', '1.0.5')).toBe(true);
    expect(isVersionBelow('1.0.5', '1.0.5')).toBe(false);
    expect(isVersionBelow('1.0.6', '1.0.5')).toBe(false);
  });
});

describe('client version integrity', () => {
  it('env.VERSION matches package.json version (the uploaded release number)', () => {
    expect(env.VERSION).toBe(packageJson.version);
  });

  it('app.js wires wx.getUpdateManager with a forced restart prompt', () => {
    const app = read('../app.js');
    expect(app).toContain('wx.getUpdateManager');
    expect(app).toContain('onUpdateReady');
    expect(app).toContain('onUpdateFailed');
    expect(app).toContain('applyUpdate');
    expect(app).toContain('checkVersionGate');
    expect(app).toContain('versionBlocked');
  });

  it('pages re-show the blocking modal on show', () => {
    const index = read('../pages/index/index.js');
    const chat = read('../pages/chat/chat.js');
    expect(index).toContain('versionBlocked');
    expect(index).toContain('showVersionBlockedModal');
    expect(chat).toContain('versionBlocked');
    expect(chat).toContain('showVersionBlockedModal');
  });
});

describe('getClientConfig', () => {
  it('requests /client-config anonymously and returns the policy payload', async () => {
    const calls = [];
    const originalWx = globalThis.wx;
    globalThis.wx = {
      getStorageSync: () => '',
      setStorageSync: () => {},
      removeStorageSync: () => {},
      request(opts) {
        calls.push(opts);
        opts.success({
          statusCode: 200,
          data: { min_version: '1.0.5', force_update: true, latest_version: '1.0.6' },
        });
        return {};
      },
    };
    try {
      const config = await api.getClientConfig();
      expect(config).toEqual({ min_version: '1.0.5', force_update: true, latest_version: '1.0.6' });
      expect(calls).toHaveLength(1);
      expect(calls[0].method).toBe('GET');
      expect(calls[0].url).toBe(`${env.API_BASE}/client-config`);
      expect(calls[0].header.Authorization).toBeUndefined();
    } finally {
      globalThis.wx = originalWx;
    }
  });
});
