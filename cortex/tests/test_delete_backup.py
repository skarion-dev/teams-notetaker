import io
import os
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest
from conftest import HEAD, INGEST_HEAD

from cortex import graph, store, worker
from scripts import backup, restore

VTT = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v A>Unmistakable synthetic sentence. Demo Candidate.</v>"


def add(external_id="meet-1"):
    store.put_candidate({"id": "C1", "name": "Demo Candidate", "email": None, "aliases": []})
    cid = store.ingest(
        source="notetaker", external_id=external_id, title="T", kind="meeting", consent="confirmed", original=VTT
    )[0]
    worker.process_one()
    store.review_link(cid, "C1", True)
    return cid


def rows(table):
    with store.db() as c:
        return c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def pointer(cid):
    return store.root() / "candidates" / "C1" / "communications" / (cid + ".json")


def test_delete_removes_everything(client):
    cid = add()
    store.correct(cid, "s1", "Unmistakable synthetic correction")
    worker.process_one()
    with store.db() as c:
        c.execute("INSERT INTO commitments(id,communication_id,description,segment_id) VALUES('k',?,'d','s1')", (cid,))
        c.execute("INSERT INTO artifacts(communication_id,provider_parent) VALUES(?,'p')", (cid,))
        c.execute(
            "INSERT INTO calls(id,metadata,communication_id,disposition) VALUES('call','{}',?,'captured')", (cid,)
        )
    assert pointer(cid).exists()
    assert client.delete(f"/api/communications/{cid}", headers=INGEST_HEAD).status_code == 401
    assert client.delete(f"/api/communications/{cid}", headers=HEAD).json() == {"ok": True}
    for table in ("communications", "jobs", "links", "commitments", "corrections", "artifacts", "pending_cleanup"):
        assert rows(table) == 0, table
    assert not (store.root() / "communications" / cid).exists() and not pointer(cid).exists()
    with store.db() as c:
        call = c.execute("SELECT * FROM calls").fetchone()
        assert call["disposition"] == "unreconciled" and call["communication_id"] is None
        audit = [dict(x) for x in c.execute("SELECT * FROM audit WHERE event='delete'")]
    assert [(a["target"], a["detail"]) for a in audit] == [(cid, "")]
    for path in store.root().rglob("*"):
        if path.is_file():
            assert b"Unmistakable" not in path.read_bytes(), path
    assert client.delete(f"/api/communications/{cid}", headers=HEAD).status_code == 404
    store.export(cid)
    assert not (store.root() / "communications" / cid).exists()


def test_delete_is_refused_while_running(client):
    cid = add()
    with store.db() as c:
        c.execute("UPDATE jobs SET state='running'")
    assert client.delete(f"/api/communications/{cid}", headers=HEAD).status_code == 409
    assert store.get(cid)


def test_deleted_item_is_not_imported_again(client):
    body = {"title": "T", "text": VTT, "consent": True, "external_id": "meet-1", "source": "notetaker"}
    cid = client.post("/api/ingest/text", headers=INGEST_HEAD, json=body).json()["id"]
    store.delete(cid)
    r = client.post("/api/ingest/text", headers=INGEST_HEAD, json=body)
    assert r.status_code == 200 and r.json() == {"id": None, "created": False, "deleted": True}
    assert rows("communications") == 0
    assert list((store.root() / "communications").iterdir()) == []


def test_graph_sync_skips_deleted_items_without_downloading():
    downloads = []

    class Fake:
        def pages(self, path, params=None):
            yield {"id": "tr1", "meetingId": "mt1", "transcriptContentUrl": "x"}

        def get(self, *args, **kwargs):
            downloads.append(1)
            return httpx.Response(200, content=VTT.encode())

    graph.sync_artifacts(Fake(), "u", "s", "e")
    store.delete(store.search()[0]["id"])
    graph.sync_artifacts(Fake(), "u", "s", "e")
    assert rows("communications") == 0 and len(downloads) == 1


def test_interrupted_delete_is_finished_at_next_start(monkeypatch):
    cid = add()
    real = store.remove_files

    def broken(cid):
        raise OSError("disk")

    monkeypatch.setattr(store, "remove_files", broken)
    store.delete(cid)
    assert rows("communications") == 0 and rows("pending_cleanup") == 1
    monkeypatch.setattr(store, "remove_files", real)
    store.init()
    assert rows("pending_cleanup") == 0
    assert not (store.root() / "communications" / cid).exists() and not pointer(cid).exists()


def test_backup_and_restore_round_trip(tmp_path, monkeypatch):
    cid = add()
    staged = store.stage([b"synthetic audio"], 100)
    audio = store.ingest(
        source="manual_audio", external_id=None, title="A", kind="meeting", consent="confirmed", media_path=staged
    )[0]
    before = store.get(cid)
    archive = tmp_path / "backup.tar.gz"
    here = Path(__file__).parents[1]

    def run(script):
        return subprocess.run(
            [sys.executable, "-m", script, str(archive)],
            check=False,
            cwd=here,
            env=os.environ,
            capture_output=True,
        )

    with store.db() as open_elsewhere:  # services keep running
        open_elsewhere.execute("SELECT 1")
        assert run("scripts.backup").returncode == 0
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert run("scripts.restore").returncode != 0  # data folder is not empty
    monkeypatch.setenv("CORTEX_DATA", str(tmp_path / "restored"))
    assert run("scripts.restore").returncode == 0
    assert store.get(cid) == before
    assert (store.root() / store.get(audio)["media"]).read_bytes() == b"synthetic audio"
    assert pointer(cid).exists()
    assert (store.root() / "communications" / cid / "source.txt").read_text() == VTT
    assert not list(store.root().glob(".restore-*"))


def test_backup_retries_when_something_is_deleted_meanwhile(tmp_path, monkeypatch):
    cid = add()
    real, done = backup.add, []

    def add_then_delete(tar, path, name):
        real(tar, path, name)
        if not done:
            done.append(1)
            store.delete(cid)

    monkeypatch.setattr(backup, "add", add_then_delete)
    archive = tmp_path / "b.tar.gz"
    backup.backup(archive)
    with tarfile.open(archive) as tar:
        assert not [n for n in tar.getnames() if cid in n]


def member(name, kind=tarfile.REGTYPE, link=""):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, link
    return info


@pytest.mark.parametrize(
    "bad",
    [
        member("../escape"),
        member("/tmp/absolute"),
        member("communications/../../escape"),
        member("communications/link", tarfile.SYMTYPE, "/etc/passwd"),
        member("communications/hard", tarfile.LNKTYPE, "cortex.db"),
        member("communications/pipe", tarfile.FIFOTYPE),
        member("unexpected.py"),
    ],
)
def test_restore_refuses_unsafe_members(tmp_path, monkeypatch, bad):
    archive = tmp_path / "bad.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.addfile(member("cortex.db"), io.BytesIO())
        tar.addfile(bad, io.BytesIO())
    monkeypatch.setenv("CORTEX_DATA", str(tmp_path / "empty"))
    with pytest.raises(SystemExit):
        restore.restore(archive)
    assert list(store.root().iterdir()) == []
