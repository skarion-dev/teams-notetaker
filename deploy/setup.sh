#!/bin/sh
# Run on the server. Safe to run again: existing secrets are kept.
# Exits 75 when the notetaker is set up but Cortex or its Graph poller, switched on in .env, could not be.
set -eu
cd "$(dirname "$0")"
umask 077

# Meetings it can be in at once, 1 to 5. Each one after the first needs memory for another bot, so both are
# checked before anything is changed.
setting() { [ ! -f .env ] || sed -n "s/^$1=//p" .env | tail -n 1; }
max=$(setting MAX_MEETINGS)
case ${max:=1} in
  [1-5]) ;;
  *) echo "MAX_MEETINGS in .env must be a whole number from 1 to 5, not '$max'. Nothing was changed." >&2; exit 1 ;;
esac
extra=$((1500 * (max - 1)))
memory=$((2500 + extra))m
# With the same number as last time the bots may be holding their memory already, so that is not asked again.
if [ "$max" -gt 1 ] && [ "$(setting VEXA_MEMORY)" != "$memory" ]; then
  free=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' "${MEMINFO:-/proc/meminfo}") || free=
  need=$((extra + 1000))
  if [ "${free:-0}" -lt "$need" ]; then
    echo "MAX_MEETINGS=$max needs $need MB of free memory and this server has ${free:-an unknown number of} MB." >&2
    echo "Lower MAX_MEETINGS in .env or free some memory. Nothing was changed." >&2
    exit 1
  fi
fi
export MAX_MEETINGS="$max"  # so that the containers are given the number checked here

if [ ! -f .env ]; then
  {
    for k in ADMIN_TOKEN DB_PASSWORD RELAY_TOKEN; do echo "$k=$(openssl rand -hex 32)"; done
    echo "PANEL_PASSWORD=$(openssl rand -hex 12)"
    echo "WHISPER_MODEL=Systran/faster-whisper-small.en"
    echo "VEXA_API_KEY="
  } > .env
fi

[ -z "$(tail -c1 .env)" ] || echo >> .env  # never glue a new line onto the last one

grep -q '^INTERNAL_API_SECRET=' .env || echo "INTERNAL_API_SECRET=$(openssl rand -hex 32)" >> .env

# compose.yaml's own default covers one meeting, so a line is needed only for more, or to take one back.
if [ "$max" -gt 1 ] || grep -q '^VEXA_MEMORY=' .env; then
  sed -i '/^VEXA_MEMORY=/d' .env
  echo "VEXA_MEMORY=$memory" >> .env
fi
export VEXA_MEMORY="$memory"

[ -f seccomp-userns.json ] || curl -sfo seccomp-userns.json \
  https://raw.githubusercontent.com/Vexa-ai/vexa/main/core/runtime/src/runtime_kernel/seccomp-userns.json
chmod 644 seccomp-userns.json

docker compose build vexa
docker compose up -d postgres whisper vexa

# One internal service user and API key so the panel can talk to Vexa. The key is not printed.
if grep -q '^VEXA_API_KEY=$' .env; then
  key=$(docker compose exec -T vexa python3 - <<'PY'
import json, os, time, urllib.request
def post(path, body):
    req = urllib.request.Request("http://127.0.0.1:8001" + path, json.dumps(body).encode(),
                                 {"X-Admin-API-Key": os.environ["ADMIN_TOKEN"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)
for attempt in range(60):
    try:
        user = post("/admin/users", {"email": "panel@notetaker.local", "name": "Notetaker panel"})
        break
    except OSError:
        if attempt == 59:
            raise
        time.sleep(3)
print(post(f"/admin/users/{user['id']}/tokens", {"scopes": ["bot", "tx"]})["token"])
PY
)
  [ -n "$key" ] || { echo "could not create the API key" >&2; exit 1; }
  sed -i "s|^VEXA_API_KEY=.*|VEXA_API_KEY=$key|" .env
fi

# Vexa saves each meeting's raw audio for its own debugging unless told not to,
# even with recording off. That would include paused audio, so switch it off.
docker compose exec -T vexa python3 - <<'PY'
import json, os, time, urllib.request
req = urllib.request.Request("http://127.0.0.1:8001/internal/settings/diagnostics",
                             json.dumps({"capture_signal": "false"}).encode(),
                             {"X-Internal-Secret": os.environ["INTERNAL_API_SECRET"],
                              "Content-Type": "application/json"}, method="PUT")
for attempt in range(60):
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            print("raw audio capture:", r.read().decode())
        break
    except OSError:
        if attempt == 59:
            raise
        time.sleep(3)
PY

# As many bots at once as MAX_MEETINGS, also for calendar meetings: the server may not carry more.
docker compose exec -T vexa python3 - "$max" <<'PY'
import json, os, sys, urllib.request
def call(method, path, body=None):
    req = urllib.request.Request("http://127.0.0.1:8001" + path, json.dumps(body).encode() if body else None,
                                 {"X-Admin-API-Key": os.environ["ADMIN_TOKEN"], "Content-Type": "application/json"},
                                 method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)
user = call("GET", "/admin/users/email/panel@notetaker.local")
user = call("PATCH", f"/admin/users/{user['id']}", {"max_concurrent_bots": int(sys.argv[1])})
print("bots at once:", user["max_concurrent_bots"])
PY

docker compose up -d notetaker bangla

# Cortex comes last, so that nothing wrong with it can stop the notetaker from being set up.
cortex=ok
services=$(docker compose config --services)
on() { printf '%s\n' "$services" | grep -qx "$1"; }
if on cortex-api; then
  for k in CORTEX_ADMIN_TOKEN CORTEX_INGEST_TOKEN; do
    grep -q "^$k=." .env && continue
    sed -i "/^$k=$/d" .env
    echo "$k=$(openssl rand -hex 32)" >> .env
  done
  docker compose up -d notetaker  # it is given the token made just now
  graph=
  if on cortex-graph; then
    graph=cortex-graph
  else  # switched off: remove its container, if there is one
    docker compose --profile graph rm --stop --force cortex-graph ||
      echo "could not remove the Graph container" >&2
  fi
  if [ ! -f ../cortex/Dockerfile ]; then
    echo "Cortex is switched on, but its code is not here yet. The next deploy brings it."
  elif ! { timeout 900 docker compose build cortex-api && docker compose up -d cortex-api cortex-worker $graph; }; then
    echo "CORTEX FAILED to build or start. The notetaker is not affected." >&2
    cortex=failed
  fi
else
  # Switched off: remove its containers, if there are any. The data volume stays.
  docker compose --profile cortex --profile graph rm --stop --force cortex-api cortex-worker cortex-graph ||
    echo "could not remove the Cortex containers" >&2
  if on cortex-graph; then
    echo "The graph profile needs Cortex: set COMPOSE_PROFILES=cortex,graph. The notetaker is not affected." >&2
    cortex=failed
  fi
fi

docker compose ps --format '{{.Service}}: {{.Status}}'
[ "$cortex" = ok ] || exit 75
