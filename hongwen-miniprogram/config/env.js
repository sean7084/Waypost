// Environment configuration for the 泓问 mini program.
//
// API_BASE is the Hongwen customer namespace on the Waypost backend. It must be an
// HTTPS host listed in the WeChat MP console legal domains (request / uploadFile
// / downloadFile) for production. During local development enable
// "不校验合法域名" in WeChat DevTools and point at the Django dev server.
//
// Flip ENV to 'prod' by hand when building a release candidate. It stays 'dev'
// in the repository so a fresh clone talks to the local Django dev server rather
// than to production by accident (same convention as miniprogram/config/env.js).
const ENV = 'dev'; // 'dev' | 'prod'

// Client version reported to the backend update gate. Must match
// package.json's "version" (the number uploaded to the WeChat MP console);
// utils/version.test.js guards the two against drifting apart.
const VERSION = '1.0.5';

const CONFIGS = {
  dev: {
    API_BASE: 'http://127.0.0.1:8000/api/v1/hongwen',
  },
  prod: {
    // Waypost production, served by the host Nginx on the shared ECS.
    //
    // Before a release build can reach this host, the WeChat MP console
    // (开发管理 → 开发设置 → 服务器域名) must list it in all THREE whitelists -
    // request, uploadFile and downloadFile. HTTPS only, no port, ICP-filed.
    API_BASE: 'https://waypost.istore-tech.cn/api/v1/hongwen',
  },
};

const API_BASE = CONFIGS[ENV].API_BASE;

// Scheme + host + port of the effective API_BASE, without the namespace path.
//
// Media URLs are root-canonical on the server: uploads answer at
// `/api/uploads/<path>` and provider audio at `/api/provider/audio/<id>`
// (waypost/urls.py), deliberately OUTSIDE the hongwen namespace. They must be
// joined to the origin, never to API_BASE, or the path would be doubled.
// The origin is derived per read by `originOf` below, so that a harness
// override moves it together with API_BASE.

// SimpleJWT refresh is the shared Waypost route, also outside the namespace.
// ROTATE_REFRESH_TOKENS is False, so the response carries `access` only and the
// stored 14-day refresh token keeps working until it expires.
const REFRESH_PATH = '/api/v1/auth/token/refresh/';

// Dev-only automation hook. The DevTools automator compiles `evaluate` bodies
// with the GLOBAL Function constructor, so a require('config/env') from there is
// a different module instance than the one utils/request.js holds - mutating it
// would be invisible to the app. Storage IS shared, so the harness writes
// HARNESS_API_BASE and these getters resolve it at call time. Inert in release
// builds: ENV is hand-flipped to 'prod' before an upload.
const HARNESS_STORAGE_KEY = 'HARNESS_API_BASE';

function effectiveBase() {
  if (ENV !== 'dev') return API_BASE;
  try {
    if (typeof wx === 'undefined' || typeof wx.getStorageSync !== 'function') return API_BASE;
    const override = wx.getStorageSync(HARNESS_STORAGE_KEY);
    return typeof override === 'string' && override ? override : API_BASE;
  } catch (_e) {
    return API_BASE;
  }
}

const originOf = (base) => base.replace(/^(https?:\/\/[^/]+)[\s\S]*$/i, '$1');

module.exports = { ENV, VERSION };
Object.defineProperties(module.exports, {
  API_BASE: { enumerable: true, get: () => effectiveBase() },
  API_ORIGIN: { enumerable: true, get: () => originOf(effectiveBase()) },
  REFRESH_URL: { enumerable: true, get: () => `${originOf(effectiveBase())}${REFRESH_PATH}` },
});