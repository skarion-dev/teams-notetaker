"""Single-tenant, administrator-only pilot API. No implicit public data access."""

import os, secrets, json, re
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, Header, HTTPException, Form, File, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from . import store, intelligence


@asynccontextmanager
async def lifespan(app):
    store.init()
    yield


app = FastAPI(title="Skarion Cortex", version="2.0.0", lifespan=lifespan)


def auth(authorization: str = Header(default="")):
    token = os.getenv("CORTEX_ADMIN_TOKEN", "")
    if len(token) < 24:
        raise HTTPException(503, "Configure an administrator token of at least 24 characters")
    if not secrets.compare_digest(authorization, "Bearer " + token):
        raise HTTPException(401, "Authentication required")
    return "admin"


def ingest_auth(authorization: str = Header(default="")):
    for name in ("CORTEX_ADMIN_TOKEN", "CORTEX_INGEST_TOKEN"):
        t = os.getenv(name, "")
        if len(t) >= 24 and secrets.compare_digest(authorization, "Bearer " + t):
            return "admin" if name == "CORTEX_ADMIN_TOKEN" else "ingest"
    raise HTTPException(401, "Authentication required")


def require(cid):
    r = store.get(cid)
    if not r:
        raise HTTPException(404, "Communication not found")
    return r


def bad(e):
    return HTTPException(400, str(e))


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "static/index.html", headers={"Cache-Control": "no-store"})


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}


class Candidate(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=200)
    email: str | None = None
    aliases: list[str] = Field(default_factory=list)
    owner: str | None = None


class TextInput(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=2_000_000)
    participants: list[str] = Field(default_factory=list)
    kind: str = "meeting"
    consent: bool = False
    occurred: str | None = None
    external_id: str | None = None


class Review(BaseModel):
    candidate_id: str
    accept: bool


class State(BaseModel):
    state: str


class Disposition(BaseModel):
    disposition: str
    communication_id: str | None = None
    note: str = Field(default="", max_length=2000)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    candidate_id: str | None = None


@app.get("/api/candidates")
def candidates(_=Depends(auth)):
    return store.candidates()


@app.post("/api/candidates")
def candidate(item: Candidate, _=Depends(auth)):
    try:
        store.put_candidate(item.model_dump())
        return {"ok": True}
    except ValueError as e:
        raise bad(e)


@app.post("/api/ingest/text")
def ingest_text(item: TextInput, actor=Depends(ingest_auth)):
    try:
        cid, created = store.ingest(
            source="manual",
            external_id=item.external_id,
            title=item.title,
            kind=item.kind,
            consent="confirmed" if item.consent else "",
            participants=item.participants,
            occurred=item.occurred,
            original=item.text,
            actor=actor,
        )
        return {"id": cid, "created": created}
    except ValueError as e:
        raise bad(e)


@app.post("/api/ingest/audio")
async def ingest_audio(
    file: UploadFile = File(...),
    title: str = Form(...),
    consent: bool = Form(False),
    participants: str = Form("[]"),
    kind: str = Form("meeting"),
    actor=Depends(ingest_auth),
):
    if not consent:
        raise HTTPException(400, "Recording and processing authorization required")
    limit = int(os.getenv("CORTEX_MAX_UPLOAD_MB", "250")) * 1024 * 1024
    content = await file.read(limit + 1)
    if not content or len(content) > limit:
        raise HTTPException(413, "Empty file or upload limit exceeded")
    try:
        people = json.loads(participants)
        if not isinstance(people, list) or not all(isinstance(x, str) for x in people):
            raise ValueError("Participants must be a JSON string array")
        cid, created = store.ingest(
            source="manual_audio",
            external_id=None,
            title=title,
            kind=kind,
            consent="confirmed",
            participants=people,
            media_bytes=content,
            extension=Path(file.filename or "").suffix.lower(),
            actor=actor,
        )
        return {"id": cid, "created": created}
    except ValueError as e:
        raise bad(e)


@app.get("/api/communications")
def communications(q: str = "", candidate_id: str = "", status: str = "", limit: int = 100, _=Depends(auth)):
    return store.search(q, candidate_id, status, min(max(limit, 1), 200))


@app.get("/api/communications/{cid}")
def detail(cid: str, _=Depends(auth)):
    r = require(cid)
    with store.db() as c:
        store.audit(c, "admin", "read", cid)
    return r


@app.get("/api/communications/{cid}/audio")
def audio(cid: str, _=Depends(auth)):
    r = require(cid)
    if not r["media"]:
        raise HTTPException(404, "No source media")
    path = (store.root() / r["media"]).resolve()
    if not path.is_relative_to(store.root() / "communications") or not path.is_file():
        raise HTTPException(404, "Media missing")
    with store.db() as c:
        store.audit(c, "admin", "media_read", cid)
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.post("/api/communications/{cid}/review")
def review(cid: str, item: Review, _=Depends(auth)):
    require(cid)
    try:
        store.review_link(cid, item.candidate_id, item.accept)
        return {"ok": True}
    except ValueError as e:
        raise bad(e)


@app.post("/api/communications/{cid}/retry")
def retry(cid: str, _=Depends(auth)):
    require(cid)
    with store.db() as c:
        result = c.execute(
            "UPDATE jobs SET state='queued',error=NULL,updated=? WHERE communication_id=? AND state IN ('failed','done')",
            (store.now(), cid),
        )
        if not result.rowcount:
            raise HTTPException(409, "Job already queued or running")
        c.execute("UPDATE communications SET status='queued',error=NULL,updated=? WHERE id=?", (store.now(), cid))
        store.audit(c, "admin", "retry", cid)
    return {"ok": True}


@app.get("/api/review")
def reviews(_=Depends(auth)):
    with store.db() as c:
        return [
            dict(x)
            for x in c.execute(
                """SELECT l.*,m.title,c.name FROM links l JOIN communications m ON m.id=l.communication_id JOIN candidates c ON c.id=l.candidate_id WHERE reviewed=0 ORDER BY confidence DESC LIMIT 500"""
            )
        ]


@app.get("/api/commitments")
def commitments(_=Depends(auth)):
    with store.db() as c:
        return [
            dict(x)
            for x in c.execute(
                "SELECT k.*,m.title FROM commitments k JOIN communications m ON m.id=k.communication_id ORDER BY m.occurred DESC LIMIT 500"
            )
        ]


@app.post("/api/commitments/{kid}")
def commitment(kid: str, item: State, _=Depends(auth)):
    if item.state not in ("proposed", "confirmed", "done", "dismissed"):
        raise HTTPException(400, "Invalid state")
    with store.db() as c:
        if not c.execute("UPDATE commitments SET state=? WHERE id=?", (item.state, kid)).rowcount:
            raise HTTPException(404, "Not found")
        store.audit(c, "admin", "commitment_state", kid, item.state)
    return {"ok": True}


@app.get("/api/coverage")
def coverage(_=Depends(auth)):
    return store.coverage()


@app.post("/api/calls/{call_id}/disposition")
def disposition(call_id: str, item: Disposition, _=Depends(auth)):
    try:
        store.disposition(call_id, item.disposition, item.communication_id, item.note)
        return {"ok": True}
    except ValueError as e:
        raise bad(e)


@app.post("/api/ask")
def ask(item: Ask, _=Depends(auth)):
    hits = store.retrieve(item.question, item.candidate_id)
    return intelligence.answer(item.question, hits)


@app.get("/api/audit")
def audit(_=Depends(auth)):
    with store.db() as c:
        return [dict(x) for x in c.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 500")]


class Correction(BaseModel):
    segment_id: str
    text: str = Field(min_length=1, max_length=10000)


@app.post("/api/communications/{cid}/corrections")
def correction(cid: str, item: Correction, _=Depends(auth)):
    require(cid)
    try:
        store.correct(cid, item.segment_id, item.text)
        return {"ok": True, "status": "queued"}
    except ValueError as e:
        raise bad(e)
