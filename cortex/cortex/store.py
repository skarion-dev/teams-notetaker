import os, json, sqlite3, uuid, hashlib, re, unicodedata
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
from dotenv import load_dotenv

load_dotenv()


def now():
    return datetime.now(timezone.utc).isoformat()


def root():
    p = Path(os.getenv("CORTEX_DATA", "./data")).resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def dump(x):
    return json.dumps(x, ensure_ascii=False)


def norm(x):
    return unicodedata.normalize("NFKC", x or "").casefold().strip()


@contextmanager
def db():
    c = sqlite3.connect(root() / "cortex.db", timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=30000")
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def init():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT,aliases TEXT NOT NULL,owner TEXT);
        CREATE TABLE IF NOT EXISTS communications(id TEXT PRIMARY KEY,source TEXT NOT NULL,external_id TEXT NOT NULL,title TEXT NOT NULL,occurred TEXT NOT NULL,participants TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,consent TEXT NOT NULL,media TEXT,original TEXT,segments TEXT,analysis TEXT,classification TEXT,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL, UNIQUE(source,external_id));
        CREATE TABLE IF NOT EXISTS links(communication_id TEXT REFERENCES communications(id),candidate_id TEXT REFERENCES candidates(id),confidence REAL NOT NULL,reason TEXT NOT NULL,reviewed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(communication_id,candidate_id));
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY AUTOINCREMENT,communication_id TEXT UNIQUE REFERENCES communications(id),state TEXT NOT NULL,attempts INTEGER DEFAULT 0,error TEXT,updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,started TEXT,ended TEXT,kind TEXT,join_url TEXT,metadata TEXT NOT NULL,communication_id TEXT REFERENCES communications(id),disposition TEXT NOT NULL DEFAULT 'unreconciled',note TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,actor TEXT,event TEXT,target TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS commitments(id TEXT PRIMARY KEY,communication_id TEXT REFERENCES communications(id),owner TEXT,description TEXT NOT NULL,due TEXT,segment_id TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'proposed');
        CREATE TABLE IF NOT EXISTS sync_runs(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,scope TEXT,status TEXT,detail TEXT);
        CREATE TABLE IF NOT EXISTS corrections(id INTEGER PRIMARY KEY AUTOINCREMENT,communication_id TEXT REFERENCES communications(id),segment_id TEXT NOT NULL,text TEXT NOT NULL,created TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS artifacts(communication_id TEXT PRIMARY KEY REFERENCES communications(id),provider_parent TEXT,provider_artifact TEXT,organizer TEXT);
        CREATE INDEX IF NOT EXISTS comm_date ON communications(occurred);
        CREATE INDEX IF NOT EXISTS links_candidate ON links(candidate_id);
        """)


def audit(c, actor, event, target, detail=""):
    c.execute(
        "INSERT INTO audit(at,actor,event,target,detail) VALUES(?,?,?,?,?)", (now(), actor, event, target, detail)
    )


def unpack(row):
    if not row:
        return None
    d = dict(row)
    for k in ("participants", "segments", "analysis", "aliases", "metadata"):
        if k in d and d[k] is not None:
            d[k] = json.loads(d[k])
    return d


def get(cid):
    with db() as c:
        r = unpack(c.execute("SELECT * FROM communications WHERE id=?", (cid,)).fetchone())
        if r:
            r["links"] = [
                dict(x)
                for x in c.execute(
                    "SELECT links.*,candidates.name FROM links JOIN candidates ON candidates.id=candidate_id WHERE communication_id=?",
                    (cid,),
                )
            ]
            r["commitments"] = [
                dict(x) for x in c.execute("SELECT * FROM commitments WHERE communication_id=?", (cid,))
            ]
            r["corrections"] = [
                dict(x) for x in c.execute("SELECT * FROM corrections WHERE communication_id=? ORDER BY id", (cid,))
            ]
            r["effective_segments"] = effective(r["segments"] or [], r["corrections"])
        return r


def ingest(
    *,
    source,
    external_id,
    title,
    kind,
    consent,
    participants=None,
    occurred=None,
    original=None,
    media_bytes=None,
    extension=".wav",
    actor="system",
):
    if consent not in ("confirmed", "native_policy"):
        raise ValueError("Authorized recording/processing basis is required")
    if original is None and media_bytes is None:
        raise ValueError("Missing content")
    if not title.strip():
        raise ValueError("Title required")
    if extension not in (".wav", ".mp3", ".m4a", ".mp4", ".flac", ".ogg", ".webm"):
        raise ValueError("Unsupported media")
    if not external_id:
        external_id = hashlib.sha256(
            (title + dump(participants or []) + (occurred or "") + kind).encode()
            + (media_bytes if media_bytes is not None else original.encode())
        ).hexdigest()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute(
            "SELECT id FROM communications WHERE source=? AND external_id=?", (source, external_id)
        ).fetchone()
        if existing:
            return existing["id"], False
        cid = str(uuid.uuid4())
        folder = root() / "communications" / cid
        folder.mkdir(parents=True)
        media = None
        if media_bytes is not None:
            media = str(Path("communications") / cid / ("source" + extension))
            (root() / media).write_bytes(media_bytes)
        if original is not None:
            (folder / "source.txt").write_text(original, encoding="utf-8")
        t = now()
        c.execute(
            """INSERT INTO communications(id,source,external_id,title,occurred,participants,kind,status,consent,media,original,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                cid,
                source,
                external_id,
                title,
                occurred or t,
                dump(participants or []),
                kind,
                "queued",
                consent,
                media,
                original,
                t,
                t,
            ),
        )
        c.execute("INSERT INTO jobs(communication_id,state,updated) VALUES(?,?,?)", (cid, "queued", t))
        audit(c, actor, "ingest", cid, source)
        return cid, True


def candidates():
    with db() as c:
        return [unpack(x) for x in c.execute("SELECT * FROM candidates ORDER BY name")]


def put_candidate(item):
    cid = item["id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", cid):
        raise ValueError("Unsafe candidate ID")
    with db() as c:
        c.execute(
            "INSERT INTO candidates VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,email=excluded.email,aliases=excluded.aliases,owner=excluded.owner",
            (cid, item["name"], item.get("email"), dump(item.get("aliases", [])), item.get("owner")),
        )
        audit(c, "admin", "candidate_upsert", cid)


def export(cid):
    r = get(cid)
    folder = root() / "communications" / cid
    folder.mkdir(parents=True, exist_ok=True)

    def write(name, data):
        p = folder / name
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(p)

    write(
        "metadata.json",
        dump(
            {
                k: v
                for k, v in r.items()
                if k not in ("original", "segments", "analysis", "effective_segments", "corrections")
            }
        ),
    )
    write("transcript_raw.json", dump(r["segments"] or []))
    write("transcript_corrected.json", dump(r["effective_segments"]))
    write("corrections.json", dump(r["corrections"]))
    write("analysis.json", dump(r["analysis"] or {}))
    write(
        "transcript.txt", "\n".join(f"[{s['start']:.2f}] {s['speaker']}: {s['text']}" for s in r["effective_segments"])
    )
    a = r["analysis"] or {}
    write("summary.md", a.get("summary", ""))
    write("transcript_english.txt", "\n".join(f"{x['segment_id']}: {x['text']}" for x in a.get("translations", [])))
    write("transcript_corrected.txt", "\n".join(s["text"] for s in r["effective_segments"]))
    # Only verified links receive candidate-folder references; canonical data is not duplicated.
    for stale in (root() / "candidates").glob("*/communications/" + cid + ".json"):
        stale.unlink(missing_ok=True)
    for link in r["links"]:
        if link["reviewed"] == 1:
            p = root() / "candidates" / link["candidate_id"] / "communications"
            p.mkdir(parents=True, exist_ok=True)
            (p / (cid + ".json")).write_text(
                dump({"communication_id": cid, "title": r["title"], "occurred": r["occurred"]}), encoding="utf-8"
            )


def search(q="", candidate_id="", status="", limit=100):
    sql = "SELECT m.id,m.title,m.source,m.kind,m.occurred,m.status,m.classification,m.error FROM communications m WHERE 1=1"
    args = []
    if candidate_id:
        sql += " AND EXISTS(SELECT 1 FROM links l WHERE l.communication_id=m.id AND l.candidate_id=? AND l.reviewed=1)"
        args.append(candidate_id)
    if status:
        sql += " AND m.status=?"
        args.append(status)
    if q:
        sql += " AND instr(lower(m.title||' '||coalesce(m.original,'')||' '||coalesce(m.segments,'')||' '||coalesce(m.analysis,'')),lower(?))>0"
        args.append(q)
    with db() as c:
        return [dict(x) for x in c.execute(sql + " ORDER BY m.occurred DESC LIMIT ?", (*args, limit))]


def review_link(cid, candidate_id, accept):
    with db() as c:
        if not c.execute("SELECT 1 FROM candidates WHERE id=?", (candidate_id,)).fetchone():
            raise ValueError("Unknown candidate")
        c.execute(
            """INSERT INTO links(communication_id,candidate_id,confidence,reason,reviewed) VALUES(?,?,?,?,?) ON CONFLICT(communication_id,candidate_id) DO UPDATE SET reviewed=excluded.reviewed""",
            (cid, candidate_id, 1.0, "manual review", 1 if accept else -1),
        )
        audit(c, "admin", "candidate_link_review", cid, f"{candidate_id}:{accept}")
    export(cid)


def coverage():
    with db() as c:
        rows = [
            dict(x)
            for x in c.execute(
                """SELECT calls.id,calls.started,calls.ended,calls.kind,calls.disposition,calls.note,calls.communication_id,m.status AS processing_status,m.media IS NOT NULL AS has_media,m.original IS NOT NULL AS has_transcript FROM calls LEFT JOIN communications m ON m.id=calls.communication_id ORDER BY started DESC LIMIT 500"""
            )
        ]
        counts = {}
        for x in rows:
            state = x["disposition"]
            if x["communication_id"]:
                state = "captured" if x["processing_status"] == "ready" else "linked_" + str(x["processing_status"])
            counts[state] = counts.get(state, 0) + 1
        runs = [dict(x) for x in c.execute("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 30")]
    return {
        "counts": counts,
        "calls": rows,
        "sync_runs": runs,
        "scope": "Latest 500 detected calls; unknown is not missing or evidence of wrongdoing.",
    }


def disposition(call_id, state, cid, note):
    allowed = {
        "unreconciled",
        "missing",
        "consent_declined",
        "policy_excluded",
        "access_restricted",
        "recording_failed",
        "captured",
    }
    if state not in allowed or (state == "captured") != bool(cid):
        raise ValueError("Captured requires a communication ID; other states must not link one")
    if state != "unreconciled" and not note.strip():
        raise ValueError("Review note required")
    with db() as c:
        if cid and not c.execute("SELECT 1 FROM communications WHERE id=?", (cid,)).fetchone():
            raise ValueError("Unknown communication")
        if not c.execute(
            "UPDATE calls SET disposition=?,communication_id=?,note=? WHERE id=?", (state, cid, note, call_id)
        ).rowcount:
            raise ValueError("Unknown call")
        audit(c, "admin", "coverage_review", call_id, state)


def retrieve(question, candidate_id=None):
    # Transparent lexical baseline; multilingual embeddings are a later plug-in.
    terms = wordset(question) - {
        "the",
        "what",
        "is",
        "a",
        "of",
        "did",
        "to",
        "in",
        "and",
        "who",
        "when",
        "was",
        "has",
        "have",
        "about",
        "which",
    }
    hits = []
    with db() as c:
        sql = "SELECT m.id,m.title,m.occurred,m.segments,m.analysis FROM communications m WHERE m.status='ready'"
        args = []
        if candidate_id:
            sql += (
                " AND EXISTS(SELECT 1 FROM links l WHERE l.communication_id=m.id AND l.candidate_id=? AND l.reviewed=1)"
            )
            args.append(candidate_id)
        for row in c.execute(sql + " ORDER BY occurred DESC LIMIT 1000", args):
            r = unpack(row)
            translations = {x["segment_id"]: x["text"] for x in (r["analysis"] or {}).get("translations", [])}
            for s in effective(
                r["segments"] or [],
                [
                    dict(x)
                    for x in c.execute(
                        "SELECT segment_id,text FROM corrections WHERE communication_id=? ORDER BY id", (r["id"],)
                    )
                ],
            ):
                text = s["text"] + " " + translations.get(s["id"], "") + " " + r["title"]
                tokens = wordset(text)
                score = len(terms & tokens)
                if score or candidate_id or os.getenv("CORTEX_EMBED_MODEL"):
                    hits.append(
                        (
                            score,
                            {
                                "communication_id": r["id"],
                                "segment_id": s["id"],
                                "title": r["title"],
                                "occurred": r["occurred"],
                                "speaker": s["speaker"],
                                "start": s["start"] if s.get("timed") else None,
                                "text": s["text"][:1500],
                                "english": translations.get(s["id"], "")[:1500],
                            },
                        )
                    )
    hits.sort(key=lambda x: x[0], reverse=True)
    from .intelligence import rerank

    return rerank(question, hits[:250])


def wordset(text):
    # Preserve Bangla combining marks as part of tokens.
    return set("".join(ch if unicodedata.category(ch)[0] in "LMN" else " " for ch in norm(text)).split())


def effective(segments, corrections):
    latest = {x["segment_id"]: x["text"] for x in corrections}
    return [dict(s, text=latest.get(s["id"], s["text"]), corrected=s["id"] in latest) for s in segments]


def correct(cid, segment_id, text):
    r = get(cid)
    if not r or segment_id not in {s["id"] for s in r["segments"] or []}:
        raise ValueError("Unknown transcript segment")
    with db() as c:
        job = c.execute("SELECT state FROM jobs WHERE communication_id=?", (cid,)).fetchone()
        if not job or job["state"] not in ("done", "failed"):
            raise ValueError("Wait until processing has stopped")
        c.execute(
            "INSERT INTO corrections(communication_id,segment_id,text,created) VALUES(?,?,?,?)",
            (cid, segment_id, text, now()),
        )
        c.execute("UPDATE jobs SET state='queued',error=NULL,updated=? WHERE communication_id=?", (now(), cid))
        c.execute("UPDATE communications SET status='queued',analysis=NULL,updated=? WHERE id=?", (now(), cid))
        audit(c, "admin", "transcript_correction", cid, segment_id)
