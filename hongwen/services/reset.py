"""Scoped reset of a Hongwen customer's conversation state.

Deletion of the account is refused for staff-role holders (hongwen/views.py), so this is the
sanctioned way to re-trigger the company-identification flow. It never touches authority.
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple

from django.db import transaction
from django.utils.translation import gettext_lazy as _

from hongwen.models import ChatSession, Message, TriageSession, UploadFile, UserProfile
from hongwen.services.storage import private_storage

logger = logging.getLogger(__name__)


def _counts(profile, include_uploads: bool) -> Dict[str, int]:
    user = profile.user
    data = {
        'messages': Message.objects.filter(user=user).count(),
        'sessions': ChatSession.objects.filter(user=user).count(),
        'triage': TriageSession.objects.filter(user=user).count(),
        'learning': UserProfile.objects.filter(user=user).count(),
    }
    if include_uploads:
        data['uploads'] = UploadFile.objects.filter(user=user).count()
    return data


def reset_impact(profile, *, include_uploads: bool = False) -> List[Tuple[str, int]]:
    """(label, count) pairs, descending — the same shape accounts' delete confirm page uses."""
    labels = {
        'messages': _('Messages'), 'sessions': _('Chat Sessions'),
        'triage': _('Triage Sessions'), 'learning': _('Learning Profile'),
        'uploads': _('Upload Files'),
    }
    counts = _counts(profile, include_uploads)
    return sorted(((str(labels[k]), v) for k, v in counts.items() if v), key=lambda p: -p[1])


def reset_customer_state(profile, *, include_uploads: bool = False) -> Dict[str, int]:
    """Clear attribution + conversation state. Returns what was removed.

    Order matters: children first, the profile write last, so a mid-way failure never leaves
    "attribution cleared but history present". Blob deletion is deferred to on_commit so a
    rollback cannot leave a live row pointing at a missing file.
    """
    user = profile.user
    counts = _counts(profile, include_uploads)
    blob_names = []
    with transaction.atomic():
        Message.objects.filter(user=user).delete()
        ChatSession.objects.filter(user=user).delete()
        TriageSession.objects.filter(user=user).delete()
        UserProfile.objects.filter(user=user).delete()
        if include_uploads:
            blob_names = [upload.file.name for upload in UploadFile.objects.filter(user=user)]
            UploadFile.objects.filter(user=user).delete()
        profile.customer = None
        profile.token_version += 1
        profile.save(update_fields=['customer', 'token_version', 'updated_at'])

        def _drop_blobs(names=blob_names):
            # Delete through a fresh storage instance: the FileField's bound storage was
            # created at import time and does not follow a HONGWEN_PRIVATE_MEDIA_ROOT change.
            storage = private_storage()
            for name in names:
                try:
                    if name and storage.exists(name):
                        storage.delete(name)
                except Exception:
                    logger.exception('Hongwen reset: blob deletion failed for %s', name)

        if blob_names:
            transaction.on_commit(_drop_blobs)
    logger.warning('Hongwen data reset: target=%s counts=%s uploads=%s',
                   user.username, counts, include_uploads)
    return counts
