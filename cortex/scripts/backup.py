"""Consistent copy of the data folder while services run: python -m scripts.backup OUTPUT.tar.gz"""

import os
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path

from cortex import store


def ids(database):
    with closing(sqlite3.connect(database, timeout=30)) as c:
        return {x[0] for x in c.execute("SELECT id FROM communications")}


def add(tar, path, name):
    # Size is taken from the open file, so a file being replaced cannot corrupt the archive.
    try:
        f = open(path, "rb")  # noqa: SIM115 - closed by the with below
    except FileNotFoundError:
        return
    with f:
        tar.addfile(tar.gettarinfo(arcname=name, fileobj=f), f)


def write(archive, root, snapshot):
    live = sqlite3.connect(root / "cortex.db", timeout=30)
    with closing(live) as source, closing(sqlite3.connect(snapshot)) as target:
        source.backup(target)
    wanted = ids(snapshot)
    with tarfile.open(archive, "w:gz") as tar:
        add(tar, snapshot, "cortex.db")
        for top in ("communications", "candidates"):
            for path in sorted((root / top).rglob("*")):
                relative = path.relative_to(root)
                # Skip half-written files, and anything stored after the database snapshot.
                cid = relative.parts[1] if top == "communications" else path.stem
                if path.suffix == ".tmp" or not path.is_file() or cid not in wanted:
                    continue
                add(tar, path, relative.as_posix())
    return wanted


def backup(output):
    root = store.root()
    if not (root / "cortex.db").is_file():
        raise SystemExit(f"No database in {root}")
    output = Path(output).resolve()
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        for _ in range(3):
            # mkstemp creates the file with 0600 permissions.
            fd, archive = tempfile.mkstemp(dir=work, suffix=".tar.gz")
            os.close(fd)
            snapshot = Path(archive + ".db")
            wanted = write(archive, root, snapshot)
            # Something deleted while we copied must not live on in the backup: copy again.
            if wanted <= ids(root / "cortex.db"):
                os.replace(archive, output)
                return
    raise SystemExit("Records kept being deleted during the backup; try again")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    backup(sys.argv[1])
    print("Backup written to", sys.argv[1])
