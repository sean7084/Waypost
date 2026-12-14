"""Move Kering health-check data from the single import umbrella onto sub-brand
clients, keyed by the brand Division the importer recorded.

Program A imported every 2026 sub-brand store under ONE umbrella company (default
code ``KER``) with a per-brand ``Division``. The redesign wants each sub-brand to be
its own *client* (owning orders/assets/locations) while a Kering *group* company
(``Company.parent_company``, added separately) provides unified authorization. This
command performs the ownership re-home:

  * each row (Location / StoreInspection / Asset) is repointed from the umbrella to
    the sub-brand client whose name/code matches its Division,
  * the now-meaningless umbrella Division link is cleared (all three are nullable),
  * optionally the surviving sub-brand clients are hung under a group company.

The umbrella ``Company`` and its ``Division`` rows are left in place: verify the
result, then delete them once nothing references them.

Safety: **dry-run is the default** and prints the full division -> client plan with
row counts and any unmatched divisions (left untouched for manual review). Only
``--apply`` writes, inside one transaction, via bulk updates that bypass per-object
audit logging -- take a ``pg_dump`` first. Idempotent: a re-run finds nothing left
under the umbrella and reports no work.
"""
from __future__ import annotations

import csv
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def _key(text):
    """Squash to lowercase alphanumerics so 'Gucci' matches company code 'GUCCI'."""
    return _NON_ALNUM.sub("", (text or "").casefold())


def _resolve_target(div, clients):
    """Match a division to a sub-brand client by its name then code, squashed."""
    return clients.get(_key(div.name)) or clients.get(_key(div.code))


class Command(BaseCommand):
    help = "Re-home Kering health-check data from one umbrella client onto sub-brand clients."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source-code",
            default="KER",
            help="Company code the import umbrella was created under (default KER).",
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Execute the re-home (default is dry-run, which writes nothing).",
        )
        parser.add_argument(
            "--set-group",
            metavar="CODE",
            default=None,
            help="After applying, hang each matched sub-brand under the group company "
                 "with this code via Company.parent_company (needs that field deployed).",
        )
        parser.add_argument(
            "--report",
            default=None,
            help="Also write the division -> client plan as CSV to this path.",
        )

    def handle(self, *args, **opts):
        from assets.models import Asset
        from companies.models import Company, Division, Location
        from inspections.models import StoreInspection

        source = Company.objects.filter(code__iexact=opts["source_code"]).first()
        if source is None:
            raise CommandError(f"No company with code {opts['source_code']!r}")
        apply = opts["apply"]

        clients = {}
        for c in Company.objects.exclude(pk=source.pk):
            for raw in (c.name, c.code):
                k = _key(raw)
                if k:
                    clients.setdefault(k, c)

        matched, unmatched, rows = [], [], []
        for div in source.divisions.all():
            target = _resolve_target(div, clients)
            counts = {
                "locations": Location.objects.filter(company=source, division=div).count(),
                "inspections": StoreInspection.objects.filter(company=source, division=div).count(),
                "assets": Asset.objects.filter(company=source, division=div).count(),
            }
            (matched if target else unmatched).append((div, target))
            rows.append({"division": div.name, "division_code": div.code,
                         "target_client": target.name if target else "", **counts})

        self._print_plan(rows, apply)
        totals = {k: sum(r[k] for r in rows) for k in ("locations", "inspections", "assets")}
        self._print_summary(source, matched, unmatched, totals, apply)
        if opts["report"]:
            self._write_report(rows, opts["report"])

        if not apply:
            return

        moved = {"locations": 0, "inspections": 0, "assets": 0}
        with transaction.atomic():
            for div, target in matched:
                moved["locations"] += Location.objects.filter(
                    company=source, division=div).update(company=target, division=None)
                moved["inspections"] += StoreInspection.objects.filter(
                    company=source, division=div).update(company=target, division=None)
                moved["assets"] += Asset.objects.filter(
                    company=source, division=div).update(company=target, division=None)

        self.stdout.write(self.style.SUCCESS(
            f"Re-homed {moved['locations']} locations, {moved['inspections']} inspections, "
            f"{moved['assets']} assets into {len(matched)} client(s)."))
        self.stdout.write(self.style.NOTICE(
            f"Left under {source.code!r}: "
            f"{Location.objects.filter(company=source).count()} locations, "
            f"{Asset.objects.filter(company=source).count()} assets (unmatched divisions). "
            "Verify, then delete the umbrella company and its divisions."))

        if opts["set_group"]:
            self._set_group(source, opts["set_group"], matched)

    # ---- optional group parenting (needs Company.parent_company deployed) ----
    def _set_group(self, source, group_code, matched):
        from companies.models import Company

        if not any(f.name == "parent_company" for f in Company._meta.get_fields()):
            self.stdout.write(self.style.WARNING(
                "Company.parent_company is not present (group-hierarchy migration not "
                "deployed?); skipping --set-group."))
            return
        group = Company.objects.filter(code__iexact=group_code).first()
        if group is None:
            raise CommandError(f"--set-group company {group_code!r} not found")
        targets = {t.pk: t for _, t in matched if t is not None}
        if group.pk in targets:
            raise CommandError("--set-group company cannot itself be a re-home target")
        with transaction.atomic():
            Company.objects.filter(pk__in=targets).update(parent_company=group)
        self.stdout.write(self.style.SUCCESS(
            f"Set parent_company={group.code!r} on {len(targets)} sub-brand clients."))

    # ---- reporting ----
    def _print_plan(self, rows, apply):
        verb = "Would re-home" if not apply else "Re-homing"
        for r in rows:
            mark = "" if r["target_client"] else "  [UNMATCHED -- left in place]"
            self.stdout.write(
                f"  {verb}: division {r['division']!r} (code {r['division_code']!r}) "
                f"-> {r['target_client'] or '(no client)'}  "
                f"locations={r['locations']} inspections={r['inspections']} "
                f"assets={r['assets']}{mark}")

    def _print_summary(self, source, matched, unmatched, totals, apply):
        verb = "Would re-home" if not apply else "Re-homed"
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Umbrella: {source.name} (code {source.code})"))
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"{verb} {totals['locations']} locations, {totals['inspections']} inspections, "
            f"{totals['assets']} assets into {len(matched)} client(s); "
            f"{len(unmatched)} unmatched division(s)."))
        if apply:
            self.stdout.write(self.style.NOTICE("Committed in one transaction."))
        else:
            self.stdout.write(self.style.NOTICE(
                "DRY-RUN: nothing written. Add --apply to execute."))

    def _write_report(self, rows, path):
        fields = ["division", "division_code", "target_client",
                  "locations", "inspections", "assets"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
