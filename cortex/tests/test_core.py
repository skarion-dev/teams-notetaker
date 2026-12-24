import pytest, json, httpx
from fastapi.testclient import TestClient
from cortex import store, worker, speech, intelligence, graph
from cortex.api import app

TOKEN = "a" * 32
HEAD = {"Authorization": "Bearer " + TOKEN}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CORTEX_DATA", str(tmp_path))
    monkeypatch.setenv("CORTEX_ADMIN_TOKEN", TOKEN)
    monkeypatch.delenv("CORTEX_LLM_MODEL", raising=False)
    store.init()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def put(c):
    assert (
        c.post(
            "/api/candidates",
            headers=HEAD,
            json={"id": "C1", "name": "Demo Candidate", "email": "x@example.invalid", "aliases": ["Demo"]},
        ).status_code
        == 200
    )


def ingest(c, **kw):
    d = {
        "title": "Banglish meeting",
        "text": "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v AM>Resume টা update করা হয় নাই।</v>",
        "participants": ["x@example.invalid"],
        "consent": True,
    }
    d.update(kw)
    return c.post("/api/ingest/text", headers=HEAD, json=d)


def test_auth_and_consent(client):
    assert client.get("/api/communications").status_code == 401
    assert ingest(client, consent=False).status_code == 400
    assert client.get("/api/communications", headers=HEAD).json() == []


def test_ingest_process_review_search(client):
    put(client)
    r = ingest(client).json()
    cid = r["id"]
    assert ingest(client).json() == {"id": cid, "created": False}
    assert worker.process_one()
    m = client.get("/api/communications/" + cid, headers=HEAD).json()
    assert m["status"] == "ready"
    assert m["segments"][0]["speaker"] == "AM"
    assert m["segments"][0]["start"] == 1
    assert m["analysis"]["mode"] == "extractive"
    assert len(client.get("/api/review", headers=HEAD).json()) == 1
    p = store.root() / "candidates" / "C1" / "communications" / (cid + ".json")
    assert not p.exists()
    assert (
        client.post(
            "/api/communications/" + cid + "/review", headers=HEAD, json={"candidate_id": "C1", "accept": True}
        ).status_code
        == 200
    )
    assert p.exists()
    assert len(client.get("/api/communications?candidate_id=C1", headers=HEAD).json()) == 1
    assert (
        client.post("/api/ask", headers=HEAD, json={"question": "resume", "candidate_id": "C1"}).json()["sources"][0][
            "segment_id"
        ]
        == "s1"
    )
    assert (
        client.post(
            "/api/communications/" + cid + "/review", headers=HEAD, json={"candidate_id": "C1", "accept": False}
        ).status_code
        == 200
    )
    assert not p.exists()
    assert client.get("/api/communications?candidate_id=C1", headers=HEAD).json() == []


def test_retry_keeps_rejection(client):
    put(client)
    cid = ingest(client).json()["id"]
    worker.process_one()
    store.review_link(cid, "C1", False)
    assert client.post("/api/communications/" + cid + "/retry", headers=HEAD, json={}).status_code == 200
    worker.process_one()
    assert store.get(cid)["links"][0]["reviewed"] == -1


def test_model_evidence_validation(monkeypatch):
    monkeypatch.setenv("CORTEX_LLM_MODEL", "fake")
    monkeypatch.setattr(
        intelligence,
        "llm",
        lambda *a: {
            "summary": "Review",
            "classification": "candidate_followup",
            "translations": [{"segment_id": "s1", "text": "Resume not updated."}],
            "commitments": [
                {
                    "segment_id": "s1",
                    "quote": "update করা হয় নাই",
                    "description": "Review resume",
                    "owner": None,
                    "due": None,
                },
                {"segment_id": "fake", "quote": "invented", "description": "bad"},
            ],
            "decisions": [{"segment_id": "s1", "quote": "invented", "text": "bad"}],
        },
    )
    s = speech.parse("Resume update করা হয় নাই")
    a = intelligence.analyze({"title": "Test", "occurred": "today"}, s, [])
    assert len(a["commitments"]) == 1
    assert a["decisions"] == []
    assert len(a["translations"]) == 1


def test_coverage(client):
    with store.db() as c:
        c.execute("INSERT INTO calls(id,kind,metadata) VALUES('call1','peerToPeer','{}')")
    assert client.get("/api/coverage", headers=HEAD).json()["counts"] == {"unreconciled": 1}
    assert client.post("/api/calls/call1/disposition", headers=HEAD, json={"disposition": "missing"}).status_code == 400
    assert (
        client.post(
            "/api/calls/call1/disposition",
            headers=HEAD,
            json={"disposition": "consent_declined", "note": "Participant declined"},
        ).status_code
        == 200
    )
    assert client.get("/api/coverage", headers=HEAD).json()["counts"] == {"consent_declined": 1}


def test_graph_scope(monkeypatch):
    monkeypatch.setenv("GRAPH_ENABLED", "false")
    with pytest.raises(RuntimeError):
        graph.run_once()
    g = graph.Graph.__new__(graph.Graph)
    with pytest.raises(ValueError):
        g.url("https://evil.invalid/v1.0/abc")
    assert g.url("/users/abc") == "https://graph.microsoft.com/v1.0/users/abc"


def test_graph_mock_import(monkeypatch):
    user = "11111111-1111-1111-1111-111111111111"
    monkeypatch.setenv("GRAPH_ENABLED", "true")
    monkeypatch.setenv("GRAPH_AUTHORIZED_POLICY", "true")
    monkeypatch.setenv("GRAPH_APPROVED_USER_IDS", user)
    for k in ["GRAPH_ADHOC", "GRAPH_RECORDINGS", "GRAPH_MEETING_DETAILS", "GRAPH_EMAIL", "GRAPH_CALL_RECORDS"]:
        monkeypatch.setenv(k, "false")

    class Fake:
        def pages(self, path, params=None):
            assert user in path
            yield {
                "id": "tr1",
                "meetingId": "mt1",
                "transcriptContentUrl": "https://graph.microsoft.com/v1.0/test",
                "createdDateTime": "2026-12-24T12:00:00Z",
            }

        def get(self, *args, **kwargs):
            return httpx.Response(200, content=b"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v A>Test</v>")

    graph.run_once(Fake())
    graph.run_once(Fake())
    assert len(store.search()) == 1
    assert worker.process_one()
    assert store.get(store.search()[0]["id"])["status"] == "ready"


def test_audio_unauthorized_and_bad_extension(client):
    r = client.post(
        "/api/ingest/audio",
        headers=HEAD,
        data={"title": "Audio", "consent": "false"},
        files={"file": ("x.wav", b"fake")},
    )
    assert r.status_code == 400
    r = client.post(
        "/api/ingest/audio",
        headers=HEAD,
        data={"title": "Audio", "consent": "true"},
        files={"file": ("x.exe", b"fake")},
    )
    assert r.status_code == 400


def test_ingest_token_only(client, monkeypatch):
    monkeypatch.setenv("CORTEX_INGEST_TOKEN", "b" * 32)
    h = {"Authorization": "Bearer " + "b" * 32}
    assert (
        client.post(
            "/api/ingest/text", headers=h, json={"title": "test", "text": "example", "consent": True}
        ).status_code
        == 200
    )
    assert client.get("/api/communications", headers=h).status_code == 401


def test_worker_failure_raw_survives(client, monkeypatch):
    cid = ingest(client).json()["id"]
    monkeypatch.setattr(intelligence, "analyze", lambda *a: (_ for _ in ()).throw(RuntimeError("secret")))
    assert worker.process_one()
    r = store.get(cid)
    assert r["status"] == "failed" and r["segments"]
    assert r["error"] == "RuntimeError"


def test_correction_preserves_raw(client):
    cid = ingest(client).json()["id"]
    worker.process_one()
    old = store.get(cid)["segments"][0]["text"]
    assert (
        client.post(
            "/api/communications/" + cid + "/corrections",
            headers=HEAD,
            json={"segment_id": "s1", "text": "সংশোধিত resume"},
        ).status_code
        == 200
    )
    worker.process_one()
    r = store.get(cid)
    assert r["segments"][0]["text"] == old
    assert r["effective_segments"][0]["text"] == "সংশোধিত resume"
    assert "সংশোধিত" in store.wordset("সংশোধিত resume")
