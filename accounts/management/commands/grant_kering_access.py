"""Grant a user Kering data access (existing scoping; no schema change).

Brands are ``companies.Division`` rows under Company "Kering". Authorization is
scoped by ``User.managed_company`` (company-wide) and ``User.managed_divisions``
(per-brand) -- but only once the user holds the ``it_administrator`` role, so this
command adds that role (unioning, never replacing existing roles) before setting
scope. Idempotent; ``--dry-run`` prints the intended change.

Note (accepted caveat): brand-scoped users get asset-register isolation, but the
inspections module shows any it_administrator all Kering inspections/batches.
"""
from django.core.management.base import BaseCommand, CommandError

from accounts.models import AdminRole
from companies.models import Company, Division


class Command(BaseCommand):
    help = 'Grant a Kering user the it_administrator role and company/division scope.'

    def add_arguments(self, parser):
        parser.add_argument('--username', required=True)
        parser.add_argument('--scope', choices=['company', 'divisions'], required=True)
        parser.add_argument('--divisions', default='', help='Comma-separated Division names.')
        parser.add_argument('--company-name', default='Kering')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        user = User.objects.filter(username=opts['username']).first()
        if user is None:
            raise CommandError(f'User not found: {opts["username"]}')
        company = Company.objects.filter(name=opts['company_name']).first()
        if company is None:
            raise CommandError(f'Company not found: {opts["company_name"]}')

        admin_role = AdminRole.objects.filter(code='it_administrator').first()
        if admin_role is None:
            raise CommandError("AdminRole 'it_administrator' missing; run the roles seed.")

        divisions = []
        if opts['scope'] == 'divisions':
            names = [n.strip() for n in opts['divisions'].split(',') if n.strip()]
            divisions = list(Division.objects.filter(company=company, name__in=names))
            missing = set(names) - {d.name for d in divisions}
            if missing:
                raise CommandError(f'Unknown divisions for {company.name}: {", ".join(sorted(missing))}')

        prefix = '[DRY RUN] ' if opts['dry_run'] else ''
        if opts['dry_run']:
            target = 'company-wide' if opts['scope'] == 'company' else f'divisions={[d.name for d in divisions]}'
            self.stdout.write(f'{prefix}would add role it_administrator and set {target} for {user.username}')
            return

        user.roles.add(admin_role)  # union; existing roles preserved
        if opts['scope'] == 'company':
            user.managed_company = company
            user.managed_divisions.clear()
            user.save(update_fields=['managed_company', 'updated_at'])
            outcome = f'managed_company={company.name}'
        else:
            user.managed_company = None
            user.save(update_fields=['managed_company', 'updated_at'])
            user.managed_divisions.set(divisions)
            outcome = f'managed_divisions={[d.name for d in divisions]}'
        self.stdout.write(self.style.SUCCESS(f'Granted access to {user.username}: it_administrator + {outcome}'))
