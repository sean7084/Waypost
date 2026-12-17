#!/usr/bin/env bash
# Read-only production configuration probe. Uploaded and executed by
# scripts/prod_readonly_preflight.sh; can also be run by hand on the host as root.
#
# Emits machine-parsable lines (FP|key|sha8|last4|len) plus a human-readable model dump.
# It never prints a credential value: only a sha256 prefix, the last four characters and the
# length, which is enough to answer "is this the same key?" - the only question the release
# procedure asks of it.
set -u
ENV=${1:-/srv/waypost/app/.env}

if [ ! -r "$ENV" ]; then
  echo 'ERROR|env unreadable'
  exit 1
fi

echo '--- models ---'
grep -E '^(PRIMARY|BACKUP)_(TEXT|VISION|OMNI|EMBED|ASR|TTS)_MODEL=' "$ENV" || echo 'NO_MODEL_OVERRIDES_PRESENT'

echo '--- fingerprint ---'
for k in QWEN_API_KEY VOLCENGINE_API_KEY VOLCENGINE_SPEECH_API_KEY VOLCENGINE_RESOURCE_ID; do
  v=$(sed -n "s/^${k}=//p" "$ENV" | head -1 | tr -d '\r\n"')
  if [ -z "$v" ]; then
    echo "FP|$k|MISSING|MISSING|0"
  else
    printf 'FP|%s|%s|%s|%s\n' "$k" \
      "$(printf '%s' "$v" | sha256sum | cut -c1-8)" "${v: -4}" "${#v}"
  fi
done

echo '--- checkpoint ---'
grep -n '^DB_CHECKPOINT_MODE' "$ENV" || echo 'DB_CHECKPOINT_MODE unset (resolves to auto)'

echo '--- db service ---'
# Ask the daemon directly rather than resolving a compose file path: "auto" only becomes "compose"
# when a db service is actually running, and that is what decides whether the deploy takes a dump.
if docker -H unix:///run/user/1004/docker.sock ps --format '{{.Names}}' 2>/dev/null | grep -qx waypost_db; then
  echo 'db container running (auto -> compose)'
else
  echo 'db container NOT running (auto -> external/none: verify DB_CHECKPOINT_MODE explicitly)'
fi

echo '--- tooling ---'
command -v jq >/dev/null 2>&1 && echo 'jq present' || echo 'jq MISSING'
command -v curl >/dev/null 2>&1 && echo 'curl present' || echo 'curl MISSING'
command -v pg_restore >/dev/null 2>&1 && echo 'pg_restore present' || echo 'pg_restore MISSING'
echo '--- app image tag ---'
docker -H unix:///run/user/1004/docker.sock inspect -f '{{.Config.Image}}' waypost_app 2>/dev/null || echo 'unknown'
