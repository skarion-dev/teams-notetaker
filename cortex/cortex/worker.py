import hashlib
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager

from . import access, intelligence, speech, store

# A running job belongs to one worker for as long as that worker keeps renewing the lease.
LEASE_SECONDS = 120
MAX_ATTEMPTS = 3
GAVE_UP = f"Processing stopped unexpectedly {MAX_ATTEMPTS} times; not retried automatically. Use Retry to try again."


def recover(c):
    """Requeue jobs whose worker stopped renewing its lease, giving up after MAX_ATTEMPTS."""
    expired = c.execute(
        "SELECT id,communication_id,attempts FROM jobs WHERE state='running' AND coalesce(lease_expires,0)<?",
        (time.time(),),
    ).fetchall()
    for job in expired:
        cid = job["communication_id"]
        state, error = ("failed", GAVE_UP) if job["attempts"] >= MAX_ATTEMPTS else ("queued", None)
        c.execute(
            "UPDATE jobs SET state=?,error=?,lease_owner=NULL,lease_expires=NULL,updated=? WHERE id=?",
            (state, error, store.now(), job["id"]),
        )
        c.execute("UPDATE communications SET status=?,error=?,updated=? WHERE id=?", (state, error, store.now(), cid))
        store.audit(c, "worker", "lease_expired", cid, state)


def claim():
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        recover(c)
        job = c.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if not job:
            return None
        owner = uuid.uuid4().hex
        c.execute(
            "UPDATE jobs SET state='running',attempts=attempts+1,lease_owner=?,lease_expires=?,updated=? WHERE id=?",
            (owner, time.time() + LEASE_SECONDS, store.now(), job["id"]),
        )
        c.execute(
            "UPDATE communications SET status='processing',updated=? WHERE id=?",
            (store.now(), job["communication_id"]),
        )
    return job["id"], job["communication_id"], owner


def renew(job_id, owner):
    with store.db() as c:
        return bool(
            c.execute(
                "UPDATE jobs SET lease_expires=? WHERE id=? AND lease_owner=? AND state='running'",
                (time.time() + LEASE_SECONDS, job_id, owner),
            ).rowcount
        )


@contextmanager
def heartbeat(job_id, owner):
    stop = threading.Event()

    def beat():
        while not stop.wait(LEASE_SECONDS / 4):
            try:
                if not renew(job_id, owner):
                    return
            except sqlite3.OperationalError:
                pass  # database busy: try again at the next beat

    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


@contextmanager
def owned(job_id, owner):
    """A write transaction, yielding None if another worker has taken the job over."""
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        mine = c.execute(
            "SELECT 1 FROM jobs WHERE id=? AND lease_owner=? AND state='running'", (job_id, owner)
        ).fetchone()
        yield c if mine else None


def process_one():
    claimed = claim()
    if not claimed:
        return False
    job_id, cid, owner = claimed
    with heartbeat(job_id, owner):
        try:
            process(job_id, cid, owner)
        except Exception as e:  # noqa: BLE001 - any failure is recorded on the job
            # Error class only in shared state: avoid leaking model/server secrets.
            err = str(e) if isinstance(e, speech.Unavailable) else type(e).__name__
            with owned(job_id, owner) as c:
                if c:
                    c.execute("UPDATE jobs SET state='failed',error=?,updated=? WHERE id=?", (err, store.now(), job_id))
                    c.execute(
                        "UPDATE communications SET status='failed',error=?,updated=? WHERE id=?",
                        (err, store.now(), cid),
                    )
                    store.audit(c, "worker", "failed", cid, err)
    return True


def related(cid):
    """Summaries of earlier records to analyse this one with, and every record those summaries came from."""
    history = []
    allowed, args = access.history_source(cid)
    with store.db() as c:
        c.execute("BEGIN")  # links and restrictions as they are at one moment
        verified = c.execute(
            "SELECT candidate_id FROM links WHERE communication_id=? AND reviewed=1 ORDER BY candidate_id", (cid,)
        ).fetchall()
        for link in verified:
            for row in c.execute(
                "SELECT m.id,m.title,m.occurred,m.analysis FROM communications m JOIN links l ON l.communication_id=m.id "
                f"WHERE l.candidate_id=? AND l.reviewed=1 AND m.id!=? AND m.status='ready' AND {allowed} "
                "ORDER BY m.occurred DESC LIMIT 5",
                (link["candidate_id"], cid, *args),
            ):
                if any(x["id"] == row["id"] for x in history):
                    continue
                history.append(
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "occurred": row["occurred"],
                        "summary": (store.unpack(row)["analysis"] or {}).get("summary", "")[:1000],
                    }
                )
        history = history[:5]
        sources = {x["id"] for x in history}
        for source in list(sources):
            sources.update(
                x[0] for x in c.execute("SELECT source_id FROM analysis_sources WHERE communication_id=?", (source,))
            )
    sources.discard(cid)
    return history, sorted(sources)


def process(job_id, cid, owner):
    r = store.get(cid)
    people = store.candidates()
    seg = r["segments"] or (
        speech.parse(r["original"])
        if r["original"] is not None
        else speech.transcribe(
            store.root() / r["media"],
            [p["name"] for p in people] + ["Skarion", "OPT", "EAD", "OSP", "FTTH", "Vetro", "AM", "AE"],
        )
    )
    with owned(job_id, owner) as c:
        if not c:
            return
        c.execute("UPDATE communications SET segments=? WHERE id=?", (store.dump(seg), cid))
    effective = store.effective(seg, r["corrections"])
    linked = intelligence.matches(r, effective, people)
    history, sources = related(cid)
    analysis = intelligence.analyze(r, effective, history)
    with owned(job_id, owner) as c:
        if not c:
            return
        c.execute("DELETE FROM links WHERE communication_id=? AND reviewed=0", (cid,))
        for x in linked:
            c.execute(
                "INSERT OR IGNORE INTO links(communication_id,candidate_id,confidence,reason) VALUES(?,?,?,?)",
                (cid, x["candidate_id"], x["confidence"], x["reason"]),
            )
        # An analysis made without the model is a fixed note, which draws on nothing.
        if analysis["mode"] == "extractive":
            sources = []
        c.execute("DELETE FROM analysis_sources WHERE communication_id=?", (cid,))
        c.executemany(
            "INSERT INTO analysis_sources(communication_id,source_id) VALUES(?,?)", [(cid, x) for x in sources]
        )
        c.execute("DELETE FROM commitments WHERE communication_id=? AND state='proposed'", (cid,))
        for x in analysis["commitments"]:
            key = hashlib.sha256((cid + x["segment_id"] + x["description"]).encode()).hexdigest()[:32]
            c.execute(
                "INSERT OR IGNORE INTO commitments(id,communication_id,owner,description,due,segment_id,sources) "
                "VALUES(?,?,?,?,?,?,?)",
                (key, cid, x.get("owner"), x["description"], x.get("due"), x["segment_id"], store.dump(sources)),
            )
        c.execute(
            "UPDATE communications SET segments=?,analysis=?,classification=?,status='ready',error=NULL,updated=? WHERE id=?",
            (store.dump(seg), store.dump(analysis), analysis["classification"], store.now(), cid),
        )
    store.export(cid)
    with owned(job_id, owner) as c:
        if c:
            c.execute("UPDATE jobs SET state='done',error=NULL,updated=? WHERE id=?", (store.now(), job_id))
            store.audit(c, "worker", "processed", cid)


def main():
    store.init()
    while True:
        if not process_one():
            store.sweep()
            time.sleep(2)


if __name__ == "__main__":
    main()
