import time, hashlib
from . import store, speech, intelligence


def process_one():
    with store.db() as c:
        c.execute("BEGIN IMMEDIATE")
        job = c.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        if not job:
            return False
        cid = job["communication_id"]
        c.execute("UPDATE jobs SET state='running',attempts=attempts+1,updated=? WHERE id=?", (store.now(), job["id"]))
        c.execute("UPDATE communications SET status='processing',updated=? WHERE id=?", (store.now(), cid))
    try:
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
        with store.db() as c:
            c.execute("UPDATE communications SET segments=? WHERE id=?", (store.dump(seg), cid))
        effective = store.effective(seg, r["corrections"])
        linked = intelligence.matches(r, effective, people)
        verified = {x["candidate_id"] for x in r["links"] if x["reviewed"] == 1}
        history = []
        with store.db() as c:
            for candidate in sorted(verified):
                for row in c.execute(
                    """SELECT m.id,m.title,m.occurred,m.analysis FROM communications m JOIN links l ON l.communication_id=m.id WHERE l.candidate_id=? AND l.reviewed=1 AND m.id!=? AND m.status='ready' ORDER BY occurred DESC LIMIT 5""",
                    (candidate, cid),
                ):
                    history.append(
                        {
                            "id": row["id"],
                            "title": row["title"],
                            "occurred": row["occurred"],
                            "summary": (store.unpack(row)["analysis"] or {}).get("summary", "")[:1000],
                        }
                    )
        analysis = intelligence.analyze(r, effective, history)
        with store.db() as c:
            c.execute("DELETE FROM links WHERE communication_id=? AND reviewed=0", (cid,))
            for x in linked:
                c.execute(
                    "INSERT OR IGNORE INTO links(communication_id,candidate_id,confidence,reason) VALUES(?,?,?,?)",
                    (cid, x["candidate_id"], x["confidence"], x["reason"]),
                )
            c.execute("DELETE FROM commitments WHERE communication_id=? AND state='proposed'", (cid,))
            for x in analysis["commitments"]:
                key = hashlib.sha256((cid + x["segment_id"] + x["description"]).encode()).hexdigest()[:32]
                c.execute(
                    "INSERT OR IGNORE INTO commitments(id,communication_id,owner,description,due,segment_id) VALUES(?,?,?,?,?,?)",
                    (key, cid, x.get("owner"), x["description"], x.get("due"), x["segment_id"]),
                )
            c.execute(
                "UPDATE communications SET segments=?,analysis=?,classification=?,status='ready',error=NULL,updated=? WHERE id=?",
                (store.dump(seg), store.dump(analysis), analysis["classification"], store.now(), cid),
            )
        store.export(cid)
        with store.db() as c:
            c.execute("UPDATE jobs SET state='done',error=NULL,updated=? WHERE id=?", (store.now(), job["id"]))
            store.audit(c, "worker", "processed", cid)
    except Exception as e:
        # Error class only in shared state: avoid leaking model/server secrets.
        err = type(e).__name__
        with store.db() as c:
            c.execute("UPDATE jobs SET state='failed',error=?,updated=? WHERE id=?", (err, store.now(), job["id"]))
            c.execute("UPDATE communications SET status='failed',error=?,updated=? WHERE id=?", (err, store.now(), cid))
            store.audit(c, "worker", "failed", cid, err)
    return True


def main():
    store.init()
    while True:
        if not process_one():
            time.sleep(2)


if __name__ == "__main__":
    main()
