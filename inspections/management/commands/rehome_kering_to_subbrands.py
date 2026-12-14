"""Split an umbrella client's data onto its per-brand clients, keyed on the free-text
brand recorded on each inspection.

Brands used to be ``Division`` rows; after the client-grouping redesign a brand is its
own client and ``StoreInspection.brand_name`` is the label the importer writes. This
command groups the umbrella's inspections by brand and moves each group -- the store
locations they reference, the assets at those locations, and any batch whose inspections
all went to the same client -- onto that client.

The umbrella client is left in place holding whatever could not be matched, so the
operator sees the residue instead of losing it.

Safety: **dry-run is the default** and prints the brand -> client plan with row counts
and unmatched brands. ``--apply`` writes inside one transaction using bulk updates, which
bypass per-object audit logging -- take a ``pg_dump`` first. Idempotent: a re-run finds
nothing left under the umbrella and reports no work.
"""
from __future__ import annotations

import csv
import re

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

_NON_ALNUM = re.compile(r"[^a-z0-9]")


def _key(text):
    return _NON_ALNUM.sub("", (text or "").casefold())


class Command(BaseCommand):
    help = ("Split an umbrella client's inspections, locations, assets and batches onto "
            "per-brand clients using the free-text brand label.")

    def add_arguments(self, parser):
        parser.add_argument("--source-code", default="KER",
                            help="Company code of the umbrella client (default KER).")
        parser.add_argument("--apply", action="store_true",
                            help="Execute the move (default is dry-run, which writes nothing).")
        parser.add_argument("--set-group", metavar="CODE", default=None,
                            help="After applying, hang each matched client under the group "
                                 "company with this code (needs Company.parent_company).")
        parser.add_argument("--report", default=None,
                            help="Also write the brand -> client plan as CSV to this path.")

    def handle(self, *args, **opts):
        from assets.models import Asset
        from companies.models import Company, Location
        from inspections.models import InspectionBatch, StoreInspection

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

        # The brand label on inspections is the only brand signal once divisions are gone.
        labelled = list(StoreInspection.objects.filter(company=source)
                        .exclude(brand_name="")
                        .values_list("brand_name", flat=True).distinct())
        brands = sorted(labelled)
        if StoreInspection.objects.filter(company=source, brand_name="").exists():
            brands.append("")

        rows, matched, unmatched = [], [], []
        for brand in brands:
            ins_qs = (StoreInspection.objects.filter(company=source, brand_name="")
                      if brand == "" else
                      StoreInspection.objects.filter(company=source, brand_name__iexact=brand))
            target = clients.get(_key(brand)) if brand else None
            loc_ids = list(ins_qs.exclude(location__isnull=True)
                            .values_list("location_id", flat=True).distinct())
            rows.append({
                "brand": brand or "(no brand label)",
                "target_client": target.name if target else "",
                "inspections": ins_qs.count(),
                "locations": Location.objects.filter(
                    pk__in=loc_ids, company_id=source.pk).count(),
                "assets": Asset.objects.filter(
                    location_id__in=loc_ids, company_id=source.pk).count(),
                "status": "match" if target else "UNMATCHED",
            })
            (matched if target else unmatched).append((target, loc_ids, ins_qs))

        self._print_plan(rows, apply)
        totals = {k: sum(r[k] for r in rows) for k in ("inspections", "locations", "assets")}
        self._print_summary(source, matched, unmatched, totals, apply)
        if opts["report"]:
            self._write_report(rows, opts["report"])
        if unmatched and not apply:
            self.stdout.write(self.style.WARNING(
                f"{len(unmatched)} brand group(s) have no matching client -- left in place; "
                "create the client (or fix the brand text) before applying."))
        if not apply:
            return

        moved = {"inspections": 0, "locations": 0, "assets": 0, "batches": 0}
        # Decide batch ownership BEFORE any update: once inspections are moved, a
        # queryset like `batch.inspections.filter(company=source)` no longer sees the
        # rows it was planned from. A batch follows only when every one of its
        # inspections maps to the same client.
        batch_target = {}
        for batch in InspectionBatch.objects.filter(company=source):
            targets = set()
            decided = True
            for insp in batch.inspections.all():
                t = clients.get(_key(insp.brand_name)) if insp.brand_name else None
                if t is None:
                    decided = False
                    break
                targets.add(t.pk)
            if decided and len(targets) == 1:
                batch_target[batch.pk] = targets.pop()

        with transaction.atomic():
            for target, loc_ids, ins_qs in matched:
                moved["inspections"] += ins_qs.update(company=target)
                moved["locations"] += Location.objects.filter(
                    pk__in=loc_ids, company_id=source.pk).update(company=target)
                moved["assets"] += Asset.objects.filter(
                    location_id__in=loc_ids, company_id=source.pk).update(company=target)
            for batch_pk, target_pk in batch_target.items():
                moved["batches"] += InspectionBatch.objects.filter(
                    pk=batch_pk, company=source).update(company_id=target_pk)

        self.stdout.write(self.style.SUCCESS(
            f"Re-homed {moved['inspections']} inspections, {moved['locations']} locations, "
            f"{moved['assets']} assets, {moved['batches']} batches into {len(matched)} client(s)."))
        self.stdout.write(self.style.NOTICE(
            f"Left under {source.code!r}: "
            f"{StoreInspection.objects.filter(company=source).count()} inspections, "
            f"{Location.objects.filter(company=source).count()} locations, "
            f"{Asset.objects.filter(company=source).count()} assets. "
            "Verify, then delete the umbrella client."))
        if opts["set_group"]:
            self._set_group(opts["set_group"], matched)

    def _set_group(self, group_code, matched):
        from companies.models import Company

        if not any(f.name == "parent_company" for f in Company._meta.get_fields()):
            self.stdout.write(self.style.WARNING(
                "Company.parent_company is not present (group-hierarchy migration not "
                "deployed?); skipping --set-group."))
            return
        group = Company.objects.filter(code__iexact=group_code).first()
        if group is None:
            raise CommandError(f"--set-group company {group_code!r} not found")
        targets = {t.pk for t, _, _ in matched if t is not None}
        targets.discard(group.pk)
        with transaction.atomic():
            Company.objects.filter(pk__in=targets).update(parent_company=group)
        self.stdout.write(self.style.SUCCESS(
            f"Set parent_company={group.code!r} on {len(targets)} clients."))

    def _print_plan(self, rows, apply):
        verb = "Would re-home" if not apply else "Re-homing"
        for r in rows:
            mark = "" if r["status"] == "match" else "  [UNMATCHED -- left in place]"
            self.stdout.write(
                f"  {verb}: brand {r['brand']!r} -> {r['target_client'] or '(no client)'}  "
                f"inspections={r['inspections']} locations={r['locations']} "
                f"assets={r['assets']}{mark}")

    def _print_summary(self, source, matched, unmatched, totals, apply):
        verb = "Would re-home" if not apply else "Re-homed"
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"Umbrella: {source.name} (code {source.code})"))
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"{verb} {totals['inspections']} inspections, {totals['locations']} locations, "
            f"{totals['assets']} assets into {len(matched)} client(s); "
            f"{len(unmatched)} unmatched brand group(s)."))
        if apply:
            self.stdout.write(self.style.NOTICE("Committed in one transaction."))
        else:
            self.stdout.write(self.style.NOTICE(
                "DRY-RUN: nothing written. Add --apply to execute."))

    def _write_report(self, rows, path):
        fields = ["brand", "target_client", "inspections", "locations", "assets", "status"]
        with open(path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
