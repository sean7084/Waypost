#!/usr/bin/env bash
# READ-ONLY release preflight for the Waypost production ECS.
#
# Purpose: collapse the plan's §9 A1-A3 and §3 B1-B4 reads into ONE command that ends with an
# explicit GO / NO-GO verdict, because the decision they feed (whether to overwrite prod
# credentials, whether a restore point exists) is currently reconstructed by hand from several
# document sections.
#
# With no flag it never writes to the host beyond temp files it removes. The one step that does
# create an artifact - the pre-deploy database dump - is behind --with-backup, so "I ran the
# preflight" can never accidentally mean "I changed production".
#
# Usage:
#   scripts/prod_readonly_preflight.sh [--with-backup]
#
# Overridable environment (all defaults match docs/DEPLOYMENT.md and the ops KB):
#   WP_HOST WP_PORT WP_USER WP_SSH_KEY WP_OPS_ENV WP_HEALTH WP_OUT WP_SSH_BIN WP_SCP_BIN WP_SCRIPT_DIR
#
# Nothing here prints a secret: the remote side reports sha256 prefixes and last four characters
# only, which is the comparison basis the release procedure uses.

set -uo pipefail

HOST="${WP_HOST:-47.120.31.129}"
PORT="${WP_PORT:-49153}"
REMOTE_USER="${WP_USER:-sean}"
SSH_KEY="${WP_SSH_KEY:-$HOME/.ssh/waypost_prod}"
OPS_ENV="${WP_OPS_ENV:-/c/Users/sean_/OneDrive/Code/HengJi/aliyun_i-f8z9x44twyxnq0w6j1pf/.env}"
HEALTH_URL="${WP_HEALTH:-https://waypost.istore-tech.cn/healthz/}"
OUT_DIR="${WP_OUT:-./preflight_$(date +%Y%m%d_%H%M%S)}"
SSH_BIN="${WP_SSH_BIN:-ssh}"
SCP_BIN="${WP_SCP_BIN:-scp}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_DIR="${WP_SCRIPT_DIR:-$HERE/prod_preflight}"

WITH_BACKUP=0
[ "${1:-}" = "--with-backup" ] && WITH_BACKUP=1

# Local credential fingerprints are computed at run time from the repo's .env using the SAME
# extractor as the remote probe, so no credential-derived value (not even a last-four) is committed
# to git, and the comparison stays correct after a rotation. It answers only "same key or not" -
# never treat a sha8 prefix as an absolute identity across different tools.
LOCAL_ENV="${WP_LOCAL_ENV:-$(cd "$HERE/.." && pwd)/.env}"
declare -A LOCAL_FP=()
if [ -r "$LOCAL_ENV" ]; then
  for k in QWEN_API_KEY VOLCENGINE_API_KEY VOLCENGINE_SPEECH_API_KEY VOLCENGINE_RESOURCE_ID; do
    v=$(sed -n "s/^${k}=//p" "$LOCAL_ENV" | head -1 | tr -d '
"')
    if [ -n "$v" ]; then
      LOCAL_FP[$k]="$(printf '%s' "$v" | sha256sum | cut -c1-8)|${v: -4}|${#v}"
    fi
  done
  printf 'local reference: %d credential(s) fingerprinted from %s
' "${#LOCAL_FP[@]}" "$LOCAL_ENV"
else
  printf 'local reference: none (%s unreadable)
' "$LOCAL_ENV"
fi

BLOCKERS=(); WARNINGS=(); OKS=()
block()  { BLOCKERS+=("$1"); printf '  BLOCK  %s\n' "$1"; }
warn()   { WARNINGS+=("$1"); printf '  WARN   %s\n' "$1"; }
ok()     { OKS+=("$1");      printf '  OK     %s\n' "$1"; }
note()   { printf '  ..     %s\n' "$1"; }

ssh_run() {
  # No -n: the sudo chain feeds the password through this connection stdin, and -n
  # redirects stdin from /dev/null, which made every 'sudo -S' fail with
  # 'no password was provided' while plain ssh worked. Remote commands here never
  # read stdin themselves (they run with sh -c and never pipe from /dev/stdin).
  "$SSH_BIN" -i "$SSH_KEY" -p "$PORT" -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new "$REMOTE_USER@$HOST" "$@"
}

scp_put() { "$SCP_BIN" -i "$SSH_KEY" -P "$PORT" -o BatchMode=yes -q "$@"; }

sudo_run() {
  # Transport the payload base64-encoded. Base64's alphabet contains no quote, $, backslash or
  # newline, so the command survives ssh -> sudo -S -> bash -c untouched and no caller has to
  # hand-escape through three layers. Both bugs found in this tool came from that hand-escaping.
  local pw="$1" payload b64
  payload="$2"
  b64="$(printf '%s' "$payload" | base64 | tr -d '\n')"
  if [ -z "$b64" ]; then
    echo "sudo_run: empty payload, refusing" >&2
    return 70
  fi
  printf '%s\n' "$pw" | ssh_run "sudo -S -p '' bash -c 'echo $b64 | base64 -d | bash'"
}

[ -d "$OUT_DIR" ] || mkdir -p "$OUT_DIR"
say() { printf '\n== %s\n' "$1"; }

if [ ! -f "$OPS_ENV" ]; then
  echo "cannot read ops KB env at $OPS_ENV (set WP_OPS_ENV)"; exit 2
fi
PW="$(sed -n 's/^SERVER_ADMIN_PASSWORD=//p' "$OPS_ENV" | head -1 | tr -d '\r' | sed 's/^["'\'']//; s/["'\'']$//')"
if [ -z "$PW" ]; then echo "SERVER_ADMIN_PASSWORD not found in $OPS_ENV"; exit 2; fi

say "A1 connectivity and baseline"
if id_out="$(ssh_run 'id' 2>&1)"; then
  ok "ssh as $REMOTE_USER@$HOST: $(printf '%s' "$id_out" | head -1)"
else
  block "ssh failed: $(printf '%s' "$id_out" | head -1)"
fi

health="$(curl -sL --max-time 25 "$HEALTH_URL" || true)"
printf '%s\n' "$health" > "$OUT_DIR/healthz.json"
# Here-string, not a pipe: under set -o pipefail a `grep -q` that exits on its first match
  # can SIGPIPE its producer, and the pipeline then reports failure for a HEALTHY host.
  if grep -q '"status": *"ok"' <<< "$health"; then
  ver="$(printf '%s' "$health" | sed -n 's/.*"version": *"\([^"]*\)".*/\1/p')"
  rev="$(printf '%s' "$health" | sed -n 's/.*"revision": *"\([^"]*\)".*/\1/p')"
  ok "healthz ok (version=$ver revision=$rev) - recorded to $OUT_DIR/healthz.json"
  # Remember the pre-deploy version so a later run can prove the deploy actually happened.
  printf 'version=%s\nrevision=%s\n' "$ver" "$rev" > "$OUT_DIR/baseline_version.txt"
else
  block "healthz did not report ok: ${health:-<empty>} - empty output is UNKNOWN, not healthy"
fi

say "A2 production configuration (read-only)"
if [ ! -f "$SCRIPT_DIR/a2_read.sh" ]; then
  block "missing $SCRIPT_DIR/a2_read.sh (set WP_SCRIPT_DIR)"
else
  scp_put "$SCRIPT_DIR/a2_read.sh" "$REMOTE_USER@$HOST:/tmp/wp_a2.sh" >/dev/null 2>&1 \
    && sudo_run "$PW" "sed -i 's/\r$// g' /tmp/wp_a2.sh; bash /tmp/wp_a2.sh > /tmp/wp_a2.out 2>&1; cat /tmp/wp_a2.out; rm -f /tmp/wp_a2.sh" \
      > "$OUT_DIR/a2.txt" 2>&1
  if [ -s "$OUT_DIR/a2.txt" ] && grep -q -- '--- fingerprint ---' "$OUT_DIR/a2.txt"; then
    ok "a2_read.sh ran; full output in $OUT_DIR/a2.txt"

    # --- model overrides must exist, else the code falls back to defaults that 404 on the account
    for var in PRIMARY_VISION_MODEL PRIMARY_OMNI_MODEL; do
      if grep -q "^${var}=" "$OUT_DIR/a2.txt"; then
        ok "$var is set in production"
      else
        block "$var NOT set - code would fall back to a default that returns HTTP 404 on this account"
      fi
    done
    if grep -q '^PRIMARY_EMBED_MODEL=qwen/text-embedding-v4' "$OUT_DIR/a2.txt"; then
      ok "PRIMARY_EMBED_MODEL still frozen to qwen/text-embedding-v4"
    else
      block "PRIMARY_EMBED_MODEL is not the frozen value - re-embedding invalidates every stored vector"
    fi

    # --- key comparison
    note "credential comparison (same extractor on both sides):"
    while IFS='|' read -r kind key sha8 last4 len; do
      [ "$kind" = "FP" ] || continue
      local_val="${LOCAL_FP[$key]:-}"
      if [ -z "$local_val" ]; then
        note "$key: no local reference recorded"
      elif [ "$local_val" = "$sha8|$last4|$len" ]; then
        ok "$key identical to local ($sha8/$last4) - no overwrite needed"
      else
        warn "$key DIFFERS from local ($sha8/$last4 vs $local_val) - confirm which is authoritative before overwriting"
      fi
    done < <(grep '^FP|' "$OUT_DIR/a2.txt")
    # Only credentials the application actually reads can block a deploy.
    # VOLCENGINE_RESOURCE_ID is compared for information: no code reads it
    # (volcengine_client._asr_resource_id derives the value from the model name).
    required_missing="$(grep '|MISSING|' "$OUT_DIR/a2.txt" | cut -d'|' -f2 | grep -E '^(QWEN_API_KEY|VOLCENGINE_API_KEY|VOLCENGINE_SPEECH_API_KEY)$' | tr '\n' ' ')"
    if [ -n "$required_missing" ]; then
      block "an application credential is absent in production: $required_missing"
    fi
    if grep -q '^FP|VOLCENGINE_RESOURCE_ID|MISSING' "$OUT_DIR/a2.txt"; then
      note "VOLCENGINE_RESOURCE_ID not set in production - harmless, no code reads it"
    fi
  else
    block "a2_read.sh produced no parseable output - see $OUT_DIR/a2.txt"
  fi
fi

say "B1 checkpoint mode resolution"
# Resolution mirrors docker/bin/_pg_checkpoint.sh: env var, then a host .env line, else auto;
# auto becomes compose ONLY when the db service is running, otherwise it behaves like none.
EFFECTIVE_MODE="unknown"
if [ -f "$OUT_DIR/a2.txt" ] && grep -q -- '--- checkpoint ---' "$OUT_DIR/a2.txt"; then
  cp_line="$(grep -A1 -- '--- checkpoint ---' "$OUT_DIR/a2.txt" | tail -1)"
  declared="auto"
  case "$cp_line" in
    *"DB_CHECKPOINT_MODE unset"*) declared="auto" ;;
    *=none*|*": none"*)     declared="none" ;;
    *=missing*|*": missing"*) declared="missing" ;;
    *=compose*|*": compose"*) declared="compose" ;;
    *=external*|*": external"*) declared="external" ;;
    *=auto*|*": auto"*)     declared="auto" ;;
    *) warn "unrecognised DB_CHECKPOINT_MODE line: $cp_line - treated as auto" ;;
  esac

  if grep -q 'db container running' "$OUT_DIR/a2.txt"; then db_running=1; else db_running=0; fi

  case "$declared:$db_running" in
    none:*|missing:*) EFFECTIVE_MODE="$declared" ;;
    auto:1)  EFFECTIVE_MODE="compose" ;;
    auto:0)  EFFECTIVE_MODE="none" ;;
    compose:0) EFFECTIVE_MODE="compose_db_absent" ;;
    *)       EFFECTIVE_MODE="$declared" ;;
  esac

  case "$EFFECTIVE_MODE" in
    compose) ok "DB_CHECKPOINT_MODE -> compose (declared $declared, db running): the deploy takes a dump" ;;
    external) ok "DB_CHECKPOINT_MODE -> external: checkpoints are managed outside compose, confirm the host path exists" ;;
    compose_db_absent) warn "declared compose but waypost_db is not running - the automatic dump may be skipped" ;;
    *) warn "DB_CHECKPOINT_MODE -> $EFFECTIVE_MODE (declared: $declared): the deploy takes NO host-side dump" ;;
  esac
  printf 'declared=%s db_running=%s effective=%s\n' "$declared" "$db_running" "$EFFECTIVE_MODE" \
    > "$OUT_DIR/checkpoint.txt"
else
  warn "no checkpoint line captured - cannot determine whether a deploy would take a restore point"
fi

say "B1b host tooling the tarball fallback depends on"
if [ -f "$OUT_DIR/a2.txt" ] && grep -q -- '--- tooling ---' "$OUT_DIR/a2.txt"; then
  for tool in jq curl pg_restore; do
    line="$(grep -m1 "$tool" "$OUT_DIR/a2.txt" || true)"
    case "$line" in
      *"$tool present"*) ok "$tool available on the host" ;;
      *"$tool MISSING"*)
        case "$tool" in
          # ci-deploy.sh's codeload fallback calls jq and hard-fails without it, and this
          # host's git transport is unreliable enough that the fallback is the likely path.
          jq) block "jq absent on the host - the codeload fallback would fail (install jq before deploying)" ;;
          *) warn "$tool absent on the host" ;;
        esac ;;
      *) warn "no $tool probe result captured" ;;
    esac
  done
fi

say "B2 superuser census (read-only)"
if [ -f "$SCRIPT_DIR/census_superadmin.py" ]; then
  scp_put "$SCRIPT_DIR/census_superadmin.py" "$REMOTE_USER@$HOST:/tmp/wp_census.py" >/dev/null 2>&1 \
    && sudo_run "$PW" "sed -i 's/\r$// g' /tmp/wp_census.py; docker -H unix:///run/user/1004/docker.sock cp /tmp/wp_census.py waypost_app:/tmp/wp_census.py; docker -H unix:///run/user/1004/docker.sock exec waypost_app sh -c 'python manage.py shell < /tmp/wp_census.py' 2>&1; docker -H unix:///run/user/1004/docker.sock exec waypost_app rm -f /tmp/wp_census.py; rm -f /tmp/wp_census.py" \
      > "$OUT_DIR/census.txt" 2>&1
  if grep -q 'WILL be promoted' "$OUT_DIR/census.txt"; then
    # Count only account lines (each carries id=). Counting indented lines scored the
    # "(none: the backfill is a no-op)" sentinel as a promotion - a gate that invents work.
    n="$(sed -n '/WILL be promoted/,/already superusers/p' "$OUT_DIR/census.txt" | grep -c 'id=' || true)"
    note "accounts that 0030 will promote: $n  (full list: $OUT_DIR/census.txt)"
    if [ "${n:-0}" -gt 0 ]; then
      warn "census lists $n promotion(s) - MUST be confirmed by the operator account-by-account before tagging"
    else
      ok "census lists no promotions"
    fi
    promo_section="$(sed -n '/WILL be promoted/,/already superusers/p' "$OUT_DIR/census.txt")"
    if grep -q 'active=False' <<< "$promo_section"; then
      warn "at least one INACTIVE account would gain is_superuser - review it explicitly"
    fi
  elif grep -q 'Nothing to promote' "$OUT_DIR/census.txt"        && grep -Eq 'active superusers after 0030 \(must be >= 1\): [1-9]' "$OUT_DIR/census.txt"; then
    # 0030/0031 already applied: there is no superadmin role row left to promote, and the
    # census still proved at least one active superuser exists. Not a missing census.
    ok "census ran: 0030/0031 already applied (no superadmin role row); active superusers present"
  else
    block "census did not run - see $OUT_DIR/census.txt (accounts/0030 elevation is not reliably reversible)"
  fi
else
  block "missing $SCRIPT_DIR/census_superadmin.py"
fi

say "B3 baseline row counts"
if [ -f "$SCRIPT_DIR/baseline_counts.py" ]; then
  scp_put "$SCRIPT_DIR/baseline_counts.py" "$REMOTE_USER@$HOST:/tmp/wp_bc.py" >/dev/null 2>&1 \
    && sudo_run "$PW" "sed -i 's/\r$// g' /tmp/wp_bc.py; docker -H unix:///run/user/1004/docker.sock cp /tmp/wp_bc.py waypost_app:/tmp/wp_bc.py; docker -H unix:///run/user/1004/docker.sock exec waypost_app sh -c 'python manage.py shell < /tmp/wp_bc.py' 2>&1; docker -H unix:///run/user/1004/docker.sock exec waypost_app rm -f /tmp/wp_bc.py; rm -f /tmp/wp_bc.py" \
      > "$OUT_DIR/baseline_counts.txt" 2>&1
  if grep -q 'metric' "$OUT_DIR/baseline_counts.txt"; then
    ok "baseline counts recorded to $OUT_DIR/baseline_counts.txt (run again after deploy and diff)"
  else
    block "baseline counts did not run - see $OUT_DIR/baseline_counts.txt"
  fi
else
  block "missing $SCRIPT_DIR/baseline_counts.py"
fi

say "B4 restore point"
if [ "$WITH_BACKUP" -eq 0 ]; then
  warn "--with-backup not given: NO dump taken. Run again with --with-backup before any tag push."
else
  # The dump logic runs from an uploaded file, NOT an inline string: the login shell expands
  # $(date) and ${STAMP} before `sudo bash -c` ever sees them, which silently produced
  # db__pre.dmp (no timestamp, collides across runs) and an empty table count.
  scp_put "$SCRIPT_DIR/b4_backup.sh" "$REMOTE_USER@$HOST:/tmp/wp_b4.sh" >/dev/null 2>&1 \
    && sudo_run "$PW" "sed -i 's/\r$//' /tmp/wp_b4.sh; bash /tmp/wp_b4.sh; rm -f /tmp/wp_b4.sh" \
      > "$OUT_DIR/backup.txt" 2>&1
  result_line="$(grep -m1 'BACKUP_RESULT=' "$OUT_DIR/backup.txt" || true)"
  tables="$(printf '%s' "$result_line" | sed -n 's/.*TABLES=\([0-9]*\).*/\1/p')"
  case "$result_line" in
    *'BACKUP_RESULT=ok'*)
      if [ "${tables:-0}" -gt 0 ]; then
        BACKUP_VERIFIED=1
        BACKUP_PATH_SEEN="$(printf '%s' "$result_line" | sed -n 's/.*PATH=\([^ ]*\).*/\1/p')"
        ok "restore point verified: $tables tables - $(printf '%s' "$result_line")"
      else
        block "dump exists but its TOC lists 0 tables - not a usable restore point: $result_line"
      fi ;;
    *)
      block "backup step did not report success (${result_line:-no BACKUP_RESULT line}) - see $OUT_DIR/backup.txt" ;;
  esac
fi

# A missing automatic restore point is only fatal if the operator did not take one by hand.
case "$EFFECTIVE_MODE" in
  none|missing)
    if [ "${BACKUP_VERIFIED:-0}" -eq 1 ]; then
      note "no automatic dump ($EFFECTIVE_MODE), but a verified manual dump exists: $BACKUP_PATH_SEEN"
    elif [ "$WITH_BACKUP" -eq 1 ]; then
      block "deploy would take NO restore point (DB_CHECKPOINT_MODE -> $EFFECTIVE_MODE) and the manual dump did not verify"
    else
      block "deploy would take NO restore point (DB_CHECKPOINT_MODE -> $EFFECTIVE_MODE): rerun with --with-backup or fix the host setting"
    fi ;;
esac

say VERDICT
printf '\n  OK         %d\n  WARN       %d\n  BLOCK      %d\n' "${#OKS[@]}" "${#WARNINGS[@]}" "${#BLOCKERS[@]}"
if [ "${#BLOCKERS[@]}" -gt 0 ]; then
  printf '\n  NO-GO: resolve every BLOCK before tagging or restarting production.\n'
  for b in "${BLOCKERS[@]}"; do printf '   - %s\n' "$b"; done
  [ "${#WARNINGS[@]}" -gt 0 ] && { printf '\n  Also noted:\n'; for w in "${WARNINGS[@]}"; do printf '   - %s\n' "$w"; done; }
  printf '\n  evidence: %s\n' "$OUT_DIR"
  exit 1
fi
if [ "${#WARNINGS[@]}" -gt 0 ]; then
  printf '\n  Operator decisions still open:\n'
  for w in "${WARNINGS[@]}"; do printf '   - %s\n' "$w"; done
fi
printf '\n  GO for the read-only phase.\n'
printf '  Nothing on the host was changed; --with-backup is the only step that writes,\n'
printf '  and it writes just the dump plus temp files it removes.\n'
printf '\n  evidence: %s\n' "$OUT_DIR"
exit 0
