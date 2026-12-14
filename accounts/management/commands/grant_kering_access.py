"""Grant a user Kering data access through client scope.

Brands are now clients in their own right (the 2026 re-home moved each brand onto its
own Company and parented them under the Kering group), so access is expressed with
``User.managed_companies``. Naming the group is enough: group scoping expands a managed
client to all of its descendants, so granting the Kering group reaches every sub-brand
without listing them. Adds the ``it_administrator`` role by union (never replacing
existing roles). Idempotent; ``--dry-run`` prints the intended change.
"""
from django.core.management.base import BaseCommand, CommandError

from accounts.models import AdminRole
from companies.models import Company


class Command(BaseCommand):
    help = 'Grant a user the it_administrator role and the named client scope.'

    def add_arguments(self, parser):
        parser.add_argument('--username', required=True)
        parser.add_argument('--company-name', required=True,
                            help='Client (or group) to grant; a group grants its sub-clients too.')
        parser.add_argument('--replace', action='store_true',
                            help='Replace existing client scope instead of adding to it.')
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

        descendants = company.get_descendant_ids()
        current = set(user.managed_companies.values_list('id', flat=True))
        wanted = set(descendants) if opts['replace'] else current | set(descendants)
        label = (f'replacing scope with {company.name}' if opts['replace']
                 else f'adding {company.name}')

        if opts['dry_run']:
            self.stdout.write(
                f'[DRY RUN] would ensure role it_administrator and {label} '
                f'({len(wanted)} clients incl. descendants) for {user.username}')
            return

        user.roles.add(admin_role)  # union; existing roles preserved
        if opts['replace']:
            user.managed_companies.clear()
        user.managed_companies.add(*Company.objects.filter(id__in=descendants))
        self.stdout.write(self.style.SUCCESS(
            f'Granted {user.username}: it_administrator + {company.name} '
            f'({len(descendants)} clients reachable incl. sub-clients)'))
