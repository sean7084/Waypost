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
  ... --apply                             # execute (default is dry-run)
"""
from __future__ import annotations

import re
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import models as dm
from django.db import transaction

SUFFIX = re.compile(r'^(?P<base>.+)_(?:h\d+|dup\d*)$')


def _related_rows(obj):
    """(accessor, manager, count, on_delete_name) for every reverse relation."""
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
        out.append((acc, mgr, n, getattr(od, '__name__', str(od)), is_o2o,
                    rel.field.name))
    return out


class Command(BaseCommand):
    help = "Merge duplicate user accounts into the credential/permission-bearing survivor."

    def add_arguments(self, parser):
        parser.add_argument('--keep', help='Username of the account to keep.')
        parser.add_argument('--merge', help='Username of the duplicate to absorb and delete.')
        parser.add_argument('--auto', action='store_true',
                            help='Find "<name>_hN"/"<name>_dupN" duplicates whose base exists.')
        parser.add_argument('--apply', action='store_true',
                            help='Execute the merge (default is dry-run).')

    def handle(self, *args, **opts):
        from accounts.models import User

        apply = opts['apply']
        pairs = []
        if opts['auto']:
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
            raise CommandError('Provide --keep and --merge, or --auto.')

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

        conflicts = []
        for acc, mgr, n, od, is_o2o, fname_fk in _related_rows(dup):
            if is_o2o:
                try:
                    already = getattr(base, acc)
                except Exception:
                    already = None
                if already is not None:
                    conflicts.append(f'{acc}: survivor already owns one')
                    self.stdout.write(self.style.ERROR(f'    CONFLICT {acc} (survivor owns one)'))
                    continue
            self.stdout.write(f'    move {acc}: {n}' + ('  [OneToOne]' if is_o2o else ''))
            totals[acc] += n

        # many-to-many on the user itself must be unioned, never replaced
        for fname in ('roles', 'managed_companies', 'managed_divisions',
                      'managed_locations', 'service_cities', 'groups', 'user_permissions'):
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

        with transaction.atomic():
            for acc, mgr, n, od, is_o2o, fname_fk in _related_rows(dup):
                if is_o2o:
                    obj = getattr(dup, acc)
                    setattr(obj, fname_fk, base)
                    obj.save()
                else:
                    mgr.update(**{fname_fk: base})
            for fname in ('roles', 'managed_companies', 'managed_divisions',
                          'managed_locations', 'service_cities', 'groups', 'user_permissions'):
                if hasattr(dup, fname):
                    getattr(base, fname).add(*getattr(dup, fname).all())
            # Preserve any contact detail the survivor lacks rather than discarding it.
            for field in ('email', 'phone_number', 'chinese_name', 'wechat_id', 'department'):
                if not getattr(base, field, None) and getattr(dup, field, None):
                    setattr(base, field, getattr(dup, field))
            base.save()
            dup.delete()
        self.stdout.write(self.style.SUCCESS('    -> merged and duplicate deleted'))
        return True
