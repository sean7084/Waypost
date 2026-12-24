"""Resolve a field engineer by Chinese name or phone, creating one on miss."""
from django.contrib.auth import get_user_model

from utils.phone import normalise_phone


def _find_engineer(query):
    User = get_user_model()
    roster = User.objects.filter(is_active=True, roles__code='inspection_engineer')
    digits = normalise_phone(query)
    if digits:
        for user in roster.exclude(phone_number=''):
            if normalise_phone(user.phone_number) == digits:
                return user
        return None
    return roster.filter(chinese_name__iexact=query).first() or roster.filter(
        username__iexact=query
    ).first()


def _unique_username(base):
    User = get_user_model()
    candidate = base
    suffix = 2
    while User.objects.filter(username=candidate).exists():
        candidate = f'{base}_{suffix}'
        suffix += 1
    return candidate


def resolve_or_create_engineer(query, create=True):
    """Return ``(user, created)`` for a field engineer identified by name or phone.

    A phone number identifies the person but is not a name, so a phone-created
    account keeps a blank ``chinese_name`` for the profile-completion step.
    """
    query = (query or '').strip()
    if not query:
        return None, False
    fe = _find_engineer(query)
    if fe is not None or not create:
        return fe, False
    User = get_user_model()
    digits = normalise_phone(query)
    fe = User.objects.create_user(
        username=_unique_username(f'fe_{query[:20]}'.replace(' ', '_')),
        chinese_name='' if digits else query,
        phone_number=digits,
    )
    fe.set_admin_roles([User.AdminRole.INSPECTION_ENGINEER])
    return fe, True
