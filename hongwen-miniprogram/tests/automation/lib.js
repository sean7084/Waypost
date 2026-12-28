// Shared helpers for the 泓问 DevTools automator harness.
//
// Connects to the WeChat DevTools automation websocket (one connection at a
// time), redirects the client's API origin to the harness-owned Django server,
// and provides assertion / polling / screenshot / Django-fixture utilities.
//
// Why a harness-owned server on :8001? The harness must not restart the user's
// :8000 dev server, so run-all starts (or reuses) its own :8001 server and
// points the client at it via evaluate() - no repo file (config/env.js, .env)
// is modified. It uses the repo .env embedding model by default; set
// HARNESS_EMBED_MODEL to pass a process-local PRIMARY_EMBED_MODEL override.
// (The old hardcoded Volcengine backup override was retired: the backend now
// defaults to Qwen embeddings and no longer implements a Volcengine embed
// provider.) Tokens are shared (same SQLite DB and SECRET_KEY), so auth works
// identically on either port.
const automator = require('miniprogram-automator');
const path = require('path');
const fs = require('fs');
const { spawnSync } = require('child_process');

const WS_ENDPOINT = process.env.HARNESS_WS || 'ws://localhost:9420';
const PORT = String(process.env.HARNESS_PORT || '8001');
const REPO_ROOT = path.resolve(__dirname, '..', '..', '..');
const PYTHON = path.join(REPO_ROOT, '.venv', 'Scripts', 'python.exe');
const FIXTURES = path.join(__dirname, 'fixtures.py');
const SHOT_DIR = path.join(__dirname, 'screenshots');
const ASSET_DIR = path.join(__dirname, 'assets');
const EMBED_OVERRIDE = process.env.HARNESS_EMBED_MODEL || '';
const ORIGIN = `http://127.0.0.1:${PORT}`;
const API_BASE = `${ORIGIN}/api/v1/hongwen`;
const REFRESH_URL = `${ORIGIN}/api/v1/auth/token/refresh/`;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function assert(cond, msg) {
  if (!cond) throw new Error(`ASSERT FAILED: ${msg}`);
}

async function connect() {
  return automator.connect({ wsEndpoint: WS_ENDPOINT });
}

// Point the client at the harness server through storage. config/env.js exposes
// its values as getters that read HARNESS_API_BASE, which is the only channel
// that reaches the app's own module instance: automator `evaluate` bodies are
// compiled with the global Function constructor, so a require() from there is a
// DIFFERENT config/env instance and mutating it is invisible to utils/request.js.
// Inert in prod builds (ENV is hand-flipped for release), so no real traffic is
// affected.
async function applyEnv(mini) {
  return mini.evaluate((base) => {
    wx.setStorageSync('HARNESS_API_BASE', base);
    return wx.getStorageSync('HARNESS_API_BASE');
  }, API_BASE);
}

// Screenshots are evidence, not assertions: the DevTools capture occasionally
// exceeds automator's 10s RPC timeout (it renders on demand), which must not
// fail an item. A stalled capture is usually followed by a fast one, so retry
// with a short gap and degrade to a note in the report if it keeps failing.
async function shot(mini, name) {
  fs.mkdirSync(SHOT_DIR, { recursive: true });
  const file = path.join(SHOT_DIR, `${name}.png`);
  let lastError = '';
  for (let attempt = 1; attempt <= 4; attempt += 1) {
    try {
      await mini.screenshot({ path: file });
      return `screenshots/${name}.png`;
    } catch (e) {
      lastError = e.message;
      await sleep(1200);
    }
  }
  console.warn(`[shot] ${name}: capture failed after 4 attempts (${lastError})`);
  return `screenshots/${name}.png (未捕获：${lastError})`;
}

// Generic async poll. fn may return a promise; resolves with the first truthy
// value, rejects on timeout.
async function waitFor(fn, { timeout = 15000, interval = 200, label = 'condition' } = {}) {
  const start = Date.now();
  let lastErr;
  while (Date.now() - start < timeout) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (e) {
      lastErr = e;
    }
    await sleep(interval);
  }
  throw new Error(`TIMEOUT waiting for ${label}${lastErr ? ` (last error: ${lastErr.message})` : ''}`);
}

async function waitForData(page, predicate, { timeout = 15000, interval = 200, label = 'data', path: dataPath } = {}) {
  return waitFor(
    async () => {
      const data = await page.data(dataPath);
      return predicate(data) ? data : null;
    },
    { timeout, interval, label }
  );
}

async function clearStorage(mini) {
  return mini.evaluate((base) => {
    wx.clearStorageSync();
    // wx.clearStorageSync would otherwise drop the harness override too.
    wx.setStorageSync('HARNESS_API_BASE', base);
    return true;
  }, API_BASE);
}

// Drop the override so the simulator goes back to the repo default (:8000).
async function restoreEnv(mini) {
  return mini.evaluate(() => {
    wx.removeStorageSync('HARNESS_API_BASE');
    return require('config/env').API_BASE;
  });
}

async function storageSnapshot(mini) {
  return mini.evaluate(() => ({
    auth_token: wx.getStorageSync('auth_token') || '',
    refresh_token: wx.getStorageSync('refresh_token') || '',
    user_id: wx.getStorageSync('user_id') || '',
    external_user_id: wx.getStorageSync('external_user_id') || '',
    nickname: wx.getStorageSync('nickname') || '',
    has_phone: wx.getStorageSync('has_phone') || false,
  }));
}

// Run a Django fixture command; returns the parsed JSON it prints.
function fixture(cmd, ...args) {
  const env = { ...process.env, PYTHONIOENCODING: 'utf-8' };
  if (EMBED_OVERRIDE) env.PRIMARY_EMBED_MODEL = EMBED_OVERRIDE;
  const res = spawnSync(PYTHON, [FIXTURES, cmd, ...args], {
    cwd: REPO_ROOT,
    env,
    encoding: 'utf-8',
    timeout: 180000,
  });
  if (res.error) throw new Error(`fixture ${cmd} spawn error: ${res.error.message}`);
  const lines = String(res.stdout || '').split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const jsonLine = [...lines].reverse().find((l) => l.startsWith('{'));
  if (!jsonLine) {
    throw new Error(`fixture ${cmd} produced no JSON (status ${res.status}): ${res.stderr || res.stdout}`);
  }
  const parsed = JSON.parse(jsonLine);
  if (parsed.ok === false) throw new Error(`fixture ${cmd} failed: ${jsonLine}`);
  return parsed;
}

async function currentPagePath(mini) {
  const page = await mini.currentPage();
  return page ? page.path : '';
}

// Count any attempt to call wx.getUserProfile. The client must never ask for
// avatar/nickname authorization (review rejection reason 1), so the spy is
// installed before driving login and read afterwards. automator strips
// success/fail from the mock args and delivers the RETURN value through the real
// success callback, so the mock must return (not call success).
async function installProfileSpy(mini) {
  await mini.mockWxMethod(
    'getUserProfile',
    "function(){ var app = getApp(); app.__profileCalls = (app.__profileCalls || 0) + 1; return { errMsg: 'getUserProfile:fail compliance-spy' }; }"
  );
}

async function profileCallCount(mini) {
  return mini.evaluate(() => {
    const app = getApp();
    return Number(app && app.__profileCalls ? app.__profileCalls : 0);
  });
}

// Page.callMethod RPC is broken on base library 3.18.0 ("this.X is not a
// function"), so we invoke page methods through evaluate + getCurrentPages.
// callPageMethod awaits the result; firePageMethod returns immediately (for
// streaming methods we poll page.data concurrently).
async function callPageMethod(mini, method, ...args) {
  return mini.evaluate(
    async (m, a) => {
      const pages = getCurrentPages();
      const page = pages[pages.length - 1];
      const r = await page[m](...a);
      return r === undefined ? null : r;
    },
    method,
    args
  );
}

async function firePageMethod(mini, method, ...args) {
  return mini.evaluate(
    (m, a) => {
      const pages = getCurrentPages();
      const page = pages[pages.length - 1];
      const r = page[m](...a);
      if (r && typeof r.catch === 'function') r.catch(() => {});
      return true;
    },
    method,
    args
  );
}

// The guest homepage: no stored session, so the page must stay put and render
// the static intro / sample Q&A without firing wx.login.
async function guestHome(mini) {
  await clearStorage(mini);
  const page = await mini.reLaunch('/pages/index/index');
  await waitForData(
    page,
    (d) => d.loading === false && d.navigating === false,
    { timeout: 15000, label: 'guest homepage settled' }
  );
  return page;
}

// Ensure a logged-in chat page with bootstrap complete. Reuses stored tokens when
// present; otherwise taps the voluntary login on the homepage (wx.login is
// silent, so new and returning users take the same path with no authorization
// popup in between).
async function gotoChat(mini) {
  const snap = await storageSnapshot(mini);
  if (snap.auth_token && snap.external_user_id) {
    const page = await mini.reLaunch('/pages/chat/chat');
    await waitForData(page, (d) => Boolean(d.currentSessionId), { timeout: 20000, label: 'chat bootstrap' });
    return page;
  }
  await mini.reLaunch('/pages/index/index');
  await waitFor(
    async () => {
      const cur = await mini.currentPage();
      if (!cur || cur.path !== 'pages/index/index') return null;
      const data = await cur.data();
      return data.loading === false && data.navigating === false ? cur : null;
    },
    { timeout: 15000, interval: 200, label: 'homepage rendered' }
  );
  await callPageMethod(mini, 'doLogin');
  const chatPage = await waitFor(
    async () => {
      const cur = await mini.currentPage();
      if (!cur || cur.path !== 'pages/chat/chat') return null;
      await waitForData(cur, (d) => Boolean(d.currentSessionId), { timeout: 20000, label: 'chat bootstrap' });
      return cur;
    },
    { timeout: 30000, interval: 400, label: 'login -> chat' }
  );
  return chatPage;
}

// Bind the logged-in customer to the test customer so triage runs without the
// LLM company-identification preamble (not one of the 11 runtime checks).
async function linkCustomer(mini) {
  const snap = await storageSnapshot(mini);
  if (!snap.external_user_id) throw new Error('linkCustomer: not logged in');
  return fixture('link-customer', snap.external_user_id);
}

module.exports = {
  WS_ENDPOINT,
  PORT,
  ORIGIN,
  API_BASE,
  REFRESH_URL,
  REPO_ROOT,
  PYTHON,
  SHOT_DIR,
  ASSET_DIR,
  EMBED_OVERRIDE,
  sleep,
  assert,
  connect,
  applyEnv,
  restoreEnv,
  shot,
  waitFor,
  waitForData,
  clearStorage,
  storageSnapshot,
  fixture,
  currentPagePath,
  installProfileSpy,
  profileCallCount,
  callPageMethod,
  firePageMethod,
  guestHome,
  gotoChat,
  linkCustomer,
};