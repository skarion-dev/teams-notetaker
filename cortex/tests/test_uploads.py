import asyncio
import hashlib

import httpx
import pytest
from conftest import HEAD

from cortex import graph, speech, store, worker
from cortex.api import app

MB = 1024 * 1024


def upload(client, content, name="a.wav", **data):
    fields = {"title": "Synthetic audio", "consent": "true", **data}
    return client.post("/api/ingest/audio", headers=HEAD, data=fields, files={"file": (name, content)})


def stored_files():
    return [p for top in ("incoming", "communications") for p in (store.root() / top).rglob("*")]


def count():
    with store.db() as c:
        return c.execute("SELECT count(*) FROM communications").fetchone()[0]


def test_upload_is_stored_once_and_keeps_the_dedup_hash(client):
    content = b"synthetic audio " * 100_000
    first = upload(client, content, participants='["p@example.invalid"]').json()
    again = upload(client, content, participants='["p@example.invalid"]').json()
    assert first["created"] and again == {"id": first["id"], "created": False}
    record = store.get(first["id"])
    assert (store.root() / record["media"]).read_bytes() == content
    # The formula used before uploads were streamed.
    expected = hashlib.sha256(b'Synthetic audio["p@example.invalid"]meeting' + content).hexdigest()
    assert record["external_id"] == expected
    assert list((store.root() / "incoming").iterdir()) == []
    assert len(list((store.root() / "communications").iterdir())) == 1


def test_stage_stops_reading_at_the_cap():
    read = []

    def chunks():
        for i in range(100):
            read.append(i)
            yield b"x" * MB

    with pytest.raises(store.UploadRejected):
        store.stage(chunks(), 3 * MB)
    assert len(read) == 4
    assert stored_files() == []


@pytest.mark.parametrize("size", [0, MB + MB // 2, 8 * MB])
def test_refused_upload_leaves_nothing(client, monkeypatch, size):
    monkeypatch.setenv("CORTEX_MAX_UPLOAD_MB", "1")
    assert upload(client, b"x" * size).status_code == 413
    assert stored_files() == [] and count() == 0


@pytest.mark.parametrize("name,extra", [("a.exe", {}), ("a.wav", {"participants": "{"}), ("a.wav", {"title": "  "})])
def test_invalid_upload_leaves_nothing(client, name, extra):
    assert upload(client, b"x" * 100, name, **extra).status_code == 400
    assert stored_files() == [] and count() == 0


def call_asgi(headers, body_chunks, path="/api/ingest/audio"):
    """Drive the app directly, to see how much of the body it asks for."""
    sent, read = [], []
    chunks = iter(body_chunks)

    async def receive():
        read.append(1)
        chunk = next(chunks, b"")
        return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
    }
    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], len(read)


def test_oversized_content_length_is_refused_unread(monkeypatch):
    monkeypatch.setenv("CORTEX_MAX_UPLOAD_MB", "1")
    assert call_asgi(dict(HEAD, **{"Content-Length": str(100 * MB)}), []) == (413, 0)
    assert call_asgi(dict(HEAD, **{"Content-Length": str(100 * MB)}), [], "/api/ingest/text") == (413, 0)


def test_upload_without_a_token_is_refused_unread():
    assert call_asgi({"Content-Type": "multipart/form-data; boundary=b"}, [b"x"]) == (401, 0)


def test_body_without_length_is_cut_off(monkeypatch):
    monkeypatch.setenv("CORTEX_MAX_UPLOAD_MB", "1")
    part = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n\r\n'
    headers = dict(HEAD, **{"Content-Type": "multipart/form-data; boundary=b"})
    status, reads = call_asgi(headers, [part] + [b"x" * MB] * 50)
    assert status == 413 and reads < 10
    assert stored_files() == []


def test_database_failure_after_the_move_leaves_no_folder(monkeypatch):
    def broken(*args):
        raise RuntimeError("database")

    monkeypatch.setattr(store, "audit", broken)
    staged = store.stage([b"audio"], MB)
    with pytest.raises(RuntimeError):
        store.ingest(
            source="manual_audio", external_id=None, title="T", kind="meeting", consent="confirmed", media_path=staged
        )
    assert stored_files() == [] and count() == 0


def test_folder_left_by_a_killed_ingest_is_swept():
    folder = store.root() / "communications" / "half-written"
    folder.mkdir(parents=True)
    (folder / "source.txt").write_text("synthetic")
    with store.db() as c:
        c.execute("INSERT INTO pending_cleanup VALUES('half-written',0)")
    store.init()
    assert not folder.exists()


class Recording:
    def __init__(self, content):
        self.token = "synthetic"
        self.http = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=content)))

    def pages(self, path, params=None):
        yield {"id": "r1", "meetingId": "m1", "recordingContentUrl": "https://graph.microsoft.com/v1.0/rec"}

    url = graph.Graph.url


def test_graph_recording_is_streamed_under_the_cap(monkeypatch):
    monkeypatch.setenv("CORTEX_MAX_UPLOAD_MB", "1")
    graph.sync_recordings(Recording(b"x" * (2 * MB)), "u", "s", "e")
    assert stored_files() == [] and count() == 0
    graph.sync_recordings(Recording(b"recording"), "u", "s", "e")
    graph.sync_recordings(Recording(b"recording"), "u", "s", "e")
    assert count() == 1
    assert [p.read_bytes() for p in (store.root() / "communications").rglob("source.mp4")] == [b"recording"]
    assert list((store.root() / "incoming").iterdir()) == []


def test_audio_job_without_speech_packages_fails_readably(client, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "faster_whisper", None)
    speech.model.cache_clear()
    cid = upload(client, b"audio").json()["id"]
    assert worker.process_one()
    assert "Speech recognition is not installed" in store.get(cid)["error"]
