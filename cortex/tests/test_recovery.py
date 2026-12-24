import sqlite3
import time

from conftest import HEAD

from cortex import intelligence, store, worker

VTT = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v A>Synthetic line</v>"


def add(title="Synthetic"):
    return store.ingest(
        source="manual", external_id=None, title=title, kind="meeting", consent="confirmed", original=VTT
    )[0]


def job(cid):
    with store.db() as c:
        return dict(c.execute("SELECT * FROM jobs WHERE communication_id=?", (cid,)).fetchone())


def die():
    """What a killed worker leaves behind: a running job whose lease runs out."""
    with store.db() as c:
        c.execute("UPDATE jobs SET lease_expires=? WHERE state='running'", (time.time() - 1,))


def test_expired_lease_is_picked_up_again():
    cid = add()
    worker.claim()
    die()
    assert worker.process_one()
    assert store.get(cid)["status"] == "ready"
    assert job(cid)["attempts"] == 2


def test_live_lease_is_left_alone():
    add()
    worker.claim()
    assert not worker.process_one()


def test_attempts_are_capped_and_reset_by_retry(client):
    cid = add()
    for _ in range(3):
        assert worker.claim()
        die()
    assert not worker.process_one()
    r = store.get(cid)
    assert r["status"] == "failed" and "stopped unexpectedly 3 times" in r["error"]
    assert job(cid)["state"] == "failed"
    assert client.post(f"/api/communications/{cid}/retry", headers=HEAD).status_code == 200
    assert job(cid)["attempts"] == 0
    assert worker.process_one()
    assert store.get(cid)["status"] == "ready"


def test_correction_resets_attempts(client):
    cid = add()
    worker.process_one()
    store.correct(cid, "s1", "Corrected")
    assert job(cid)["attempts"] == 0


def test_heartbeat_keeps_a_long_job(monkeypatch):
    monkeypatch.setattr(worker, "LEASE_SECONDS", 0.4)
    analyze = intelligence.analyze
    stolen = []

    def slow(*args):
        time.sleep(1.2)
        stolen.append(worker.claim())
        return analyze(*args)

    monkeypatch.setattr(intelligence, "analyze", slow)
    cid = add()
    worker.process_one()
    assert stolen == [None]
    assert job(cid)["state"] == "done" and job(cid)["attempts"] == 1


def test_worker_that_lost_its_lease_writes_nothing(monkeypatch):
    analyze = intelligence.analyze
    calls = []

    def analyze_twice(*args):
        calls.append(1)
        result = analyze(*args)
        if len(calls) == 1:
            die()
            worker.process_one()  # a second worker takes over and finishes
            return dict(result, summary="stale")
        return dict(result, summary="fresh")

    monkeypatch.setattr(intelligence, "analyze", analyze_twice)
    cid = add()
    worker.process_one()
    assert store.get(cid)["analysis"]["summary"] == "fresh"
    assert store.get(cid)["status"] == "ready"


def test_stale_failure_does_not_override(monkeypatch):
    analyze = intelligence.analyze
    calls = []

    def fail_late(*args):
        calls.append(1)
        if len(calls) == 1:
            die()
            worker.process_one()
            raise RuntimeError("late")
        return analyze(*args)

    monkeypatch.setattr(intelligence, "analyze", fail_late)
    cid = add()
    worker.process_one()
    assert store.get(cid)["status"] == "ready" and job(cid)["state"] == "done"


def test_old_database_is_upgraded(tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    monkeypatch.setenv("CORTEX_DATA", str(old))
    c = sqlite3.connect(old / "cortex.db")
    c.executescript("""
    CREATE TABLE communications(id TEXT PRIMARY KEY,source TEXT NOT NULL,external_id TEXT NOT NULL,title TEXT NOT NULL,occurred TEXT NOT NULL,participants TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,consent TEXT NOT NULL,media TEXT,original TEXT,segments TEXT,analysis TEXT,classification TEXT,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL, UNIQUE(source,external_id));
    CREATE TABLE jobs(id INTEGER PRIMARY KEY AUTOINCREMENT,communication_id TEXT UNIQUE REFERENCES communications(id),state TEXT NOT NULL,attempts INTEGER DEFAULT 0,error TEXT,updated TEXT NOT NULL);
    """)
    c.execute(
        "INSERT INTO communications(id,source,external_id,title,occurred,participants,kind,status,consent,original,created,updated) "
        "VALUES('old-1','manual','x','Old','2026-01-01T00:00:00+00:00','[]','meeting','processing','confirmed',?,'t','t')",
        (VTT,),
    )
    c.execute("INSERT INTO jobs(communication_id,state,attempts,updated) VALUES('old-1','running',1,'t')")
    c.commit()
    c.close()
    store.init()
    store.init()
    assert {"lease_owner", "lease_expires"} <= set(job("old-1"))
    assert worker.process_one()
    assert store.get("old-1")["status"] == "ready"
