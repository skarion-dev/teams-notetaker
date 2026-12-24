import re

import pytest
from conftest import HEAD, INGEST_HEAD

from cortex import intelligence, speech, store, worker

VTT = (
    "WEBVTT\n\n00:00:01.500 --> 00:00:04.000\n<v Fish &amp; &lt;Chips&gt;>Hello &amp; welcome</v>\n\n"
    "01:02:03.000 --> 01:02:04.250\n<v Demo AM>Second</v>"
)


def send(client, **extra):
    body = {
        "title": "Meeting",
        "text": VTT,
        "participants": ["Demo AM"],
        "kind": "meeting",
        "consent": True,
        "occurred": "2026-03-01T10:00:00+06:00",
        "external_id": "42",
        "source": "notetaker",
        **extra,
    }
    return client.post("/api/ingest/text", headers=INGEST_HEAD, json=body)


def test_notetaker_intake(client):
    r = send(client).json()
    assert r["created"]
    assert send(client).json() == {"id": r["id"], "created": False}
    worker.process_one()
    record = store.get(r["id"])
    assert record["source"] == "notetaker"
    assert record["occurred"] == "2026-03-01T04:00:00+00:00"
    assert [(s["speaker"], s["start"], s["end"], s["text"]) for s in record["segments"]] == [
        ("Fish & <Chips>", 1.5, 4.0, "Hello & welcome"),
        ("Demo AM", 3723.0, 3724.25, "Second"),
    ]


def test_source_is_restricted(client):
    assert send(client, source="graph_mail").status_code == 422


@pytest.mark.parametrize("when", ["yesterday", "2026-13-01T00:00:00Z", "2026-03-01", "0001-01-01T00:00:00+14:00"])
def test_bad_timestamp_is_refused(client, when):
    assert send(client, occurred=when).status_code == 400
    assert store.search() == []


def test_order_follows_time_not_text(client):
    early = send(client, external_id="1", occurred="2026-03-01T10:00:00+06:00").json()["id"]
    late = send(client, external_id="2", occurred="2026-03-01T05:00:00.1234567Z").json()["id"]
    assert [x["id"] for x in store.search()] == [late, early]


def test_webvtt_forms():
    text = (
        "\ufeffWEBVTT - synthetic\r\nKind: captions\r\n\r\nNOTE this --> is a comment\r\n\r\n"
        "STYLE\r\n::cue { color: red }\r\n\r\n"
        "intro-1\r\n00:01.000 --> 00:02.000 align:start\r\n<v.loud.first Ada B>one\r\ntwo <i>three</i></v>\r\n\r\n"
        "00:03.000 --> 00:04.000\r\n<v A>yes</v> <v B>no</v>\r\n\r\n"
        "00:05.000 --> 00:06.000\r\n<v\nLong Name>wrapped\r\n"
    )
    assert [(s["speaker"], s["start"], s["text"]) for s in speech.parse(text)] == [
        ("Ada B", 1.0, "one two three"),
        ("A", 3.0, "yes"),
        ("B", 3.0, "no"),
        ("Long Name", 5.0, "wrapped"),
    ]


def test_security_headers_everywhere(client):
    for path, headers in [
        ("/", {}),
        ("/static/app.js", {}),
        ("/static/app.css", {}),
        ("/health", {}),
        ("/api/communications", HEAD),
        ("/api/communications", {}),
        ("/nothing", {}),
    ]:
        h = client.get(path, headers=headers).headers
        assert "default-src 'none'" in h["content-security-policy"], path
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert "unsafe" not in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["referrer-policy"] == "no-referrer"
        if path.startswith("/api/") or path == "/":
            assert h["cache-control"] == "no-store"


def test_unhandled_error_has_headers(monkeypatch):
    from fastapi.testclient import TestClient

    from cortex.api import app

    monkeypatch.setattr(store, "coverage", lambda: 1 / 0)
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.get("/api/coverage", headers=HEAD)
    assert r.status_code == 500 and "content-security-policy" in r.headers


def test_page_has_nothing_inline_and_no_docs(client):
    page = client.get("/").text
    assert "<style" not in page and not re.search(r"<script(?![^>]*\ssrc=)", page)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/redoc").status_code == 404


def test_non_ascii_token_is_refused(client):
    r = client.get("/api/communications", headers={"Authorization": "Bearer é".encode("latin-1")})
    assert r.status_code == 401


def test_search_finds_corrected_text(client):
    cid = send(client).json()["id"]
    worker.process_one()
    store.correct(cid, "s1", "replacementword")
    worker.process_one()
    assert [x["id"] for x in store.search("replacementword")] == [cid]


def test_model_row_with_odd_segment_id_is_ignored(monkeypatch):
    monkeypatch.setenv("CORTEX_LLM_MODEL", "fake")
    monkeypatch.setattr(intelligence, "llm", lambda *a: {"translations": [{"segment_id": ["s1"], "text": "x"}]})
    result = intelligence.analyze({"title": "T", "occurred": "now"}, speech.parse("line"), [])
    assert result["translations"] == []
