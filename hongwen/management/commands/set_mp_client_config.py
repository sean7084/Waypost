"""Set or show the mini-program minimum-version gate (HongwenClientConfig singleton)."""
from django.core.management.base import BaseCommand, CommandError

from hongwen.models import HongwenClientConfig

CLIENT_FIELDS = {
    'hongwen': ('hongwen_min_version', 'hongwen_latest_version', 'hongwen_force_update'),
    'staff': ('staff_min_version', 'staff_latest_version', 'staff_force_update'),
}


class Command(BaseCommand):
    help = 'Set or show the minimum-version gate for the Hongwen and staff mini-programs.'

    def add_arguments(self, parser):
        parser.add_argument('--client', choices=sorted(CLIENT_FIELDS), help='Which mini-program to configure.')
        parser.add_argument('--min-version', dest='min_version', help='Clients below this version are gated.')
        parser.add_argument('--latest-version', dest='latest_version', help='Latest published client version.')
        parser.add_argument(
            '--force-update',
            dest='force_update',
            action='store_true',
            default=None,
            help='Clients below min_version are blocked until they update.',
        )
        parser.add_argument(
            '--no-force-update',
            dest='force_update',
            action='store_false',
            help='Disable blocking (min_version is informational only).',
        )
        parser.add_argument('--show', action='store_true', help='Print the stored configuration.')

    def handle(self, *args, **options):
        config = HongwenClientConfig.get_solo()
        client = options.get('client')
        if options['show'] or not client:
            self._print_config(config, client)
            if not client:
                return

        min_field, latest_field, force_field = CLIENT_FIELDS[client]
        updates = {}
        if options.get('min_version') is not None:
            updates[min_field] = options['min_version'].strip()
        if options.get('latest_version') is not None:
            updates[latest_field] = options['latest_version'].strip()
        if options.get('force_update') is not None:
            updates[force_field] = bool(options['force_update'])
        if not updates:
            raise CommandError(
                'Nothing to update: pass --min-version, --latest-version, --force-update/--no-force-update, or --show.'
            )

        # update_or_create only writes the supplied fields, so a partial update
        # cannot clobber the other client's settings in the shared singleton row.
        config, _ = HongwenClientConfig.objects.update_or_create(pk=1, defaults=updates)
        self.stdout.write(self.style.SUCCESS(f'Updated {client} client config.'))
        self._print_config(config, client)

    def _print_config(self, config, client=None):
        clients = [client] if client else ['hongwen', 'staff']
        for name in clients:
            min_field, latest_field, force_field = CLIENT_FIELDS[name]
            self.stdout.write(
                f'{name}: min_version={getattr(config, min_field)!r} '
                f'latest_version={getattr(config, latest_field)!r} '
                f'force_update={bool(getattr(config, force_field))}'
            )
