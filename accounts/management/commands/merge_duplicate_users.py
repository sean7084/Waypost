"""Merge duplicate user accounts, keeping the credential/permission-bearing one.

Duplicates arose because staff sign-in and Hongwen (WeChat) customer sign-in were
provisioned separately: the base account holds the email, usable password and admin
roles, while the suffixed duplicate holds the ``HongwenProfile`` and its chat history.
Merging gives one account that is both staff and customer.

Safety:
  * dry-run by default; prints exactly what would move, merge or block
  * refuses to guess: a OneToOne the survivor already owns is a CONFLICT and aborts
    the whole pair rather than silently overwriting either record
  * many-to-many relations (roles, managed clients, service cities) are unioned, never
    replaced, so the survivor cannot lose authority it already had
  * everything happens in one transaction; take a pg_dump before --apply

Usage:
  merge_duplicate_users --keep alice@x.com --merge alice@x.com_h7
  merge_duplicate_users --auto            # find "<name>_hN" -> "<name>" pairs
  merge_duplicate_users --phone 13800138000   # find the pair by a phone number
  ... --apply                             # execute (default is dry-run)
"""
from __future__ import annotations

import re
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from accounts.services.merge import (
    M2M_FIELDS, MergeConflict, merge_preconditions, merge_users, related_rows,
)

SUFFIX = re.compile(r'^(?P<base>.+)_(?:h\d+|dup\d*)$')


def _has_authority(user):
    return bool(user.has_usable_password() or user.is_staff or user.is_superuser
                or user.roles.exists())


class Command(BaseCommand):
    help = "Merge duplicate user accounts into the credential/permission-bearing survivor."

    def add_arguments(self, parser):
        parser.add_argument('--keep', help='Username of the account to keep.')
        parser.add_argument('--merge', help='Username of the duplicate to absorb and delete.')
        parser.add_argument('--auto', action='store_true',
                            help='Find "<name>_hN"/"<name>_dupN" duplicates whose base exists.')
        parser.add_argument('--phone', help='Find the pair by a phone number (normalised).')
        parser.add_argument('--apply', action='store_true',
                            help='Execute the merge (default is dry-run).')

    def handle(self, *args, **opts):
        from accounts.models import User
        from utils.phone import normalise_phone

        apply = opts['apply']
        pairs = []
        if opts['phone']:
            from hongwen.models import HongwenProfile
            digits = normalise_phone(opts['phone'])
            if not digits:
                raise CommandError('--phone needs at least 7 digits.')
            phone_users = {u.pk: u for u in User.objects.filter(is_active=True)
                           if normalise_phone(u.phone_number) == digits}
            mobile_users = {pr.user_id: pr.user for pr in HongwenProfile.objects.select_related('user')
                            if normalise_phone(pr.mobile) == digits}
            if len(phone_users) != 1 or len(mobile_users) != 1:
                detail = 'User.phone_number: %s | HongwenProfile.mobile: %s' % (
                    ', '.join(u.username for u in phone_users.values()) or '(none)',
                    ', '.join(u.username for u in mobile_users.values()) or '(none)',
                )
                raise CommandError(
                    '--phone %s: need exactly one account whose phone_number matches and one Hongwen '
                    'profile whose mobile matches. Found %s' % (digits, detail))
            phone_user = next(iter(phone_users.values()))
            mobile_user = next(iter(mobile_users.values()))
            if phone_user.pk == mobile_user.pk:
                raise CommandError(
                    '--phone %s: both sides are the same account (%s); nothing to merge.'
                    % (digits, phone_user.username))
            authoritative = [u for u in (phone_user, mobile_user) if _has_authority(u)]
            if len(authoritative) != 1:
                raise CommandError(
                    '--phone %s: ambiguous direction (authority-bearing: %s); '
                    'use --keep/--merge explicitly.'
                    % (digits, ', '.join(u.username for u in authoritative) or 'none'))
            survivor = authoritative[0]
            duplicate = mobile_user if survivor.pk == phone_user.pk else phone_user
            pairs.append((survivor, duplicate))
            self.stdout.write(f'  phone {digits}: keep {survivor.username} <- merge {duplicate.username}')
        elif opts['auto']:
            for u in User.objects.all().order_by('username'):
                m = SUFFIX.match(u.username or '')
                if not m:
                    continue
                base = User.objects.filter(username=m.group('base')).first()
                if base and base.pk != u.pk:
                    pairs.append((base, u))
            if not pairs:
                self.stdout.write(self.style.NOTICE('No duplicate pairs found.'))
                return
        elif opts['keep'] and opts['merge']:
            base = User.objects.filter(username=opts['keep']).first()
            dup = User.objects.filter(username=opts['merge']).first()
            if base is None:
                raise CommandError(f'--keep account not found: {opts["keep"]}')
            if dup is None:
                raise CommandError(f'--merge account not found: {opts["merge"]}')
            if base.pk == dup.pk:
                raise CommandError('--keep and --merge must be different accounts')
            pairs.append((base, dup))
        else:
            raise CommandError('Provide --keep and --merge, --auto, or --phone.')

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{"APPLYING" if apply else "DRY-RUN"} — {len(pairs)} pair(s)'))
        moved_total, blocked = Counter(), []
        for base, dup in pairs:
            ok = self._plan_pair(base, dup, apply, moved_total)
            if not ok:
                blocked.append((base.username, dup.username))

        self.stdout.write(self.style.MIGRATE_HEADING(
            f'Totals: {dict(moved_total) if moved_total else "nothing to move"}'))
        if blocked:
            self.stdout.write(self.style.ERROR(
                f'{len(blocked)} pair(s) BLOCKED (not merged): {blocked}'))
            raise CommandError('Resolve the conflicts above before merging those pairs.')
        if not apply:
            self.stdout.write(self.style.NOTICE('DRY-RUN: nothing written. Add --apply.'))
        else:
            self.stdout.write(self.style.SUCCESS('All requested merges committed.'))

    def _plan_pair(self, base, dup, apply, totals):
        self.stdout.write(f'\n  keep {base.username}  <-  merge {dup.username}')
        self.stdout.write(f'    keep : active={base.is_active} usable_pw={base.has_usable_password()} '
                          f'email={base.email or "(blank)"}')
        self.stdout.write(f'    merge: active={dup.is_active} usable_pw={dup.has_usable_password()} '
                          f'email={dup.email or "(blank)"}')

        conflicts = merge_preconditions(base, dup)
        for blocker in conflicts:
            self.stdout.write(self.style.ERROR(f'    CONFLICT {blocker}'))

        for acc, mgr, n, od, is_o2o, fname_fk in related_rows(dup):
            self.stdout.write(f'    move {acc}: {n}' + ('  [OneToOne]' if is_o2o else ''))
            totals[acc] += n

        # many-to-many on the user itself must be unioned, never replaced
        for fname in M2M_FIELDS:
            if not hasattr(dup, fname):
                continue
            dup_ids = set(getattr(dup, fname).values_list('pk', flat=True))
            if not dup_ids:
                continue
            base_ids = set(getattr(base, fname).values_list('pk', flat=True))
            gain = dup_ids - base_ids
            self.stdout.write(f'    union {fname}: +{len(gain)} '
                              f'(survivor keeps its own {len(base_ids)})')
            totals[fname] += len(gain)

        if conflicts:
            self.stdout.write(self.style.ERROR('    -> NOT merged; resolve conflicts first'))
            return False

        if not apply:
            self.stdout.write(self.style.NOTICE('    -> would delete the duplicate account'))
            return True

        try:
            merge_users(base, dup, trigger='cli')
        except MergeConflict as exc:
            self.stdout.write(self.style.ERROR(f'    -> NOT merged: {exc}'))
            return False
        self.stdout.write(self.style.SUCCESS('    -> merged and duplicate deleted'))
        return True
