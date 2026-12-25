import json
import sqlite3
import uuid

import pytest
from conftest import HEAD, INGEST_HEAD, TOKEN

from cortex import intelligence, store, worker
from cortex.api import app

VTT = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v A>{}</v>"
RECORDS = {"ra": ["A"], "rb": ["B"], "rab": ["A", "B"], "rd": ["D"], "rx": ["A"], "ru": []}
SEES = {"m1": {"ra"}, "m2": {"rb", "rd"}, "manager": set(RECORDS) - {"rx"}, "admin": set(RECORDS)}
CANDIDATES = {"m1": {"A"}, "m2": {"B", "D"}, "manager": {"A", "B", "D"}, "admin": {"A", "B", "D"}}
ROLES = {"m1": "member", "m2": "member", "manager": "manager", "admin": "admin", "nobody": "none"}
# Text that is in one record only, by where it is kept.
KINDS = ("title", "body", "sum", "english", "fix", "task")


# Commitments have their own table, which search does not read.
SEARCHED = tuple(k for k in KINDS if k != "task")


def canary(kind, name):
    return f"canary{kind}{name}x"


def run(sql, *args):
    with store.db() as c:
        return [dict(x) for x in c.execute(sql, args)]


def signed_in(name, role):
    from cortex import signin

    uid = str(uuid.uuid5(uuid.NAMESPACE_URL, name))
    token = signin.start_session({"oid": uid, "name": name.title(), "preferred_username": name + "@example.invalid"})
    store.set_role(uid, role)
    return uid, {"Cookie": "cortex_session=" + token, "X-Cortex": "1"}


def record(name, links, restricted=False):
    cid = store.ingest(
        source="manual",
        external_id=name,
        title=canary("title", name),
        kind="meeting",
        consent="confirmed",
        original=VTT.format(canary("body", name)),
    )[0]
    assert worker.process_one()
    folder = store.root() / "communications" / cid
    (folder / "source.wav").write_bytes(canary("audio", name).encode())
    analysis = {
        "mode": "local_llm_review_required",
        "summary": canary("sum", name),
        "translations": [{"segment_id": "s1", "text": canary("english", name)}],
        "warnings": [],
    }
    run(
        "UPDATE communications SET media=?,analysis=?,classification='other',restricted=? WHERE id=?",
        f"communications/{cid}/source.wav",
        store.dump(analysis),
        int(restricted),
        cid,
    )
    run(
        "INSERT INTO corrections(communication_id,segment_id,text,created) VALUES(?,'s1',?,'t')",
        cid,
        canary("body", name) + " " + canary("fix", name),
    )
    run(
        "INSERT INTO commitments(id,communication_id,description,segment_id) VALUES(?,?,?,'s1')",
        "k-" + name,
        cid,
        canary("task", name),
    )
    for candidate in links:
        store.review_link(cid, candidate, True)
    return cid


@pytest.fixture
def world(monkeypatch):
    for key, value in {
        "CORTEX_SIGNIN_TENANT_ID": str(uuid.UUID(int=1)),
        "CORTEX_SIGNIN_CLIENT_ID": str(uuid.UUID(int=2)),
        "CORTEX_SIGNIN_CLIENT_SECRET": "synthetic-secret",
        "CORTEX_PUBLIC_URL": "http://localhost:18600",
    }.items():
        monkeypatch.setenv(key, value)
    for cid, department in (("A", ""), ("B", ""), ("D", "Ops")):
        store.put_candidate({"id": cid, "name": "Candidate " + cid, "department": department})
    ids = {name: record(name, links, restricted=name == "rx") for name, links in RECORDS.items()}
    run("INSERT INTO links(communication_id,candidate_id,confidence,reason) VALUES(?,'A',0.5,'guess')", ids["ru"])
    users, heads = {}, {}
    for name, role in ROLES.items():
        users[name], heads[name] = signed_in(name, role)
    store.add_grant(users["m1"], "candidate", "A")
    store.add_grant(users["m2"], "candidate", "B")
    store.add_grant(users["m2"], "department", "Ops")
    return type("World", (), {"ids": ids, "users": users, "heads": heads})


def names(world, ids):
    back = {v: k for k, v in world.ids.items()}
    return {back[x] for x in ids}


def assert_only(text, allowed):
    for name in set(RECORDS) - allowed:
        for kind in (*KINDS, "audio"):
            assert canary(kind, name) not in text, (kind, name)


@pytest.mark.parametrize("who", SEES)
def test_every_read_path_is_scoped(client, world, who):
    head, allowed = world.heads[who], SEES[who]

    def get(path):
        return client.get("/api/" + path, headers=head)

    listed = get("communications")
    assert names(world, [x["id"] for x in listed.json()]) == allowed
    assert_only(listed.text, allowed)
    for name, cid in world.ids.items():
        visible = {name} & allowed
        for kind in SEARCHED:
            found = get(f"communications?q={canary(kind, name)}").json()
            assert names(world, [x["id"] for x in found]) == visible, (kind, name)
        detail = get("communications/" + cid)
        audio = get(f"communications/{cid}/audio")
        assert (detail.status_code, audio.status_code) == ((200, 200) if visible else (404, 404)), name
        if visible:
            assert detail.json()["media"] is True and "source.wav" not in detail.text
            assert audio.content == canary("audio", name).encode()
            assert_only(detail.text, {name})
    commitments = get("commitments")
    assert {x["id"][2:] for x in commitments.json()} == allowed
    assert_only(commitments.text, allowed)
    question = " ".join(canary(kind, name) for kind in KINDS for name in RECORDS)
    asked = client.post("/api/ask", headers=head, json={"question": question})
    assert names(world, [x["communication_id"] for x in asked.json()["sources"]]) == allowed
    assert_only(asked.text, allowed)
    for candidate in "ABD":
        confirmed = {n for n in allowed if candidate in RECORDS[n]} if candidate in CANDIDATES[who] else set()
        sources = client.post("/api/ask", headers=head, json={"question": question, "candidate_id": candidate})
        assert names(world, [x["communication_id"] for x in sources.json()["sources"]]) == confirmed
        assert names(world, [x["id"] for x in get("communications?candidate_id=" + candidate).json()]) == confirmed
    assert {x["id"] for x in get("candidates").json()} == CANDIDATES[who]


def test_a_person_without_a_role_reads_nothing(client, world):
    cid = world.ids["ra"]
    for path in ("communications", f"communications/{cid}", f"communications/{cid}/audio", "commitments", "candidates"):
        assert client.get("/api/" + path, headers=world.heads["nobody"]).status_code == 403
    assert client.get("/api/me", headers=world.heads["nobody"]).json() == {
        "id": world.users["nobody"],
        "name": "Nobody",
        "role": "none",
        "signed_in": True,
    }
    # A role the code does not know sees nothing either, even with grants.
    run("UPDATE users SET role='owner' WHERE id=?", world.users["m1"])
    assert client.get("/api/communications", headers=world.heads["m1"]).status_code == 403
    person = store.access.Person(world.users["m1"], "", "owner")
    assert store.search(who=person) == [] and store.candidates(who=person) == []
    assert store.get(world.ids["ra"], who=person) is None and store.commitments(who=person) == []


def test_member_sees_only_their_candidates_in_links(client, world):
    store.add_grant(world.users["m1"], "communication", world.ids["rab"])
    r = client.get("/api/communications/" + world.ids["rab"], headers=world.heads["m1"]).json()
    assert [x["candidate_id"] for x in r["links"]] == ["A"]
    # The record is open to them; filtering by the hidden candidate must still not reveal the link.
    for candidate, count in (("B", 0), ("A", 2)):
        found = client.get("/api/communications?candidate_id=" + candidate, headers=world.heads["m1"]).json()
        assert len(found) == count


def test_grant_of_one_restricted_record(client, world):
    for who in ("m2", "manager"):
        store.add_grant(world.users[who], "communication", world.ids["rx"])
        assert client.get("/api/communications/" + world.ids["rx"], headers=world.heads[who]).status_code == 200


def test_changes_apply_at_once(client, world):
    def status(who, name):
        return client.get("/api/communications/" + world.ids[name], headers=world.heads[who]).status_code

    assert status("m1", "ra") == 200
    store.review_link(world.ids["ra"], "B", True)  # a second candidate, not granted
    assert status("m1", "ra") == 404
    store.review_link(world.ids["ra"], "B", False)
    assert status("m1", "ra") == 200
    store.remove_grant(world.users["m1"], "candidate", "A")
    assert status("m1", "ra") == 404
    assert status("m2", "rd") == 200
    store.put_candidate({"id": "D", "name": "Candidate D", "department": None})  # keeps it
    assert status("m2", "rd") == 200
    store.put_candidate({"id": "D", "name": "Candidate D", "department": ""})  # clears it
    assert status("m2", "rd") == 404
    store.set_role(world.users["manager"], "none")
    assert status("manager", "rb") == 403
    store.restrict(world.ids["rb"], True)
    assert status("m2", "rb") == 404


def hidden_requests(cid, kid):
    return [
        ("GET", f"/api/communications/{cid}", None),
        ("GET", f"/api/communications/{cid}/audio", None),
        ("POST", f"/api/communications/{cid}/corrections", {"segment_id": "s1", "text": "changed"}),
        ("POST", f"/api/commitments/{kid}", {"state": "done"}),
    ]


@pytest.mark.parametrize("who,name", [("m1", "rb"), ("m1", "rab"), ("m1", "rx"), ("m1", "ru"), ("manager", "rx")])
def test_hidden_answers_like_missing(client, world, who, name):
    requests = hidden_requests(world.ids[name], "k-" + name)
    if who == "manager":
        requests += [
            ("POST", f"/api/communications/{world.ids[name]}/review", {"candidate_id": "B", "accept": True}),
            ("POST", f"/api/communications/{world.ids[name]}/retry", None),
        ]
    missing = str(uuid.uuid4())
    for method, path, body in requests:
        hidden = client.request(method, path, headers=world.heads[who], json=body)
        other = path.replace(world.ids[name], missing).replace("k-" + name, "k-none")
        gone = client.request(method, other, headers=world.heads[who], json=body)
        assert hidden.status_code == 404 == gone.status_code, path
        assert hidden.content == gone.content, path
    assert run("SELECT state FROM commitments WHERE id=?", "k-" + name) == [{"state": "proposed"}]
    assert len(run("SELECT 1 FROM corrections WHERE communication_id=?", world.ids[name])) == 1


def assert_withheld(client, world, who, name):
    head, cid = world.heads[who], world.ids[name]
    r = client.get("/api/communications/" + cid, headers=head)
    assert r.json()["analysis"] == {"warnings": [store.WITHHELD]}
    assert r.json()["commitments"] == [] and r.json()["classification"] is None
    for kind in ("sum", "english", "task"):
        assert canary(kind, name) not in r.text
    listed = {x["id"]: x for x in client.get("/api/communications", headers=head).json()}
    assert listed[cid]["classification"] is None
    for kind in ("sum", "english"):
        assert client.get(f"/api/communications?q={canary(kind, name)}", headers=head).json() == []
    assert client.get(f"/api/communications?q={canary('body', name)}", headers=head).json()
    asked = client.post("/api/ask", headers=head, json={"question": canary("body", name)})
    assert asked.json()["sources"] and canary("english", name) not in asked.text
    assert client.post("/api/ask", headers=head, json={"question": canary("english", name)}).json()["sources"] == []
    assert canary("task", name) not in client.get("/api/commitments", headers=head).text
    assert client.post(f"/api/commitments/k-{name}", headers=head, json={"state": "done"}).status_code == 404


def draws_on(world, name, source):
    run("INSERT INTO analysis_sources(communication_id,source_id) VALUES(?,?)", world.ids[name], source)


def test_analysis_drawing_on_a_hidden_record_is_withheld(client, world):
    draws_on(world, "ra", world.ids["rb"])
    assert_withheld(client, world, "m1", "ra")
    for who in ("manager", "admin"):  # they can open the source
        r = client.get("/api/communications/" + world.ids["ra"], headers=world.heads[who]).json()
        assert r["analysis"]["summary"] == canary("sum", "ra") and r["commitments"]
    store.restrict(world.ids["rb"], True)
    assert_withheld(client, world, "manager", "ra")
    store.restrict(world.ids["rb"], False)
    store.delete(world.ids["rb"])
    assert_withheld(client, world, "manager", "ra")
    r = client.get("/api/communications/" + world.ids["ra"], headers=HEAD).json()
    assert r["analysis"]["summary"] == canary("sum", "ra")


def test_relinking_a_source_withholds(client, world):
    store.review_link(world.ids["rb"], "A", True)
    store.review_link(world.ids["rb"], "B", False)
    draws_on(world, "ra", world.ids["rb"])
    r = client.get("/api/communications/" + world.ids["ra"], headers=world.heads["m1"]).json()
    assert r["analysis"]["summary"] == canary("sum", "ra")
    store.review_link(world.ids["rb"], "B", True)
    assert_withheld(client, world, "m1", "ra")


def test_a_kept_commitment_remembers_what_it_drew_on(client, world):
    run("UPDATE commitments SET sources=? WHERE id='k-ra'", json.dumps([world.ids["rb"]]))
    head = world.heads["m1"]
    r = client.get("/api/communications/" + world.ids["ra"], headers=head).json()
    assert r["analysis"]["summary"] and r["commitments"] == []
    assert client.get("/api/commitments", headers=head).json() == []
    assert client.post("/api/commitments/k-ra", headers=head, json={"state": "done"}).status_code == 404
    kept = client.get("/api/commitments", headers=world.heads["manager"]).json()
    assert "k-ra" in [x["id"] for x in kept] and "sources" not in kept[0]


def test_worker_history_and_sources(client, world, monkeypatch):
    seen = []

    def analyze(r, segments, history):
        seen.append({x["id"] for x in history})
        return {
            "mode": "local_llm_review_required",
            "summary": "new",
            "classification": "other",
            "commitments": [{"segment_id": "s1", "description": "follow " + r["id"], "owner": None, "due": None}],
        }

    monkeypatch.setattr(intelligence, "analyze", analyze)
    ids = world.ids

    def reanalyze(name):
        assert client.post(f"/api/communications/{ids[name]}/retry", headers=HEAD).status_code == 200
        assert worker.process_one()
        rows = run("SELECT source_id FROM analysis_sources WHERE communication_id=?", ids[name])
        assert {x["source_id"] for x in rows} >= seen[-1]
        return seen[-1], {x["source_id"] for x in rows}

    # Only A: not the record that is also about B, nor the restricted one.
    assert reanalyze("ra") == (set(), set())
    # A and B: the records about either or both.
    history, sources = reanalyze("rab")
    assert history == sources == {ids["ra"], ids["rb"]}
    # What a source drew on is carried along, and a source that drew on something not allowed is left out.
    draws_on(world, "rb", ids["rd"])
    assert reanalyze("rab")[0] == {ids["ra"]}
    ids["ra2"] = record("ra2", ["A"])
    history, sources = reanalyze("ra2")
    assert history == sources == {ids["ra"]}
    history, sources = reanalyze("rab")
    assert history == sources == {ids["ra"], ids["ra2"]}
    # A restricted record can draw on open ones; nothing draws on it.
    assert reanalyze("rx")[0] == {ids["ra"], ids["ra2"]}
    kept = run("SELECT sources FROM commitments WHERE communication_id=? AND description LIKE 'follow%'", ids["rx"])
    assert set(json.loads(kept[0]["sources"])) == {ids["ra"], ids["ra2"]}
    store.delete(ids["ra"])
    assert run("SELECT 1 FROM analysis_sources WHERE communication_id=?", ids["ra"]) == []
    assert run("SELECT 1 FROM analysis_sources WHERE source_id=?", ids["ra"])


def test_note_without_a_model_has_no_sources(world):
    store.retry(world.ids["rab"])
    assert worker.process_one()
    assert run("SELECT 1 FROM analysis_sources") == []


# Every route, with who may use it: anonymous, none, member, manager, admin.
PUBLIC = (200, 200, 200, 200, 200)
REDIRECT = (302, 302, 302, 302, 302)
EVERYONE = (401, 200, 200, 200, 200)
MEMBER = (401, 403, 200, 200, 200)
MANAGER = (401, 403, 403, 200, 200)
ADMIN = (401, 403, 403, 403, 200)
TEXT = {"title": "T", "text": "line", "consent": True}
AUDIO = {"data": {"title": "A", "consent": "true"}, "files": {"file": ("x.wav", b"synthetic")}}
ROUTES = {
    ("GET", "/"): (PUBLIC, {}),
    ("GET", "/favicon.ico"): ((204,) * 5, {}),
    ("GET", "/health"): (PUBLIC, {}),
    ("GET", "/static"): (PUBLIC, {"url": "/static/app.js"}),
    ("GET", "/auth/status"): (PUBLIC, {}),
    ("GET", "/auth/login"): (REDIRECT, {}),
    ("GET", "/auth/callback"): (REDIRECT, {}),
    ("POST", "/auth/logout"): (PUBLIC, {}),
    ("GET", "/api/me"): (EVERYONE, {}),
    ("GET", "/api/candidates"): (MEMBER, {}),
    ("POST", "/api/candidates"): (MANAGER, {"json": {"id": "E", "name": "E"}}),
    ("POST", "/api/ingest/text"): (MANAGER, {"json": TEXT}),
    ("POST", "/api/ingest/audio"): (MANAGER, AUDIO),
    ("GET", "/api/communications"): (MEMBER, {}),
    ("GET", "/api/communications/{cid}"): (MEMBER, {}),
    ("DELETE", "/api/communications/{cid}"): (ADMIN, {}),
    ("GET", "/api/communications/{cid}/audio"): (MEMBER, {}),
    ("POST", "/api/communications/{cid}/review"): (MANAGER, {"json": {"candidate_id": "A", "accept": True}}),
    ("POST", "/api/communications/{cid}/retry"): (MANAGER, {}),
    ("POST", "/api/communications/{cid}/restrict"): (ADMIN, {"json": {"restricted": True}}),
    ("POST", "/api/communications/{cid}/corrections"): (MEMBER, {"json": {"segment_id": "s1", "text": "x"}}),
    ("GET", "/api/review"): (MANAGER, {}),
    ("GET", "/api/commitments"): (MEMBER, {}),
    ("POST", "/api/commitments/{kid}"): (MEMBER, {"json": {"state": "done"}}),
    ("GET", "/api/coverage"): (ADMIN, {}),
    ("POST", "/api/calls/{call_id}/disposition"): (ADMIN, {"json": {"disposition": "missing", "note": "n"}}),
    ("POST", "/api/ask"): (MEMBER, {"json": {"question": "line"}}),
    ("GET", "/api/audit"): (ADMIN, {}),
    ("GET", "/api/users"): (ADMIN, {}),
    ("POST", "/api/users/{user_id}"): (ADMIN, {"json": {"role": "member"}}),
    ("POST", "/api/users/{user_id}/grants"): (ADMIN, {"json": {"kind": "candidate", "value": "A"}}),
    ("DELETE", "/api/users/{user_id}/grants"): (ADMIN, {"params": {"kind": "candidate", "value": "A"}}),
}


def test_no_route_is_left_out_of_the_matrix():
    found = set()
    for route in app.routes:
        for method in getattr(route, "methods", None) or ["GET"]:
            found.add((method, route.path))
    assert found == set(ROUTES)


def call(client, world, route, headers):
    method, path = route
    extra = dict(ROUTES[route][1])
    url = extra.pop("url", None) or path.format(
        cid=world.ids["ra"], kid="k-ra", call_id="call1", user_id=world.users["m2"]
    )
    return client.request(method, url, headers=headers, follow_redirects=False, **extra)


@pytest.mark.parametrize("column,who", list(enumerate(["anonymous", "nobody", "m1", "manager", "admin"])))
@pytest.mark.parametrize("route", ROUTES, ids=" ".join)
def test_route_matrix(client, world, route, column, who):
    run("INSERT INTO calls(id,metadata) VALUES('call1','{}')")
    head = world.heads.get(who, {"X-Cortex": "1"})
    assert call(client, world, route, head).status_code == ROUTES[route][0][column]


@pytest.mark.parametrize("route", [r for r in ROUTES if r[0] != "GET"], ids=" ".join)
def test_changes_by_cookie_need_the_header(client, world, route):
    run("INSERT INTO calls(id,metadata) VALUES('call1','{}')")
    head = {"Cookie": world.heads["admin"]["Cookie"]}
    before = run("SELECT count(*) AS n FROM audit")
    assert call(client, world, route, head).status_code == 403
    assert run("SELECT count(*) AS n FROM audit") == before


def test_authorization_header_alone_counts(client, world):
    cookie = world.heads["admin"]
    for value in ("Bearer wrong", "", INGEST_HEAD["Authorization"]):
        assert client.get("/api/communications", headers={**cookie, "Authorization": value}).status_code == 401
    assert client.get("/api/me", headers=HEAD).json() == {
        "id": "admin-token",
        "name": "Administrator token",
        "role": "admin",
        "signed_in": False,
    }


def test_sessions_work_without_an_admin_token(client, world, monkeypatch):
    monkeypatch.setenv("CORTEX_ADMIN_TOKEN", "short")
    assert client.get("/api/communications", headers=world.heads["admin"]).status_code == 200
    assert client.get("/api/communications", headers={"Authorization": "Bearer short"}).status_code == 503
    assert client.get("/api/communications", headers={"Authorization": "Bearer " + TOKEN}).status_code == 503
    assert client.get("/api/communications").status_code == 401


def upload(world, who, header=True):
    from test_uploads import call_asgi

    head = dict(world.heads[who], **{"Content-Type": "multipart/form-data; boundary=b"})
    if not header:
        del head["X-Cortex"]
    return call_asgi(head, [b"x"])


def test_upload_by_a_session_is_checked_before_the_body_is_read(world):
    assert upload(world, "m1") == (403, 0)
    assert upload(world, "nobody") == (403, 0)
    assert upload(world, "manager", header=False) == (403, 0)
    assert upload(world, "manager")[1] > 0


def test_manager_import_of_a_hidden_record(client, world):
    body = {"title": "T", "text": "line", "consent": True, "external_id": "rx"}
    r = client.post("/api/ingest/text", headers=world.heads["manager"], json=body)
    assert r.json() == {"id": None, "created": False, "deleted": False, "exists": True}
    body["external_id"] = "ra"
    r = client.post("/api/ingest/text", headers=world.heads["manager"], json=body)
    assert r.json() == {"id": world.ids["ra"], "created": False}


def test_administration(client, world):
    head, uid = world.heads["admin"], world.users["nobody"]
    listed = {x["id"]: x for x in client.get("/api/users", headers=head).json()}
    assert set(listed[uid]) == {"id", "name", "username", "role", "last_login", "grants"}
    assert listed[world.users["m2"]]["grants"] == [
        {"kind": "candidate", "value": "B"},
        {"kind": "department", "value": "Ops"},
    ]

    def post(path, body):
        return client.post("/api/" + path, headers=head, json=body).status_code

    assert post(f"users/{uid}", {"role": "owner"}) == 422
    assert post("users/nobody-here", {"role": "member"}) == 404
    assert post(f"users/{world.users['admin']}", {"role": "none"}) == 400
    assert post(f"users/{uid}", {"role": "member"}) == 200
    assert post("users/nobody-here/grants", {"kind": "candidate", "value": "A"}) == 404
    for kind, value in [("candidate", "missing"), ("communication", "missing")]:
        assert post(f"users/{uid}/grants", {"kind": kind, "value": value}) == 400
    assert post(f"users/{uid}/grants", {"kind": "department", "value": "  "}) == 422
    assert post(f"users/{uid}/grants", {"kind": "everything", "value": "A"}) == 422
    assert post(f"users/{uid}/grants", {"kind": "candidate", "value": "A"}) == 200
    assert client.get("/api/communications", headers=world.heads["nobody"]).json()
    r = client.delete(f"/api/users/{uid}/grants?kind=candidate&value=A", headers=head)
    assert r.status_code == 200
    assert client.get("/api/communications", headers=world.heads["nobody"]).json() == []
    assert post(f"communications/{world.ids['ra']}/restrict", {"restricted": True}) == 200
    assert post(f"communications/{uuid.uuid4()}/restrict", {"restricted": True}) == 404
    question = "very private question"
    assert post("ask", {"question": question}) == 200
    log = client.get("/api/audit", headers=head)
    assert question not in log.text
    mine = [x for x in log.json() if x["actor"] == world.users["admin"]]
    assert {x["actor_name"] for x in mine} == {"Admin"}
    assert {x["event"] for x in mine} >= {"signin", "role_change", "grant_add", "grant_remove", "restrict", "ask"}


def test_the_caller_is_the_actor(client, world):
    head, cid = world.heads["manager"], world.ids["ra"]
    client.post("/api/candidates", headers=head, json={"id": "E", "name": "E", "department": "  Ops  "})
    assert run("SELECT department FROM candidates WHERE id='E'") == [{"department": "Ops"}]
    client.post("/api/candidates", headers=head, json={"id": "E", "name": "E"})
    assert run("SELECT department FROM candidates WHERE id='E'") == [{"department": "Ops"}]
    assert client.post("/api/candidates", headers=head, json={"id": "E", "name": "E", "department": "x" * 101}).is_error
    client.post(f"/api/communications/{cid}/review", headers=head, json={"candidate_id": "B", "accept": False})
    client.post("/api/commitments/k-ra", headers=head, json={"state": "done"})
    client.post(f"/api/communications/{cid}/corrections", headers=head, json={"segment_id": "s1", "text": "y"})
    client.delete(f"/api/communications/{cid}", headers=HEAD)
    by = {(x["event"], x["actor"]) for x in run("SELECT event,actor FROM audit")}
    manager = world.users["manager"]
    for event in ("candidate_upsert", "candidate_link_review", "commitment_state", "transcript_correction"):
        assert (event, manager) in by
    assert ("delete", "admin-token") in by


OLD = """
CREATE TABLE candidates(id TEXT PRIMARY KEY,name TEXT NOT NULL,email TEXT,aliases TEXT NOT NULL,owner TEXT);
CREATE TABLE communications(id TEXT PRIMARY KEY,source TEXT NOT NULL,external_id TEXT NOT NULL,title TEXT NOT NULL,occurred TEXT NOT NULL,participants TEXT NOT NULL,kind TEXT NOT NULL,status TEXT NOT NULL,consent TEXT NOT NULL,media TEXT,original TEXT,segments TEXT,analysis TEXT,classification TEXT,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL, UNIQUE(source,external_id));
CREATE TABLE links(communication_id TEXT REFERENCES communications(id),candidate_id TEXT REFERENCES candidates(id),confidence REAL NOT NULL,reason TEXT NOT NULL,reviewed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(communication_id,candidate_id));
CREATE TABLE commitments(id TEXT PRIMARY KEY,communication_id TEXT REFERENCES communications(id),owner TEXT,description TEXT NOT NULL,due TEXT,segment_id TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'proposed');
CREATE TABLE audit(id INTEGER PRIMARY KEY AUTOINCREMENT,at TEXT,actor TEXT,event TEXT,target TEXT,detail TEXT);
INSERT INTO candidates VALUES('A','Old candidate',NULL,'[]',NULL);
INSERT INTO audit(at,actor,event,target,detail) VALUES('t','admin','read','model','');
"""


def test_old_database_keeps_its_data_and_hides_what_cannot_be_traced(tmp_path, monkeypatch):
    old = tmp_path / "old"
    old.mkdir()
    monkeypatch.setenv("CORTEX_DATA", str(old))
    c = sqlite3.connect(old / "cortex.db")
    c.executescript(OLD)
    for cid, mode in (("model", "local_llm_review_required"), ("plain", "extractive")):
        c.execute(
            "INSERT INTO communications VALUES(?,'manual',?,'Old','2026-01-01T00:00:00+00:00','[]','meeting','ready',"
            "'confirmed',NULL,'x','[]',?,'other',NULL,'t','t')",
            (cid, cid, json.dumps({"mode": mode, "summary": "kept summary"})),
        )
        c.execute("INSERT INTO links VALUES(?,'A',1,'manual review',1)", (cid,))
    c.execute("INSERT INTO commitments VALUES('k','model',NULL,'kept task',NULL,'s1','confirmed')")
    c.commit()
    c.close()
    store.init()
    store.init()
    assert store.get("model")["analysis"]["summary"] == "kept summary" and store.get("model")["restricted"] == 0
    assert store.candidates()[0]["department"] is None and store.commitments()[0]["description"] == "kept task"
    manager = store.access.Person("m", "", "manager")
    assert store.get("model", who=manager)["analysis"] == {"warnings": [store.WITHHELD]}
    assert store.commitments(who=manager) == []
    assert store.get("plain", who=manager)["analysis"]["summary"] == "kept summary"
    assert run("SELECT actor FROM audit") == [{"actor": "admin"}]
