"""Restore a backup into an empty data folder: python -m scripts.restore INPUT.tar.gz

Stop every Cortex service first.
"""

import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from cortex import store

TOP = {"cortex.db", "communications", "candidates"}


def check(member):
    path = PurePosixPath(member.name)
    safe = (
        (member.isfile() or member.isdir())
        and not path.is_absolute()
        and ".." not in path.parts
        and bool(path.parts)
        and path.parts[0] in TOP
    )
    if not safe:
        raise SystemExit(f"Refusing unsafe archive member: {member.name!r}")


def restore(source):
    root = store.root()
    if any(root.iterdir()):
        raise SystemExit(f"Data folder {root} is not empty")
    staging = Path(tempfile.mkdtemp(dir=root, prefix=".restore-"))
    try:
        with tarfile.open(source, "r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                check(member)
            if not any(m.name == "cortex.db" for m in members):
                raise SystemExit("Not a Cortex backup: no cortex.db")
            tar.extractall(staging, members=members, filter="data")
        # The database goes last: until it is there, the folder is not a usable installation.
        for item in sorted(staging.iterdir(), key=lambda p: p.name == "cortex.db"):
            item.rename(root / item.name)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    restore(sys.argv[1])
    print("Restored into", store.root())
