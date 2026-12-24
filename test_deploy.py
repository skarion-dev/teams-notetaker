"""deploy/ci-deploy.sh, run against a pretend server folder with stand-ins for docker and curl."""
import io
import os
import pathlib
import subprocess
import tarfile
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).parent / "deploy" / "ci-deploy.sh"

STUBS = {
    "docker": '#!/bin/sh\ncase "$*" in\n  *"exec -T notetaker"*) echo "$STATE" ;;\n'
              '  *"ps -a"*) echo "notetaker $SERVICE" ;;\nesac\n',
    "curl": "#!/bin/sh\nprintf 401\n",
    "sleep": "#!/bin/sh\n",
}


def archive(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


NEW = {"notetaker.py": "new", "deploy/compose.yaml": "new", "deploy/setup.sh": "echo ran > ran\n"}


class Deploy(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = pathlib.Path(folder.name)
        self.root = self.home / "teams-notetaker"
        (self.root / "deploy").mkdir(parents=True)
        (self.root / "notetaker.py").write_text("old")
        (self.root / "deploy" / ".env").write_text("SECRET=kept")
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        for name, text in STUBS.items():
            (bin_dir / name).write_text(text)
            (bin_dir / name).chmod(0o755)
        self.path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    def deploy(self, files=NEW, state="free", service="running"):
        env = {"HOME": str(self.home), "PATH": self.path, "STATE": state, "SERVICE": service}
        return subprocess.run(["sh", str(SCRIPT)], input=archive(files), env=env, capture_output=True, timeout=60)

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
