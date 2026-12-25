"""Single-tenant pilot API. No implicit public data access: each person sees what access.py allows."""

import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StringConstraints

from . import access, intelligence, signin, store, web

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app):
    store.init()
    yield


# The interactive docs pages load script from a CDN, which the security policy forbids.
app = FastAPI(
    title="Skarion Cortex", version="2.0.0", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def matches_token(authorization, token):
    # Bytes, because compare_digest refuses non-ASCII text.
    return len(token) >= 24 and secrets.compare_digest(authorization.encode(), ("Bearer " + token).encode())


INGEST = access.Person("ingest", "Ingest token", "ingest")


def from_session(request):
    who = signin.session_person(request.cookies)
    if not who:
        raise HTTPException(401, "Authentication required")
    # A header of our own cannot be sent from another site without a preflight, which is never allowed.
    if request.method not in ("GET", "HEAD") and request.headers.get("x-cortex") != "1":
        raise HTTPException(403, "Missing X-Cortex header")
    return who


def person(request: Request):
    """Who is asking. An Authorization header, if there is one, is all that counts."""
    authorization = request.headers.get("authorization")
    if authorization is None:
        return from_session(request)
    token = os.getenv("CORTEX_ADMIN_TOKEN", "")
    if len(token) < 24:
        raise HTTPException(503, "Configure an administrator token of at least 24 characters")
    if not matches_token(authorization, token):
        raise HTTPException(401, "Authentication required")
    return access.ADMIN_TOKEN


def ingester(request: Request):
    """As person(), for the two import routes, which the ingest token may also use."""
    authorization = request.headers.get("authorization")
    if authorization is None:
        who = from_session(request)
        if who.role not in ("manager", "admin"):
            raise HTTPException(403, "Not allowed")
        return who
    if matches_token(authorization, os.getenv("CORTEX_ADMIN_TOKEN", "")):
        return access.ADMIN_TOKEN
    if matches_token(authorization, os.getenv("CORTEX_INGEST_TOKEN", "")):
        return INGEST
    raise HTTPException(401, "Authentication required")


def need(*roles):
    def check(who: Annotated[access.Person, Depends(person)]):
        if who.role not in roles:
            raise HTTPException(403, "Not allowed")
        return who

    return Depends(check)


app.add_middleware(web.Guard, authorize_upload=ingester)
signin.register(app)


Anyone = Annotated[access.Person, Depends(person)]
Member = Annotated[access.Person, need("member", "manager", "admin")]
Manager = Annotated[access.Person, need("manager", "admin")]
Admin = Annotated[access.Person, need("admin")]
Ingester = Annotated[access.Person, Depends(ingester)]

NOT_FOUND = "Communication not found"


def require(cid, who):
    """The record, or the same 404 whether it does not exist or is not for this person."""
    r = store.get(cid, who=who)
    if not r:
        raise HTTPException(404, NOT_FOUND)
    return r


def bad(e):
    return HTTPException(400, str(e))


def note(who, event, target, detail=""):
    with store.db() as c:
        store.audit(c, who.id, event, target, detail)


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/health")
def health():
    return {"status": "ok", "version": "2.0.0"}


class Candidate(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=200)
    email: str | None = None
    aliases: list[str] = Field(default_factory=list)
    owner: str | None = None
    department: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None


class TextInput(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=2_000_000)
    participants: list[str] = Field(default_factory=list)
    kind: str = "meeting"
    consent: bool = False
    occurred: str | None = None
    external_id: str | None = None
    source: Literal["manual", "notetaker"] = "manual"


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


class Role(BaseModel):
    role: Literal["none", "member", "manager", "admin"]


Kind = Literal["candidate", "department", "communication"]
Value = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Grant(BaseModel):
    kind: Kind
    value: Value


class Restriction(BaseModel):
    restricted: bool


@app.get("/api/me")
def me(who: Anyone):
    return {"id": who.id, "name": who.name, "role": who.role, "signed_in": who != access.ADMIN_TOKEN}


@app.get("/api/candidates")
def candidates(who: Member):
    return store.candidates(who=who)


@app.post("/api/candidates")
def candidate(item: Candidate, who: Manager):
    try:
        store.put_candidate(item.model_dump(), actor=who.id)
        return {"ok": True}
    except ValueError as e:
        raise bad(e)


@app.post("/api/ingest/text")
def ingest_text(item: TextInput, who: Ingester):
    try:
        cid, created = store.ingest(
            source=item.source,
            external_id=item.external_id,
            title=item.title,
            kind=item.kind,
            consent="confirmed" if item.consent else "",
            participants=item.participants,
            occurred=item.occurred,
            original=item.text,
            actor=who.id,
        )
        return ingested(cid, created, who)
    except ValueError as e:
        raise bad(e)


def ingested(cid, created, who):
    if cid is None:
        return {"id": None, "created": False, "deleted": True}
    # An import that matches a record a manager cannot open must not give away its id.
    if not created and who.role == "manager" and not store.get(cid, who=who):
        return {"id": None, "created": False, "deleted": False, "exists": True}
    return {"id": cid, "created": created}


@app.post("/api/ingest/audio")
def ingest_audio(
    who: Ingester,
    file: Annotated[UploadFile, File()],
    title: Annotated[str, Form()],
    consent: Annotated[bool, Form()] = False,
    participants: Annotated[str, Form()] = "[]",
    kind: Annotated[str, Form()] = "meeting",
):
    if not consent:
        raise HTTPException(400, "Recording and processing authorization required")
    try:
        people = json.loads(participants)
        if not isinstance(people, list) or not all(isinstance(x, str) for x in people):
            raise ValueError("Participants must be a JSON string array")
        staged = store.stage(iter(lambda: file.file.read(1024 * 1024), b""), store.upload_limit())
        cid, created = store.ingest(
            source="manual_audio",
            external_id=None,
            title=title,
            kind=kind,
            consent="confirmed",
            participants=people,
            media_path=staged,
            extension=Path(file.filename or "").suffix.lower(),
            actor=who.id,
        )
        return ingested(cid, created, who)
    except store.UploadRejected as e:
        raise HTTPException(413, str(e))
    except ValueError as e:
        raise bad(e)


@app.get("/api/communications")
def communications(who: Member, q: str = "", candidate_id: str = "", status: str = "", limit: int = 100):
    return store.search(q, candidate_id, status, min(max(limit, 1), 200), who=who)


@app.get("/api/communications/{cid}")
def detail(cid: str, who: Member):
    r = require(cid, who)
    r["media"] = True if r["media"] else None  # where the file is kept is not the reader's business
    note(who, "read", cid)
    return r


@app.delete("/api/communications/{cid}")
def delete(cid: str, who: Admin):
    try:
        store.delete(cid, actor=who.id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except store.Busy as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.get("/api/communications/{cid}/audio")
def audio(cid: str, who: Member):
    r = require(cid, who)
    if not r["media"]:
        raise HTTPException(404, "No source media")
    path = (store.root() / r["media"]).resolve()
    if not path.is_relative_to(store.root() / "communications") or not path.is_file():
        raise HTTPException(404, "Media missing")
    note(who, "media_read", cid)
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@app.post("/api/communications/{cid}/review")
def review(cid: str, item: Review, who: Manager):
    try:
        store.review_link(cid, item.candidate_id, item.accept, who=who, actor=who.id)
        return {"ok": True}
    except LookupError:
        raise HTTPException(404, NOT_FOUND)
    except ValueError as e:
        raise bad(e)


@app.post("/api/communications/{cid}/retry")
def retry(cid: str, who: Manager):
    try:
        store.retry(cid, who=who, actor=who.id)
    except LookupError:
        raise HTTPException(404, NOT_FOUND)
    except store.Busy as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/communications/{cid}/restrict")
def restrict(cid: str, item: Restriction, who: Admin):
    try:
        store.restrict(cid, item.restricted, actor=who.id)
    except LookupError:
        raise HTTPException(404, NOT_FOUND)
    return {"ok": True}


@app.get("/api/review")
def reviews(who: Manager):
    return store.review_queue(who=who)


@app.get("/api/commitments")
def commitments(who: Member):
    return store.commitments(who=who)


@app.post("/api/commitments/{kid}")
def commitment(kid: str, item: State, who: Member):
    if item.state not in ("proposed", "confirmed", "done", "dismissed"):
        raise HTTPException(400, "Invalid state")
    try:
        store.set_commitment(kid, item.state, who=who, actor=who.id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.get("/api/coverage")
def coverage(_: Admin):
    return store.coverage()


@app.post("/api/calls/{call_id}/disposition")
def disposition(call_id: str, item: Disposition, who: Admin):
    try:
        store.disposition(call_id, item.disposition, item.communication_id, item.note, actor=who.id)
        return {"ok": True}
    except ValueError as e:
        raise bad(e)


@app.post("/api/ask")
def ask(item: Ask, who: Member):
    hits = store.retrieve(item.question, item.candidate_id, who=who)
    # The question is not recorded.
    asked = item.candidate_id or ""
    note(who, "ask", asked if re.fullmatch(r"[A-Za-z0-9_-]{1,80}", asked) else "")
    return intelligence.answer(item.question, hits)


@app.get("/api/users")
def users(_: Admin):
    return store.users()


@app.post("/api/users/{user_id}")
def set_role(user_id: str, item: Role, who: Admin):
    # So that an administrator cannot lock themselves out by a slip.
    if user_id == who.id:
        raise HTTPException(400, "You cannot change your own role")
    try:
        store.set_role(user_id, item.role, actor=who.id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.post("/api/users/{user_id}/grants")
def add_grant(user_id: str, item: Grant, who: Admin):
    try:
        store.add_grant(user_id, item.kind, item.value, actor=who.id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise bad(e)
    return {"ok": True}


@app.delete("/api/users/{user_id}/grants")
def remove_grant(user_id: str, kind: Kind, value: Value, who: Admin):
    try:
        store.remove_grant(user_id, kind, value, actor=who.id)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.get("/api/audit")
def audit(_: Admin):
    with store.db() as c:
        return [
            dict(x)
            for x in c.execute(
                "SELECT a.*,coalesce(nullif(u.name,''),nullif(u.username,''),a.actor) AS actor_name "
                "FROM audit a LEFT JOIN users u ON u.id=a.actor ORDER BY a.id DESC LIMIT 500"
            )
        ]


class Correction(BaseModel):
    segment_id: str
    text: str = Field(min_length=1, max_length=10000)


@app.post("/api/communications/{cid}/corrections")
def correction(cid: str, item: Correction, who: Member):
    require(cid, who)
    try:
        store.correct(cid, item.segment_id, item.text, who=who, actor=who.id)
        return {"ok": True, "status": "queued"}
    except LookupError:
        raise HTTPException(404, NOT_FOUND)
    except ValueError as e:
        raise bad(e)
