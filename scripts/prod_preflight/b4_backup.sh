#!/usr/bin/env bash
# B4: take a pre-deploy dump and PROVE it is restorable. Uploaded and executed by
# scripts/prod_readonly_preflight.sh rather than inlined, because an inline payload under
# `ssh ... sudo -S bash -c "..."` has its $(...) and ${...} expanded by the login shell before
# the runner sees them - which silently produced `db__<empty>_pre.dmp` and an empty table count.
#
# Success is not "a file exists": it is a dump whose TOC actually lists tables.
set -uo pipefail

SOCK=unix:///run/user/1004/docker.sock
STAMP=$(date +%Y%m%d_%H%M%S)
DEST=/srv/waypost/backups/db_${STAMP}_pre.dmp

if ! docker -H "$SOCK" exec waypost_db pg_dump -U waypost_django -d waypost_db -Fc -f /tmp/pre.dump; then
  echo 'BACKUP_RESULT=pg_dump_failed TABLES=0'
  exit 1
fi
# pg_restore -l lines look like `219; 1259 16385 TABLE public t1 owner`: field 4 is the object
# type, and field 5 separates TABLE from TABLE DATA. An anchored `grep '^TABLE '` matches nothing.
# The host has no pg_restore (confirmed by this same preflight). Every repo document
# runs it inside the db container, so verify the dump while it is still in there,
# before copying it out to a path the container cannot see.
if ! docker -H "$SOCK" exec waypost_db pg_restore -l /tmp/pre.dump > /tmp/wp_toc.txt 2>&1; then
  rm -f /tmp/wp_toc.txt
  echo "BACKUP_RESULT=toc_unreadable PATH=$DEST TABLES=0"
  exit 1
fi
if ! docker -H "$SOCK" cp waypost_db:/tmp/pre.dump "$DEST"; then
  docker -H "$SOCK" exec waypost_db rm -f /tmp/pre.dump
  echo 'BACKUP_RESULT=copy_failed PATH=$DEST TABLES=0'
  exit 1
fi
docker -H "$SOCK" exec waypost_db rm -f /tmp/pre.dump

grep -v '^;' /tmp/wp_toc.txt | grep -v '^[[:space:]]*$' > /tmp/wp_entries.txt || true
TABLES=$(awk '$4=="TABLE" && $5!="DATA" {c++} END {print c+0}' /tmp/wp_entries.txt)
BYTES=$(wc -c < "$DEST" 2>/dev/null || echo 0)
rm -f /tmp/wp_toc.txt /tmp/wp_entries.txt

echo "BACKUP_RESULT=ok PATH=$DEST TABLES=$TABLES BYTES=$BYTES"
[ "$TABLES" -gt 0 ] || exit 1
