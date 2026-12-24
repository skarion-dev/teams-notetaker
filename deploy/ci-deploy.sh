#!/bin/sh
# Run on the server by GitHub Actions: reads a tar of notetaker.py, deploy/ and cortex/ on stdin and puts it live.
# The key GitHub holds can run this and nothing else (see "Deploy from GitHub" in README.md).
set -eu

main() {
  root="$HOME/teams-notetaker"
  new=$(mktemp -d)
  trap 'rm -rf "$new"' EXIT
  tar -x -C "$new"
  [ -f "$new/notetaker.py" ] && [ -f "$new/deploy/compose.yaml" ] || { echo "that is not the notetaker's code" >&2; exit 1; }
  cd "$root/deploy"

  # Rebuilding the bot ends the meeting it is in. A panel that does not answer must not block its own fix.
  state=$(docker compose exec -T notetaker python -c '
import base64, json, os, urllib.request
auth = base64.b64encode(("skarion:" + os.environ["PANEL_PASSWORD"]).encode()).decode()
request = urllib.request.Request("http://127.0.0.1:18500/api/state", headers={"Authorization": "Basic " + auth})
print("busy" if json.load(urllib.request.urlopen(request, timeout=30))["meeting"] else "free")
' </dev/null) || state=unknown
  if [ "$state" = busy ]; then
    echo "The notetaker is in a meeting, so nothing was changed. Run this job again afterwards." >&2
    exit 1
  fi

  cp -R "$new/deploy/." "$root/deploy/" # .env and everything else that is only on the server stays
  cp "$new/notetaker.py" "$root/notetaker.py"
  if [ -d "$new/cortex" ]; then
    rm -rf "$root/cortex" # source only, replaced whole so that deleted files do not linger; its data is in a volume
    cp -R "$new/cortex" "$root/cortex"
  fi
  cortex=ok rc=0
  sh setup.sh </dev/null || rc=$?
  case $rc in
    0) ;;
    75) cortex=failed ;; # only Cortex: finish the notetaker's rollout, then fail the run
    *) exit "$rc" ;;
  esac
  docker compose up -d --force-recreate notetaker bangla # they read their code only when they start

  # The page must answer and ask for its password, and every service must stay up.
  code=000
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18500/) || code=000
    [ "$code" = 401 ] && break
    sleep 3
  done
  [ "$code" = 401 ] || { echo "the page did not come up (answered $code)" >&2; docker compose logs --tail 20 notetaker; exit 1; }
  sleep 10
  down=$(docker compose ps -a --format '{{.Service}} {{.State}}' | grep -v ' running$') || down=
  if printf '%s\n' "$down" | grep -v '^cortex-' | grep .; then
    echo "a service is not running" >&2
    exit 1
  fi
  if docker compose config --services | grep -qx cortex-api; then
    [ -z "$down" ] || { printf '%s\n' "$down"; cortex=failed; }
    curl -sf -o /dev/null --retry 10 --retry-delay 3 --retry-all-errors http://127.0.0.1:18600/health || cortex=failed
  elif [ -n "$down" ]; then
    printf '%s\n' "$down"
    cortex=failed # it is switched off, yet its containers are still there
  fi
  if [ "$cortex" = failed ]; then
    echo "The notetaker is deployed, but Cortex FAILED." >&2
    # These logs are public. The Graph poller writes only error codes to its log.
    docker compose --profile cortex --profile graph logs --tail 20 cortex-api cortex-worker cortex-graph || true
    exit 1
  fi
  echo "deployed"
}

main; exit
