"""Admin-triggered provider probes for the Hongwen models page.

Every chat/embed probe is a real, billed provider call, so this runs only from a
POST button - never while the page renders. Results are cached briefly so the
table can show when the last check happened without re-billing on refresh.

ASR and TTS are not probed end-to-end: both need an audio payload (and TTS needs
a synthesis round-trip), so a fake one would prove nothing while costing a call.
They get credential-resolution only, and the UI says so.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List

from django.core.cache import cache

from hongwen.services.llm import provider_router
from hongwen.services.llm.model_selector import (
    select_backup_asr_ref,
    select_backup_embed_ref,
    select_backup_text_ref,
    select_backup_tts_ref,
    select_backup_vision_ref,
    select_fallback_omni_ref,
    select_primary_asr_ref,
    select_primary_embed_ref,
    select_primary_omni_ref,
    select_primary_text_ref,
    select_primary_tts_ref,
    select_primary_vision_ref,
)

CACHE_KEY = 'hongwen:provider_probe'
CACHE_TTL_SECONDS = 15 * 60

_PROBE_PROMPT = 'ping'

# capability -> (primary ref, backup ref, probe kind)
# ``credential`` skips the network on purpose - see the module docstring.
CHAT = 'chat'
EMBED = 'embed'
CREDENTIAL = 'credential'


def capabilities() -> List[Dict[str, Any]]:
    """The rows of the models table, in display order."""
    return [
        {'key': 'text', 'primary': select_primary_text_ref(), 'backup': select_backup_text_ref(), 'kind': CHAT},
        {'key': 'vision', 'primary': select_primary_vision_ref(), 'backup': select_backup_vision_ref(), 'kind': CHAT},
        {'key': 'omni', 'primary': select_primary_omni_ref(),
         'backup': select_fallback_omni_ref(primary_ref=select_primary_omni_ref()), 'kind': CHAT},
        {'key': 'embed', 'primary': select_primary_embed_ref(), 'backup': select_backup_embed_ref(), 'kind': EMBED},
        {'key': 'asr', 'primary': select_primary_asr_ref(), 'backup': select_backup_asr_ref(), 'kind': CREDENTIAL},
        {'key': 'tts', 'primary': select_primary_tts_ref(), 'backup': select_backup_tts_ref(), 'kind': CREDENTIAL},
    ]


def _run_one(row: Dict[str, Any]) -> Dict[str, Any]:
    """Probe a capability's primary model; never raises, the outcome is the payload."""
    result = {'capability': row['key'], 'model': row['primary'].qualified_name, 'kind': row['kind']}
    if row['kind'] == CREDENTIAL:
        result.update(status='not_probed', detail='')
        return result
    try:
        if row['kind'] == EMBED:
            vectors = provider_router.embed_text(model=row['primary'].qualified_name, texts=[_PROBE_PROMPT])
            dims = len(vectors[0]) if vectors and vectors[0] else 0
            result.update(status='ok', detail=f'{dims} dims' if dims else 'empty vector')
        else:
            response = provider_router.chat_completion(
                model=row['primary'].qualified_name, messages=[{'role': 'user', 'content': _PROBE_PROMPT}],
            )
            result.update(status='ok', detail=f"reply keys: {len(response)}")
    except Exception as exc:  # provider errors are the point of a probe
        result.update(status='error', detail=str(exc)[:500])
    return result


def run_probe() -> Dict[str, Any]:
    """Probe every capability and cache the report."""
    started = time.time()
    report = {
        'checked_at': int(started),
        'duration_ms': 0,
        'results': [_run_one(row) for row in capabilities()],
    }
    report['duration_ms'] = int((time.time() - started) * 1000)
    cache.set(CACHE_KEY, report, CACHE_TTL_SECONDS)
    return report


def last_probe() -> Dict[str, Any] | None:
    return cache.get(CACHE_KEY)
