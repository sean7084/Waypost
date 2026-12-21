"""WeChat API-wide access_token management (moderation, get-phone).

Port of helpdesk/backend/app/utils/wechat_token.py. One cache entry per appid:
the hongwen customer app (``WECHAT_HONGWEN_APPID`` / ``WECHAT_HONGWEN_APPSECRET``)
is the default, and the staff inspection app passes its own credentials
explicitly. The token cache is the whole point: cgi-bin/token is quota-limited
(errcode 45009) and tokens live 7200s, so every call must not re-fetch one.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

TOKEN_URL = 'https://api.weixin.qq.com/cgi-bin/token'

_EXPIRY_MARGIN_SECONDS = 300.0
_REFRESH_ERROR_CODES = {40001, 40014, 42001}

_lock = threading.Lock()
# appid -> (token, expires_at monotonic)
_tokens: dict[str, tuple[str, float]] = {}


class WeChatTokenUnavailable(RuntimeError):
    """Credentials are configured but the token endpoint could not be reached or refused."""


def reset_cache() -> None:
    """Forget every cached token (tests use it to keep stubbed credentials from leaking)."""
    with _lock:
        _tokens.clear()


def _credentials(appid: Optional[str] = None, secret: Optional[str] = None) -> tuple[str, str]:
    if appid is None and secret is None:
        appid = str(getattr(settings, 'WECHAT_HONGWEN_APPID', '') or '').strip()
        secret = str(getattr(settings, 'WECHAT_HONGWEN_APPSECRET', '') or '').strip()
    return str(appid or '').strip(), str(secret or '').strip()


def has_credentials(appid: Optional[str] = None, secret: Optional[str] = None) -> bool:
    app_id, app_secret = _credentials(appid, secret)
    return bool(app_id and app_secret)


def get_access_token(*, force_refresh: bool = False, appid: Optional[str] = None,
                     secret: Optional[str] = None) -> Optional[str]:
    """Return a valid API-wide access_token, or None when no WeChat credentials exist.

    Missing credentials are normal for local development, so this returns None
    instead of raising; callers treat that as "skip the check".
    """
    app_id, app_secret = _credentials(appid, secret)
    if not app_id or not app_secret:
        return None

    with _lock:
        cached = _tokens.get(app_id)
        if not force_refresh and cached and time.monotonic() < cached[1]:
            return cached[0]

        response = requests.get(
            TOKEN_URL,
            params={'grant_type': 'client_credential', 'appid': app_id, 'secret': app_secret},
            timeout=_request_timeout_seconds(),
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise WeChatTokenUnavailable(f'WeChat token reply was not JSON: {exc}') from exc

        token = payload.get('access_token')
        if not token:
            raise WeChatTokenUnavailable(
                f"WeChat token error {payload.get('errcode')}: {payload.get('errmsg')}"
            )

        # Floor the cached lifetime so a short expires_in cannot cause a refresh storm.
        lifetime = max(float(payload.get('expires_in') or 7200) - _EXPIRY_MARGIN_SECONDS, 60.0)
        _tokens[app_id] = (str(token), time.monotonic() + lifetime)
        return _tokens[app_id][0]


def is_refreshable_error(errcode) -> bool:
    """True for errcodes meaning "your access_token was rejected", not "content was bad"."""
    return errcode in _REFRESH_ERROR_CODES


def _request_timeout_seconds() -> float:
    raw = str(getattr(settings, 'MODERATION_TIMEOUT_SECONDS', '') or '').strip()
    try:
        return max(float(raw or '5'), 1.0)
    except ValueError:
        return 5.0
