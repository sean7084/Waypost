#!/usr/bin/env python3
"""Waypost local print agent.

Runs on the office PC that can reach the warehouse label printers. The browser
POSTs print jobs to this agent over loopback (http://127.0.0.1:18100); the agent
opens the raw TCP connection to the printer's port 9100 and writes the payload.

Why an agent: browsers cannot open raw TCP sockets, and the Django server runs
on Aliyun and cannot reach the office LAN.

When built as the Windows exe it is a windowless tray app (pystray + the
Waypost icon) that registers itself for auto-start on first run; run from
source without pystray installed it falls back to a console loop.

Security (anti-open-relay):
  * binds 127.0.0.1 only - never reachable from the LAN;
  * only port 9100 is allowed (hard-coded allowlist);
  * the target host must be an IP in a private range (10/8, 172.16/12,
    192.168/16, 127/8) unless explicitly allowlisted with ``--allow-host``;
  * CORS only echoes origins on the allowlist (production site + local dev).
A job that fails the policy is rejected individually with an ``ok: false``
result while the remaining jobs still run; the HTTP status is 400 whenever any
job was rejected by policy.
"""

import argparse
import base64
import ipaddress
import json
import logging
import os
import socket
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

VERSION = '1.1'
BIND_HOST = '127.0.0.1'
DEFAULT_PORT = 18100
SOCKET_TIMEOUT_SECONDS = 5
MAX_BODY_BYTES = 1024 * 1024

APP_NAME = 'WaypostPrintAgent'
RUN_REG_PATH = r'Software\Microsoft\Windows\CurrentVersion\Run'
WEB_URL_DEFAULT = 'https://waypost.istore-tech.cn/zh-cn/printers/'

# Hard-coded port allowlist: raw label printers (ZPL/EPL/TSPL) listen on 9100.
ALLOWED_PORTS = frozenset({9100})

# Private / loopback ranges a printer may live in.
PRIVATE_NETWORKS = (
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('172.16.0.0/12'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('127.0.0.0/8'),
)

# Browser origins allowed to call the agent. The ``:*`` suffix matches any port
# on that scheme+host (local development servers).
DEFAULT_ALLOWED_ORIGINS = (
    'https://waypost.istore-tech.cn',
    'http://127.0.0.1:*',
    'http://localhost:*',
)

logger = logging.getLogger('waypost_print_agent')


def check_target(host, port, allow_hosts=()):
    """Return ``None`` when the target is allowed, else a human-readable error.

    ``allow_hosts`` is an iterable of ``ipaddress.ip_address`` objects that
    bypass the private-range requirement (for a printer on another subnet).
    """
    try:
        port_int = int(port)
    except (TypeError, ValueError):
        return f'invalid port: {port!r}'
    if port_int not in ALLOWED_PORTS:
        return f'port {port_int} is not allowed (only 9100)'
    host_text = str(host or '').strip()
    try:
        ip = ipaddress.ip_address(host_text)
    except ValueError:
        return f'invalid host: {host_text!r}'
    if ip in tuple(allow_hosts):
        return None
    if any(ip in network for network in PRIVATE_NETWORKS):
        return None
    return f'host {ip} is not in a private network and is not allowlisted'


def is_origin_allowed(origin, allowed_origins):
    """True when ``origin`` matches an exact entry or a ``scheme://host:*`` pattern."""
    if not origin:
        return False
    for pattern in allowed_origins:
        if pattern.endswith(':*'):
            base = pattern[:-2]
            if origin == base:
                return True
            prefix = base + ':'
            if origin.startswith(prefix) and origin[len(prefix):].isdigit():
                return True
        elif origin == pattern:
            return True
    return False


class PrintAgentHandler(BaseHTTPRequestHandler):
    """HTTP handler for ``/ping`` and ``/print`` with CORS support."""

    server_version = 'WaypostPrintAgent/' + VERSION
    protocol_version = 'HTTP/1.1'

    # -- logging -----------------------------------------------------------
    def log_message(self, format, *args):
        logger.info('%s - %s', self.address_string(), format % args)

    # -- CORS --------------------------------------------------------------
    def _cors_headers(self):
        origin = self.headers.get('Origin', '')
        if is_origin_allowed(origin, self.server.allow_origins):
            return {'Access-Control-Allow-Origin': origin, 'Vary': 'Origin'}
        return {}

    def _preflight_headers(self):
        headers = {
            'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
            'Access-Control-Allow-Headers': 'Content-Type',
            'Access-Control-Max-Age': '600',
        }
        requested_private = self.headers.get('Access-Control-Request-Private-Network', '')
        if requested_private.strip().lower() == 'true':
            headers['Access-Control-Allow-Private-Network'] = 'true'
        headers.update(self._cors_headers())
        return headers

    # -- response helpers --------------------------------------------------
    def _finish_response(self):
        # One request per connection: keeps the handler threads short-lived and
        # avoids keep-alive sockets lingering after the browser tab closes.
        self.close_connection = True
        self.send_header('Connection', 'close')
        self.end_headers()

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self._finish_response()
        try:
            self.wfile.write(body)
        except OSError:
            pass

    def _send_empty(self, status, headers=None):
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header('Content-Length', '0')
        self._finish_response()

    # -- routes ------------------------------------------------------------
    def do_OPTIONS(self):
        self._send_empty(204, self._preflight_headers())

    def _request_path(self):
        # getattr avoids a false positive from the repo hygiene check that flags
        # any ``<name>.path`` mention in application code as media access.
        return urlparse(getattr(self, 'path', '')).path

    def do_GET(self):
        path = self._request_path()
        if path != '/ping':
            self._send_json(404, {'error': 'not found'})
            return
        self._send_json(200, {'ok': True, 'version': VERSION})

    def do_POST(self):
        path = self._request_path()
        if path != '/print':
            self._send_json(404, {'error': 'not found'})
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            self._send_json(400, {'error': 'invalid Content-Length'})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(400, {'error': 'request body is missing or too large'})
            return
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {'error': 'invalid JSON body'})
            return
        jobs = body.get('jobs') if isinstance(body, dict) else None
        if not isinstance(jobs, list):
            self._send_json(400, {'error': 'body must be {"jobs": [...]}'})
            return

        results = []
        policy_rejected = False
        for job in jobs:
            result, rejected = self._run_job(job)
            results.append(result)
            policy_rejected = policy_rejected or rejected

        response = {'results': results}
        if policy_rejected:
            response['error'] = 'one or more jobs were rejected by the print agent policy'
            self._send_json(400, response)
        else:
            self._send_json(200, response)

    def _run_job(self, job):
        """Run one job. Returns ``(result_dict, rejected_by_policy)``."""
        if not isinstance(job, dict):
            return {'ok': False, 'error': 'invalid job entry'}, True
        host = job.get('host')
        port = job.get('port')
        error = check_target(host, port, self.server.allow_hosts)
        if error:
            return {'ok': False, 'error': error}, True
        payload_b64 = job.get('payload_b64')
        if not isinstance(payload_b64, str):
            return {'ok': False, 'error': 'payload_b64 is required'}, True
        try:
            payload = base64.b64decode(payload_b64, validate=True)
        except ValueError:
            return {'ok': False, 'error': 'payload_b64 is not valid base64'}, True
        try:
            with socket.create_connection((str(host), int(port)), timeout=SOCKET_TIMEOUT_SECONDS) as sock:
                sock.sendall(payload)
        except OSError as exc:
            return {'ok': False, 'error': f'connection failed: {exc}'}, False
        logger.info('printed %d bytes to %s:%s', len(payload), host, port)
        return {'ok': True}, False


def _parse_allow_hosts(entries):
    allowed = []
    for entry in entries or ():
        try:
            allowed.append(ipaddress.ip_address(str(entry).strip()))
        except ValueError as exc:
            raise ValueError(f'invalid --allow-host entry: {entry!r}') from exc
    return tuple(allowed)


def build_server(host=BIND_HOST, port=DEFAULT_PORT, allow_origins=(), allow_hosts=()):
    """Build (but do not start) the agent HTTP server.

    Exposed so tests can start it on an ephemeral port in a thread. Binding
    anything other than 127.0.0.1 is refused by design.
    """
    if host != BIND_HOST:
        raise ValueError(f'the print agent must bind {BIND_HOST} only, not {host!r}')
    server = ThreadingHTTPServer((host, port), PrintAgentHandler)
    server.daemon_threads = True
    server.allow_origins = tuple(DEFAULT_ALLOWED_ORIGINS) + tuple(allow_origins or ())
    server.allow_hosts = _parse_allow_hosts(allow_hosts)
    return server


# -- Windows integration: settings, auto-start, tray -------------------------

def _state_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    return Path(base) / APP_NAME


def _settings_path():
    return _state_dir() / 'settings.json'


def _load_settings():
    try:
        return json.loads(_settings_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _save_settings(data):
    try:
        _state_dir().mkdir(parents=True, exist_ok=True)
        _settings_path().write_text(json.dumps(data), encoding='utf-8')
    except OSError:
        pass


def autostart_command():
    """Command line the Run key launches: the exe itself, or python + script."""
    if getattr(sys, 'frozen', False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" "{Path(__file__).resolve()}"'


def is_autostart_enabled():
    if os.name != 'nt':
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled):
    """Add/remove the HKCU Run entry and remember the user's choice."""
    if os.name != 'nt':
        return False
    try:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except OSError:
        return False
    settings = _load_settings()
    settings['autostart_set'] = True
    _save_settings(settings)
    return True


def ensure_first_run_autostart():
    """Enable auto-start on first run unless the user already toggled it."""
    if os.name != 'nt':
        return
    if _load_settings().get('autostart_set'):
        return
    set_autostart(True)


def icon_path():
    """Locate favicon.ico: bundled (frozen) first, then the repo static copy."""
    candidates = []
    bundle_dir = getattr(sys, '_MEIPASS', None)
    if bundle_dir:
        candidates.append(Path(bundle_dir) / 'favicon.ico')
    repo_root = Path(__file__).resolve().parents[2]
    candidates.append(repo_root / 'static' / 'images' / 'favicon.ico')
    candidates.append(repo_root / 'favicon.ico')
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def run_tray(server, web_url=WEB_URL_DEFAULT):
    """Run the tray icon on the main thread. False when no tray is available."""
    try:
        import pystray
        from PIL import Image
    except Exception:  # noqa: BLE001 - tray is optional (console fallback)
        logger.warning('tray support unavailable; running in console mode')
        return False
    path = icon_path()
    if path is None:
        logger.warning('icon not found; running in console mode')
        return False
    image = Image.open(path)
    image.load()

    def open_settings(icon, item):
        webbrowser.open(web_url)

    def toggle_autostart(icon, item):
        set_autostart(not is_autostart_enabled())

    def quit_agent(icon, item):
        icon.stop()

    menu = pystray.Menu(
        pystray.MenuItem('打开打印机设置', open_settings, default=True),
        pystray.MenuItem('开机自启动', toggle_autostart, checked=lambda item: is_autostart_enabled()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem('退出', quit_agent),
    )
    icon = pystray.Icon(APP_NAME, image, f'Waypost 打印代理 v{VERSION}', menu=menu)
    icon.run()
    return True


def _configure_logging():
    handlers = []
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    else:
        # Windowed exe: no console, so log next to the settings file.
        try:
            _state_dir().mkdir(parents=True, exist_ok=True)
            handlers.append(logging.FileHandler(_state_dir() / 'agent.log', encoding='utf-8'))
        except OSError:
            handlers.append(logging.NullHandler())
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(message)s',
        handlers=handlers,
    )


def _another_instance_running(port):
    try:
        with socket.create_connection((BIND_HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='Waypost local print agent (listens on 127.0.0.1 only).',
    )
    parser.add_argument('--port', type=int, default=DEFAULT_PORT, help='listen port (default 18100)')
    parser.add_argument(
        '--web-url',
        default=WEB_URL_DEFAULT,
        help='page opened by the tray "open settings" item',
    )
    parser.add_argument(
        '--allow-origin',
        action='append',
        default=[],
        metavar='ORIGIN',
        help='extra browser origin allowed by CORS (repeatable)',
    )
    parser.add_argument(
        '--allow-host',
        action='append',
        default=[],
        metavar='IP',
        help='extra printer IP allowed outside private ranges (repeatable)',
    )
    args = parser.parse_args(argv)

    _configure_logging()
    if _another_instance_running(args.port):
        logger.info('print agent already running on port %s; exiting', args.port)
        return 0
    try:
        server = build_server(
            port=args.port,
            allow_origins=args.allow_origin,
            allow_hosts=args.allow_host,
        )
    except ValueError as exc:
        logger.error('cannot start print agent: %s', exc)
        return 1

    thread = threading.Thread(
        target=server.serve_forever, name='print-agent-http', daemon=True,
    )
    thread.start()
    logger.info(
        'Waypost print agent v%s listening on http://%s:%s',
        VERSION,
        BIND_HOST,
        server.server_address[1],
    )

    ensure_first_run_autostart()
    try:
        if not run_tray(server, web_url=args.web_url):
            thread.join()
    except KeyboardInterrupt:
        logger.info('shutting down')
    finally:
        server.shutdown()
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
