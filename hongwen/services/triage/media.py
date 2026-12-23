"""Infer a triage step answer from uploaded media (photo / voice / mixed).

A media turn mid-round must not be burned as an empty 'default' answer (which
used to jump straight to escalate). Transcribe audio and ask a vision model to
classify the media against the current step's options; return a branch value
only when confident, else None so the caller holds the round open.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from hongwen.models import TriageStep, UploadFile
from hongwen.services.llm.model_selector import (
    select_backup_asr_ref, select_backup_vision_ref,
    select_primary_asr_ref, select_primary_vision_ref,
)
from hongwen.services.llm.provider_router import (
    chat_completion_with_fallback, transcribe_audio_with_fallback,
)
from hongwen.services.utils.file_store import materialize_upload_to_tempfile
from hongwen.services.utils.image_utils import encode_image_as_data_url


def _collect_media(payload: Dict[str, Any]) -> Tuple[List[str], Optional[str], str]:
    content = payload.get('content') or {}
    if not isinstance(content, dict):
        return [], None, ''
    mtype = payload.get('type')
    text = str(content.get('text') or '').strip()
    image_ids: List[str] = []
    audio_id: Optional[str] = None
    if mtype == 'image':
        fid = content.get('file_id')
        if fid:
            image_ids = [fid]
    elif mtype == 'audio':
        audio_id = content.get('audio_file_id') or content.get('file_id')
    elif mtype == 'mixed':
        image_ids = list(content.get('image_file_ids') or [])
        audio_id = content.get('audio_file_id')
    return image_ids, audio_id, text


def has_media(payload: Dict[str, Any]) -> bool:
    image_ids, audio_id, _ = _collect_media(payload)
    return bool(image_ids or audio_id)


def _strip_fence(content: str) -> str:
    cleaned = str(content or '').strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```[a-zA-Z0-9_-]*\n?', '', cleaned)
        cleaned = re.sub(r'\n?```$', '', cleaned)
    return cleaned.strip()


def media_answer(*, user, step: TriageStep, payload: Dict[str, Any]) -> Optional[str]:
    image_ids, audio_id, text = _collect_media(payload)
    if not image_ids and not audio_id:
        return None

    quick_replies = list(step.quick_replies_json or [])
    branch_map = dict(step.branch_map_json or {})
    allowed = [str(r.get('value')) for r in quick_replies if r.get('value')]
    allowed += [k for k in branch_map if k != 'default' and k not in allowed]
    if not allowed:
        return None

    ids = list(image_ids) + ([audio_id] if audio_id else [])
    by_id = {u.file_id: u for u in UploadFile.objects.filter(user_id=user.id, file_id__in=ids)}
    temp_files: List[str] = []
    try:
        image_paths: List[str] = []
        for fid in image_ids:
            upload = by_id.get(fid)
            if upload:
                path = materialize_upload_to_tempfile(upload)
                temp_files.append(path)
                image_paths.append(path)

        transcript = ''
        audio_upload = by_id.get(audio_id) if audio_id else None
        if audio_upload:
            audio_path = materialize_upload_to_tempfile(audio_upload)
            temp_files.append(audio_path)
            try:
                transcript = str(transcribe_audio_with_fallback(
                    primary_model=select_primary_asr_ref().qualified_name,
                    fallback_model=select_backup_asr_ref().qualified_name,
                    file_path=audio_path, language='zh',
                ).get('text') or '').strip()
            except Exception:
                transcript = ''

        options = '\n'.join(
            f"- {r.get('value')}: {r.get('label_zh')}" for r in quick_replies if r.get('value')
        ) or '\n'.join(f'- {value}' for value in allowed)
        system = (
            '你是帮助台排障助手。根据用户上传的照片/语音和当前排查问题，判断最符合的选项。'
            '只输出一个 JSON 对象，不要多余文本。若媒体不足以判断，answer 输出 default。'
        )
        parts: List[Dict[str, Any]] = [{
            'type': 'text',
            'text': (f'当前排查问题：{step.prompt_zh}\n可选答案：\n{options}\n'
                     '输出格式：{"answer": "<上面某个value，或 default>"}'),
        }]
        if text:
            parts.append({'type': 'text', 'text': f'用户补充文字：{text}'})
        if transcript:
            parts.append({'type': 'text', 'text': f'语音转写：{transcript}'})
        for path in image_paths:
            try:
                _, data_url = encode_image_as_data_url(path)
                parts.append({'type': 'image_url', 'image_url': {'url': data_url}})
            except Exception:
                pass

        try:
            response = chat_completion_with_fallback(
                primary_model=select_primary_vision_ref().qualified_name,
                fallback_model=select_backup_vision_ref().qualified_name,
                messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': parts}],
                temperature=0.0,
            )
            content = response.get('choices', [{}])[0].get('message', {}).get('content', '')
            parsed = json.loads(_strip_fence(content))
            answer = str(parsed.get('answer') or '').strip()
        except Exception:
            return None
        return answer if answer in allowed and answer != 'default' else None
    finally:
        for path in temp_files:
            try:
                os.unlink(path)
            except OSError:
                pass
