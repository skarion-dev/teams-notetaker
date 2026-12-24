#!/bin/sh
# Run on the server. Safe to run again: existing secrets are kept.
set -eu
cd "$(dirname "$0")"
umask 077

if [ ! -f .env ]; then
  {
    for k in ADMIN_TOKEN DB_PASSWORD RELAY_TOKEN; do echo "$k=$(openssl rand -hex 32)"; done
    echo "PANEL_PASSWORD=$(openssl rand -hex 12)"
    echo "WHISPER_MODEL=Systran/faster-whisper-small.en"
    echo "VEXA_API_KEY="
  } > .env
fi

grep -q '^INTERNAL_API_SECRET=' .env || echo "INTERNAL_API_SECRET=$(openssl rand -hex 32)" >> .env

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

# One bot at a time, also for calendar meetings: the server cannot carry two, and pause follows one.
docker compose exec -T vexa python3 - <<'PY'
import json, os, urllib.request
def call(method, path, body=None):
    req = urllib.request.Request("http://127.0.0.1:8001" + path, json.dumps(body).encode() if body else None,
                                 {"X-Admin-API-Key": os.environ["ADMIN_TOKEN"], "Content-Type": "application/json"},
                                 method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)
user = call("GET", "/admin/users/email/panel@notetaker.local")
print("bots at once:", call("PATCH", f"/admin/users/{user['id']}", {"max_concurrent_bots": 1})["max_concurrent_bots"])
PY

docker compose up -d notetaker bangla
docker compose ps --format '{{.Service}}: {{.Status}}'
