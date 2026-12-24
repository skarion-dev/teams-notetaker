"""deploy/ci-deploy.sh, run against a pretend server folder with stand-ins for docker and curl."""
import io
import os
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest

HERE = pathlib.Path(__file__).parent
SCRIPT = HERE / "deploy" / "ci-deploy.sh"

# What is on the server while the deploy that brings Cortex runs: it knows nothing of cortex/.
OLD_SCRIPT = r'''#!/bin/sh
# Run on the server by GitHub Actions: reads a tar of notetaker.py and deploy/ on stdin and puts it live.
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
  sh setup.sh </dev/null
  docker compose up -d --force-recreate notetaker # it reads notetaker.py only when it starts

  # The page must answer and ask for its password, and every service must stay up.
  code=000
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    code=$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18500/) || code=000
    [ "$code" = 401 ] && break
    sleep 3
  done
  [ "$code" = 401 ] || { echo "the page did not come up (answered $code)" >&2; docker compose logs --tail 20 notetaker; exit 1; }
  sleep 10
  if docker compose ps -a --format '{{.Service}} {{.State}}' | grep -v ' running$'; then
    echo "a service is not running" >&2
    exit 1
  fi
  echo "deployed"
}

main; exit
'''

STUBS = {
    "docker": '''#!/bin/sh
echo "${*}" | sed "s/^compose //" >> "$HOME/docker.log"
profile() { grep -Eq "^COMPOSE_PROFILES=([a-z]+,)*$1(,[a-z]+)*\\$" .env; }
on() { profile cortex; }
args="$*"
case "${args#compose }" in
  *"exec -T notetaker"*) echo "$STATE" ;;
  *"exec -T vexa"*) cat >/dev/null ;;
  "config --services") echo notetaker; if on; then echo cortex-api; echo cortex-worker; fi
    if profile graph; then echo cortex-graph; fi ;;
  "build cortex-api") [ "$CORTEX" != no-build ] ;;
  "ps -a"*) echo "notetaker $SERVICE"
    if on; then echo "cortex-api $([ "$CORTEX" = crashes ] && echo restarting || echo running)"
      if profile graph; then echo "cortex-graph $([ "$CORTEX" = graph-crashes ] && echo restarting || echo running)"; fi
    fi ;;
esac
''',
    "curl": '''#!/bin/sh
case "$*" in *18600*) [ "$CORTEX" = ok ] || [ "$CORTEX" = graph-crashes ] ;; *) printf 401 ;; esac
''',
    "sleep": "#!/bin/sh\n",
}
if sys.platform == "darwin":  # the server has GNU sed, whose -i takes nothing after it; macOS's sed needs ""
    STUBS["sed"] = '#!/bin/sh\nif [ "$1" = -i ]; then shift; exec /usr/bin/sed -i "" "$@"; fi\nexec /usr/bin/sed "$@"\n'


def archive(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


NEW = {"notetaker.py": "new", "deploy/compose.yaml": "new", "deploy/setup.sh": "echo ran > ran\n"}
# The real scripts, with stand-in code for everything they copy.
REAL = {"notetaker.py": "new", "deploy/compose.yaml": "new", "deploy/setup.sh": (HERE / "deploy" / "setup.sh").read_text(),
        "deploy/ci-deploy.sh": SCRIPT.read_text(), "cortex/Dockerfile": "FROM x", "cortex/cortex/api.py": "new"}
ENV = "VEXA_API_KEY=k\nSECRET=kept"
ON = ENV + "\nCOMPOSE_PROFILES=cortex\nCORTEX_NOTICE=confirmed"
GRAPH_ON = ON.replace("PROFILES=cortex", "PROFILES=cortex,graph")
REMOVE_ALL = "--profile cortex --profile graph rm --stop --force cortex-api cortex-worker cortex-graph"
REMOVE_GRAPH = "--profile graph rm --stop --force cortex-graph"


def compose_services():
    """deploy/compose.yaml as {service: text of its block}, without needing a YAML library."""
    text = (HERE / "deploy" / "compose.yaml").read_text().split("\nservices:\n")[1].split("\nvolumes:")[0]
    parts = re.split(r"(?m)^  ([a-z-]+):$", text)
    return dict(zip(parts[1::2], parts[2::2]))


class Deploy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name)
        self.root = self.home / "teams-notetaker"
        (self.root / "deploy").mkdir(parents=True)
        (self.root / "notetaker.py").write_text("old")
        (self.root / "deploy" / ".env").write_text("SECRET=kept")
        (self.root / "deploy" / "seccomp-userns.json").write_text("{}")
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for name, text in STUBS.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    def deploy(self, files=NEW, state="free", service="running", cortex="ok", script=SCRIPT):
        env = {"HOME": str(self.home), "PATH": self.path, "STATE": state, "SERVICE": service, "CORTEX": cortex}
        return subprocess.run(["sh", str(script)], input=archive(files), env=env, capture_output=True, timeout=60)

    def env_file(self, text=None):
        path = self.root / "deploy" / ".env"
        if text is not None:
            path.write_text(text)
        return path.read_text()

    def docker(self):
        return (self.home / "docker.log").read_text().splitlines()

    def old_script(self):
        """The server as it is today: the old script, at the place the new one will be copied over."""
        script = self.root / "deploy" / "ci-deploy.sh"
        script.write_text(OLD_SCRIPT)
        return script

    def assert_notetaker_updated(self):
        self.assertEqual((self.root / "notetaker.py").read_text(), "new")
        self.assertTrue(any(x.startswith("up -d --force-recreate notetaker") for x in self.docker()), self.docker())

    def test_the_old_script_can_put_the_new_archive_live(self):
        self.env_file(ENV)
        result = self.deploy(REAL, script=self.old_script())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_notetaker_updated()
        self.assertFalse((self.root / "cortex").exists())
        self.assertIn("main; exit", (self.root / "deploy" / "ci-deploy.sh").read_text())

    def test_the_old_script_copes_with_cortex_switched_on_before_its_code_is_there(self):
        self.env_file(ON)
        result = self.deploy(REAL, script=self.old_script())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_notetaker_updated()
        self.assertIn(b"its code is not here yet", result.stdout)
        self.assertNotIn("build cortex-api", self.docker())

    def test_with_cortex_off_nothing_of_it_is_built_or_started_and_env_is_unchanged(self):
        self.env_file(ENV + "\nINTERNAL_API_SECRET=s\n")
        result = self.deploy(REAL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.env_file(), ENV + "\nINTERNAL_API_SECRET=s\n")
        self.assertEqual([x for x in self.docker() if "cortex-" in x], [REMOVE_ALL])

    def test_with_cortex_on_makes_its_tokens_quietly_and_starts_it(self):
        self.env_file(ON + "\nCORTEX_INGEST_TOKEN=")
        result = self.deploy(REAL)
        self.assertEqual(result.returncode, 0, result.stderr)
        env = self.env_file()
        self.assertTrue(env.startswith(ON + "\n"), env)
        for name in ("CORTEX_ADMIN_TOKEN", "CORTEX_INGEST_TOKEN"):
            token = re.findall(f"^{name}=(.*)$", env, re.M)
            self.assertEqual([len(t) for t in token], [64], name)
            self.assertNotIn(token[0].encode(), result.stdout + result.stderr)
        self.assertIn("up -d cortex-api cortex-worker", self.docker())
        self.assertIn(REMOVE_GRAPH, self.docker())
        self.assertEqual((self.root / "cortex" / "cortex" / "api.py").read_text(), "new")
        self.deploy(REAL)
        self.assertEqual(self.env_file(), env)

    def test_a_cortex_that_fails_leaves_the_notetaker_updated_and_the_run_red(self):
        for how in ("no-build", "crashes", "unhealthy"):
            with self.subTest(how):
                self.env_file(ON)
                (self.root / "notetaker.py").write_text("old")
                (self.home / "docker.log").unlink(missing_ok=True)
                result = self.deploy(REAL, cortex=how)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn(b"Cortex FAILED", result.stderr)
                self.assert_notetaker_updated()

    def test_graph_is_started_with_cortex_and_removed_when_switched_off(self):
        self.env_file(GRAPH_ON)
        result = self.deploy(REAL)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("up -d cortex-api cortex-worker cortex-graph", self.docker())
        self.assertNotIn(REMOVE_GRAPH, self.docker())
        (self.home / "docker.log").unlink()
        self.env_file(self.env_file().replace("cortex,graph", "cortex"))
        self.assertEqual(self.deploy(REAL).returncode, 0)
        self.assertIn(REMOVE_GRAPH, self.docker())
        self.assertIn("up -d cortex-api cortex-worker", self.docker())

    def test_a_graph_poller_that_fails_leaves_the_notetaker_updated_and_the_run_red(self):
        self.env_file(GRAPH_ON)
        result = self.deploy(REAL, cortex="graph-crashes")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"cortex-graph restarting", result.stdout)
        self.assertIn(b"Cortex FAILED", result.stderr)
        self.assert_notetaker_updated()

    def test_graph_without_cortex_is_not_started_and_the_run_is_red(self):
        self.env_file(ENV + "\nCOMPOSE_PROFILES=graph")
        result = self.deploy(REAL)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"graph profile needs Cortex", result.stderr)
        self.assertIn(REMOVE_ALL, self.docker())
        self.assertNotIn("cortex-graph", " ".join(x for x in self.docker() if x.startswith("up ")))
        self.assert_notetaker_updated()

    def test_the_script_already_on_the_server_copes_with_graph(self):
        """The first deploy of the Graph poller runs the previous ci-deploy.sh, which differs only in the logs line."""
        previous, count = re.subn(
            r"(?m)^ +# These logs are public.*\n +docker compose --profile cortex --profile graph logs .*$",
            "    docker compose --profile cortex logs --tail 20 cortex-api cortex-worker || true",
            SCRIPT.read_text(),
        )
        self.assertEqual(count, 1)
        script = self.home / "previous.sh"
        script.write_text(previous)
        for cortex, status in (("ok", 0), ("graph-crashes", 1)):
            with self.subTest(cortex):
                self.env_file(GRAPH_ON)
                result = self.deploy(REAL, cortex=cortex, script=script)
                self.assertEqual(result.returncode, status, result.stderr)
                self.assert_notetaker_updated()

    def test_the_oldest_script_copes_with_graph_switched_on_before_the_code_is_there(self):
        self.env_file(GRAPH_ON)
        result = self.deploy(REAL, script=self.old_script())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"its code is not here yet", result.stdout)

    def test_only_the_graph_service_is_given_the_microsoft_settings(self):
        services = compose_services()
        given = set(re.findall(r"\b(GRAPH_[A-Z_]+):", services.pop("cortex-graph")))
        example = (HERE / "cortex" / ".env.example").read_text()
        self.assertEqual(given, set(re.findall(r"(?m)^(GRAPH_[A-Z_]+)=", example)))
        for name, block in services.items():
            self.assertNotIn("GRAPH_", re.sub(r"(?m)#.*$", "", block), name)

    def test_files_removed_from_cortex_do_not_linger(self):
        (self.root / "cortex" / "cortex").mkdir(parents=True)
        (self.root / "cortex" / "cortex" / "gone.py").write_text("old")
        self.assertEqual(self.deploy(REAL).returncode, 0)
        self.assertFalse((self.root / "cortex" / "cortex" / "gone.py").exists())
        self.assertTrue((self.root / "cortex" / "Dockerfile").exists())
        self.assertIn("SECRET=kept", self.env_file())

    def test_puts_the_new_code_live_and_keeps_the_secrets(self):
        result = self.deploy()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "notetaker.py").read_text(), "new")
        self.assertEqual((self.root / "deploy" / ".env").read_text(), "SECRET=kept")
        self.assertTrue((self.root / "deploy" / "ran").exists())

    def test_changes_nothing_during_a_meeting(self):
        self.assertEqual(self.deploy(state="busy").returncode, 1)
        self.assertEqual((self.root / "notetaker.py").read_text(), "old")
        self.assertFalse((self.root / "deploy" / "ran").exists())

    def test_refuses_something_that_is_not_the_notetaker(self):
        self.assertEqual(self.deploy({"notetaker.py": "new"}).returncode, 1)
        self.assertEqual((self.root / "notetaker.py").read_text(), "old")

    def test_fails_when_a_service_does_not_stay_up(self):
        self.assertEqual(self.deploy(service="restarting").returncode, 1)


if __name__ == "__main__":
    unittest.main()
