"""Provider credential resolution: database override first, environment fallback.

One helper instead of three copies because the precedence, the "empty means unset"
rule and the error wording must not drift apart between DashScope and Volcengine.

Nothing is cached: a key rotated from the admin page is live on the next request,
which is the whole point of storing it. The single-row read is the same cost as
``accounts.SystemSMTPSettings.get_active()`` on the email path.
"""
from __future__ import annotations

from typing import Tuple

SOURCE_DATABASE = 'database'
SOURCE_ENVIRONMENT = 'environment'


def resolve_credential(*, key_name: str, env_name: str, env_value: str) -> Tuple[str, str]:
    """Return ``(value, source)`` for one provider key; source is '' when unusable.

    An unreadable stored value (rotated ``FIELD_ENCRYPTION_KEY``) falls through to the
    environment rather than raising - ``decrypt_secret`` already logged the warning, and
    a deployment that still has the env key keeps working.
    """
    from hongwen.models import HongwenProviderSettings

    stored = HongwenProviderSettings.get_solo().stored_secret(key_name)
    if stored:
        return stored, SOURCE_DATABASE
    env_value = str(env_value or '').strip()
    if env_value:
        return env_value, SOURCE_ENVIRONMENT
    return '', ''


def resolve_api_key(*, key_name: str, env_name: str, env_value: str) -> str:
    value, _ = resolve_credential(key_name=key_name, env_name=env_name, env_value=env_value)
    if not value:
        raise RuntimeError(
            f'Missing API key for {env_name}: set it on the Hongwen models page '
            f'(superuser only) or in the {env_name} environment variable.'
        )
    return value
