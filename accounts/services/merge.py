"""Reusable user-merge service (extracted from the merge_duplicate_users command).

``merge_users`` re-points every reverse relation of the duplicate to the survivor,
unions the user's own M2M fields, backfills blank contact detail, bumps the survivor's
Hongwen ``token_version`` when a profile exists, writes an ``AccountMergeLog`` row and
deletes the duplicate — all inside one transaction, after ``merge_preconditions``
refused any pair that cannot be merged safely.

By default a OneToOne the survivor already owns is a blocker (same contract as the
CLI command has always had). ``resolve_profiles=True`` additionally resolves the two
Hongwen profile OneToOnes explicitly — keep the survivor's profile, absorb the
duplicate's ``external_id`` into ``previous_external_ids``, drop the duplicate's
profile — which is what the automatic phone binding needs.
"""
from __future__ import annotations

from collections import Counter

from django.db import models as dm
from django.db import transaction

M2M_FIELDS = ('roles', 'managed_companies', 'managed_divisions', 'managed_locations',
              'service_cities', 'groups', 'user_permissions')
BACKFILL_FIELDS = ('email', 'phone_number', 'chinese_name', 'wechat_id', 'department')

# Reverse OneToOne accessors the resolver below may absorb instead of blocking.
_PROFILE_O2O = {'hongwen_profile', 'hongwen_learning_profile'}


class MergeConflict(Exception):
    """Raised when the pair cannot be merged safely; ``blockers`` holds the reasons."""

    def __init__(self, blockers):
        self.blockers = list(blockers)
        super().__init__('; '.join(self.blockers) or 'merge blocked')


def related_rows(obj):
    """(accessor, manager, count, on_delete_name, is_o2o, fk_field_name) for reverse relations."""
    out = []
    for rel in obj._meta.related_objects:
        acc = rel.get_accessor_name()
        if not acc:
            continue
        try:
            mgr = getattr(obj, acc)
        except Exception:
            # Reverse OneToOne raises RelatedObjectDoesNotExist when absent.
            continue
        is_o2o = isinstance(rel.field, dm.OneToOneField)
        try:
            n = 1 if is_o2o else mgr.count()
        except Exception:
            continue
        if not n:
            continue
        od = getattr(rel.field.remote_field, 'on_delete', None)
        out.append((acc, mgr, n, getattr(od, '__name__', str(od)), is_o2o, rel.field.name))
    return out


def merge_preconditions(survivor, duplicate, *, resolve_profiles: bool = False):
    """Human-readable blockers; an empty list means the pair is safe to merge."""
    from accounts.models import WeChatIdentity
    from hongwen.models import TriageSession

    blockers = []

    for acc, mgr, n, od, is_o2o, fname_fk in related_rows(duplicate):
        if not is_o2o:
            continue
        if resolve_profiles and acc in _PROFILE_O2O:
            continue
        try:
            already = getattr(survivor, acc)
        except Exception:
            already = None
        if already is not None:
            blockers.append(f'{acc}: survivor already owns one')

    # CompanyUser unique_together = ['user', 'company']
    if hasattr(survivor, 'company_memberships') and hasattr(duplicate, 'company_memberships'):
        surv_companies = set(survivor.company_memberships.values_list('company_id', flat=True))
        dup_companies = set(duplicate.company_memberships.values_list('company_id', flat=True))
        overlap = surv_companies & dup_companies
        if overlap:
            blockers.append(f'company_memberships: both accounts belong to company {sorted(overlap)}')

    # WeChatIdentity unique (appid, openid)
    dup_keys = set(WeChatIdentity.objects.filter(user=duplicate).values_list('appid', 'openid'))
    surv_keys = set(WeChatIdentity.objects.filter(user=survivor).values_list('appid', 'openid'))
    inter = dup_keys & surv_keys
    if inter:
        blockers.append(f'wechat_identities: openid already bound to survivor: {sorted(inter)}')

    # TriageSession unique (user, session_id)
    dup_triage = set(TriageSession.objects.filter(user=duplicate).values_list('session_id', flat=True))
    surv_triage = set(TriageSession.objects.filter(user=survivor).values_list('session_id', flat=True))
    inter = dup_triage & surv_triage
    if inter:
        blockers.append(f'triage_sessions: session_id already on survivor: {sorted(inter)}')

    return blockers


def merge_users(survivor, duplicate, *, trigger: str, phone_last4: str = '',
                resolve_profiles: bool = False) -> dict:
    """Merge ``duplicate`` into ``survivor``. Raises MergeConflict before any write."""
    from accounts.models import AccountMergeLog
    from hongwen.models import HongwenProfile, UserProfile

    blockers = merge_preconditions(survivor, duplicate, resolve_profiles=resolve_profiles)
    if blockers:
        raise MergeConflict(blockers)

    counts = Counter()
    with transaction.atomic():
        dup_profile = HongwenProfile.objects.filter(user=duplicate).first() if resolve_profiles else None
        surv_profile = HongwenProfile.objects.filter(user=survivor).first() if resolve_profiles else None

        # 1) re-point every reverse relation (children follow the survivor).
        for acc, mgr, n, od, is_o2o, fname_fk in related_rows(duplicate):
            if resolve_profiles and acc in _PROFILE_O2O:
                continue
            if is_o2o:
                obj = getattr(duplicate, acc)
                setattr(obj, fname_fk, survivor)
                obj.save()
            else:
                mgr.update(**{fname_fk: survivor})
            counts[acc] += n

        # 2) resolve the two Hongwen profile OneToOnes explicitly when asked to.
        if resolve_profiles:
            if dup_profile is not None:
                if surv_profile is None:
                    dup_profile.user = survivor
                    dup_profile.save(update_fields=['user', 'updated_at'])
                    surv_profile = dup_profile
                    counts['hongwen_profile'] += 1
                else:
                    absorbed = dup_profile.external_id
                    prev = list(surv_profile.previous_external_ids or [])
                    if absorbed and absorbed != surv_profile.external_id and absorbed not in prev:
                        prev.append(absorbed)
                    surv_profile.previous_external_ids = prev
                    # get_phone_number wrote the attested mobile onto THIS profile moments
                    # before the merge; dropping the profile would discard the number.
                    changed = ['previous_external_ids', 'updated_at']
                    for field in ('mobile', 'nickname', 'avatar'):
                        value = getattr(dup_profile, field, None)
                        if value and not getattr(surv_profile, field, None):
                            setattr(surv_profile, field, value)
                            changed.append(field)
                    surv_profile.save(update_fields=changed)
                    dup_profile.delete()
                    counts['hongwen_profile_absorbed'] += 1

            dup_learning = UserProfile.objects.filter(user=duplicate).first()
            if dup_learning is not None:
                surv_learning = UserProfile.objects.filter(user=survivor).first()
                if surv_learning is None:
                    UserProfile.objects.create(
                        user=survivor, weak_points=dup_learning.weak_points,
                        suggested_solutions=dup_learning.suggested_solutions,
                        notes=dup_learning.notes,
                    )
                    counts['hongwen_learning_profile'] += 1
                dup_learning.delete()

        # 3) union M2M, never replace.
        for fname in M2M_FIELDS:
            if hasattr(duplicate, fname):
                dup_ids = set(getattr(duplicate, fname).values_list('pk', flat=True))
                if dup_ids:
                    getattr(survivor, fname).add(*getattr(duplicate, fname).all())
                    counts[fname] += len(dup_ids)

        # 4) keep any contact detail the survivor lacks.
        for field in BACKFILL_FIELDS:
            if not getattr(survivor, field, None) and getattr(duplicate, field, None):
                setattr(survivor, field, getattr(duplicate, field))
        survivor.save()

        # 5) bump the surviving Hongwen profile: existing tokens must be re-earned.
        surviving_profile = HongwenProfile.objects.filter(user=survivor).first()
        if surviving_profile is not None:
            surviving_profile.token_version += 1
            surviving_profile.save(update_fields=['token_version', 'updated_at'])

        # 6) audit + delete the duplicate.
        log = AccountMergeLog.objects.create(
            kept_user=survivor,
            merged_username=duplicate.username,
            merged_user_id=duplicate.pk,
            phone_last4=(phone_last4 or '')[:4],
            trigger=trigger[:32],
            counts=dict(counts),
        )
        merged_username = duplicate.username
        duplicate.delete()

    return {'counts': dict(counts), 'log_id': str(log.pk), 'merged_username': merged_username}
