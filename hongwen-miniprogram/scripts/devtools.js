/**
 * WeChat DevTools HTTP-service preview/upload for 泓问 (fallback channel).
 *
 * `miniprogram-ci` (scripts/ci.js) is the primary upload channel. When it is
 * blocked — the MP console's code-upload IP whitelist answers errCode -10008 —
 * the DevTools HTTP service on localhost can upload instead: it acts as the
 * tool's own logged-in WeChat account, not the CI key.
 *
 * The version is ALWAYS read from ../package.json and there is deliberately no
 * --version flag. A trial build once went up as "0.10.0" — the backend release
 * tag, typed by hand into this channel's query string — while the live MP
 * version was 1.0.4, and an MP version lower than the live one cannot be
 * submitted. Bump package.json before uploading.
 *
 * The service port is dynamic: each DevTools profile stores it in
 *   %LOCALAPPDATA%\微信开发者工具\User Data\<MD5>\Default\.ide
 * as plain text. We probe every profile's port and use the first one whose
 * /v2/islogin answers {"login":true}.
 *
 * Usage (from hongwen-miniprogram/):
 *   npm run devtools:preview              # QR build for on-device testing
 *   npm run devtools:upload               # push a dev version into the MP console
 *   node scripts/devtools.js upload --desc "视频直发" --dry-run
 */
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

const MINIPROGRAM_ROOT = path.resolve(__dirname, '..');

function readPackageVersion() {
  try {
    return require('../package.json').version || '1.0.0';
  } catch (err) {
    return '1.0.0';
  }
}

function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i += 1) {
    const token = argv[i];
    if (token.startsWith('--')) {
      const name = token.slice(2);
      const next = argv[i + 1];
      if (next && !next.startsWith('--')) {
        args[name] = next;
        i += 1;
      } else {
        args[name] = true;
      }
    } else {
      args._.push(token);
    }
  }
  return args;
}

function candidatePorts() {
  const userDataDir = path.join(process.env.LOCALAPPDATA || '', '微信开发者工具', 'User Data');
  const ports = [];
  let profiles = [];
  try {
    profiles = fs.readdirSync(userDataDir, { withFileTypes: true }).filter((entry) => entry.isDirectory());
  } catch (err) {
    return ports;
  }
  for (const profile of profiles) {
    try {
      const raw = fs.readFileSync(path.join(userDataDir, profile.name, 'Default', '.ide'), 'utf8').trim();
      const port = parseInt(raw, 10);
      if (port > 0 && !ports.includes(port)) ports.push(port);
    } catch (err) {
      // profile without a recorded service port
    }
  }
  return ports;
}

async function isLoggedIn(port) {
  const res = await fetch(`http://127.0.0.1:${port}/v2/islogin`);
  if (!res.ok) return false;
  const body = await res.json();
  return Boolean(body && body.login);
}

async function resolveServicePort() {
  const ports = candidatePorts();
  if (!ports.length) {
    throw new Error(
      'No DevTools service port found. Is WeChat DevTools installed and running?\n' +
      'Expected %LOCALAPPDATA%\\微信开发者工具\\User Data\\<MD5>\\Default\\.ide'
    );
  }
  for (const port of ports) {
    try {
      if (await isLoggedIn(port)) return port;
    } catch (err) {
      // this profile's service is not running; try the next
    }
  }
  throw new Error(`DevTools is not answering with a login on port(s) ${ports.join(', ')}. Open the tool, log in, and retry.`);
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const command = String(args._[0] || 'upload').toLowerCase();

  if (!['preview', 'upload'].includes(command)) {
    console.error(`Unknown command "${command}". Use: preview | upload`);
    process.exit(2);
    return;
  }

  const version = readPackageVersion();
  const port = await resolveServicePort();
  const project = encodeURIComponent(MINIPROGRAM_ROOT);
  const who = os.userInfo().username;
  const day = new Date().toISOString().slice(0, 10);
  const defaultDesc = `${command} by ${who} on ${day}`;
  const desc = args.desc && args.desc !== true ? String(args.desc) : defaultDesc;

  console.log(`\n[devtools] ${command}  port=${port}  version=${version}  (from package.json)`);
  console.log(`[devtools] project=${MINIPROGRAM_ROOT}`);
  console.log(`[devtools] desc=${desc}\n`);

  if (args['dry-run']) {
    console.log('[dry-run] DevTools service logged in and version resolved; skipping the WeChat call.');
    return;
  }

  if (command === 'preview') {
    const res = await fetch(`http://127.0.0.1:${port}/v2/preview?project=${project}&desc=${encodeURIComponent(desc)}`);
    if (!res.ok) throw new Error(`preview failed: HTTP ${res.status}`);
    const contentType = String(res.headers.get('content-type') || '');
    const outPath = path.join(MINIPROGRAM_ROOT, 'preview-qr.jpg');
    if (contentType.startsWith('image/')) {
      fs.writeFileSync(outPath, Buffer.from(await res.arrayBuffer()));
    } else {
      const body = await res.json();
      const base64 = body && (body.qrCode || body.qrcode || '');
      if (!base64) throw new Error(`preview answered without a QR code: ${JSON.stringify(body)}`);
      fs.writeFileSync(outPath, Buffer.from(base64, 'base64'));
    }
    console.log(`\n[OK] Preview build ready. Scan the QR code with WeChat:\n     ${outPath}`);
    return;
  }

  const res = await fetch(
    `http://127.0.0.1:${port}/v2/upload?project=${project}&version=${encodeURIComponent(version)}&desc=${encodeURIComponent(desc)}`
  );
  const text = await res.text();
  let body = null;
  try {
    body = JSON.parse(text);
  } catch (err) {
    // non-JSON answer: judge by HTTP status only
  }
  if (!res.ok || (body && typeof body.code === 'number' && body.code !== 0)) {
    throw new Error(`upload failed: HTTP ${res.status} ${text}`);
  }
  console.log(`\n[OK] Uploaded development version ${version} to the WeChat MP console.`);
  console.log('     版本管理 → 开发版本 → 选为体验版 / 提交审核.');
}

main().catch((err) => {
  const msg = err && err.message ? String(err.message) : String(err);
  console.error(`\n[FAIL] devtools upload/preview failed:\n${msg}`);
  process.exit(1);
});
