"""Read-only account info panel context shared by the Hongwen user edit/detail pages."""
from __future__ import annotations

from django.conf import settings
from django.utils.translation import gettext_lazy as _

from accounts.models import AccountMergeLog, WeChatIdentity
from hongwen.models import UserProfile
from hongwen.services.reset import _counts


def build_account_info(profile) -> dict:
    user = profile.user
    identities = list(
        WeChatIdentity.objects.filter(user=user, appid=settings.WECHAT_HONGWEN_APPID)
    )
    counts = _counts(profile, include_uploads=True)
    merges = AccountMergeLog.objects.filter(kept_user=user)
    return {
        'wechat_identity': identities[0] if identities else None,
        'historical_openids': [i.openid for i in identities[1:]],
        'previous_external_ids': profile.previous_external_ids or [],
        'overview': [
            (_('Chat Sessions'), counts['sessions']),
            (_('Messages'), counts['messages']),
            (_('Triage Sessions'), counts['triage']),
            (_('Upload Files'), counts['uploads']),
        ],
        'learning_profile': UserProfile.objects.filter(user=user).first(),
        'merge_count': merges.count(),
        'recent_merges': list(merges[:5]),
    }
