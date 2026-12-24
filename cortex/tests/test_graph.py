"""Graph requests and the preflight, against a stand-in that answers in the shapes Microsoft documents."""

import httpx
import pytest

from cortex import graph, speech, store

TENANT = "22222222-2222-2222-2222-222222222222"
CLIENT = "33333333-3333-3333-3333-333333333333"
USER = "11111111-1111-1111-1111-111111111111"
SECRET = "stand-in~secret.value"
TOKEN = "stand-in-access-token"
PRIVATE = "Private words nobody may see"
BASE = "https://graph.microsoft.com/v1.0"
ATTRIBUTED_BODY = f"WEBVTT\n\n00:00:16.246 --> 00:00:17.726\n<v User Name>{PRIVATE}</v>\n"
UNATTRIBUTED_BODY = (
    f"00:00:01.500 --> 00:00:04.000 \n\n{PRIVATE}. \n\n00:00:04.000 --> 00:00:07.200 \n\nGlad to be here. \n"
)


def forbidden(inner=None, message="Forbidden"):
    error = {"code": "Forbidden", "message": f"{message} {PRIVATE}"}
    if inner:
        error["innerError"] = {"code": inner}
    return httpx.Response(403, json={"error": error})


class Tenant:
    """A stand-in tenant. Set an attribute to change how it answers."""

    def __init__(self):
        self.token = httpx.Response(200, json={"access_token": TOKEN})
        self.answers = {}  # part of a path -> response, tried before the defaults
        self.attribution = True
        self.items = True
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.host == "login.microsoftonline.com":
            return self.token
        path = request.url.path
        for part, response in self.answers.items():
            if part in path:
                return response
        if path.endswith("/content") and "/recordings/" in path:
            return httpx.Response(200, content=PRIVATE.encode(), headers={"Content-Type": "video/mp4"})
        if path.endswith("/content"):
            if request.headers["Accept"] == graph.UNATTRIBUTED:
                return httpx.Response(200, text=UNATTRIBUTED_BODY)
            return (
                httpx.Response(200, text=ATTRIBUTED_BODY)
                if self.attribution
                else forbidden("SpeakerAttributionNotAllowed")
            )
        if "getAll" in path:
            kind = "recordings" if "getAllRecordings" in path else "transcripts"
            parent = {"callId": "call1", "meetingId": None} if "adhocCalls" in path else {"meetingId": "meet1"}
            item = dict(parent, id="art1", createdDateTime="2026-12-24T12:00:00Z")
            item["recordingContentUrl" if kind == "recordings" else "transcriptContentUrl"] = (
                f"{BASE}/users/{USER}/onlineMeetings/meet1/{kind}/art1/content"
            )
            return httpx.Response(200, json={"value": [item] if self.items else []})
        if path.endswith(("/messages", "/callRecords")):
            return httpx.Response(200, json={"value": [{"id": "x", "subject": PRIVATE}] if self.items else []})
        return httpx.Response(200, json={"subject": PRIVATE, "participants": {"organizer": {"upn": PRIVATE}}})


@pytest.fixture
def settings(monkeypatch):
    for name, value in (("TENANT_ID", TENANT), ("CLIENT_ID", CLIENT), ("CLIENT_SECRET", SECRET)):
        monkeypatch.setenv("GRAPH_" + name, value)
    monkeypatch.setenv("GRAPH_APPROVED_USER_IDS", USER)
    monkeypatch.setattr(graph.time, "sleep", lambda s: None)
    return monkeypatch


def everything_on(monkeypatch):
    for name in ("MEETING_DETAILS", "RECORDINGS", "CALL_RECORDS", "ADHOC", "EMAIL"):
        monkeypatch.setenv("GRAPH_" + name, "true")
    monkeypatch.setenv("GRAPH_APPROVED_MAILBOX_IDS", USER)


def run_check(tenant):
    lines = []
    status = graph.check(httpx.MockTransport(tenant), lines.append)
    text = "\n".join(lines)
    for private in (SECRET, TOKEN, PRIVATE, "User Name", "stand-in"):
        assert private not in text
    return status, text


def stored():
    with store.db() as c:
        return [c.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("communications", "calls", "sync_runs")]


def test_check_tries_every_enabled_feature_and_stores_nothing(settings):
    everything_on(settings)
    tenant = Tenant()
    status, text = run_check(tenant)
    assert status == 0, text
    for feature in graph.NEEDS:
        assert f"user {USER}: {feature}: works" in text
    assert "syncing: still off" in text
    assert stored() == [0, 0, 0]
    assert {r.method for r in tenant.requests[1:]} == {"GET"}
    paths = [r.url.path for r in tenant.requests]
    # The documented forms: quotes around the organizer's id for meetings, none around the id for ad hoc calls.
    assert any(f"getAllTranscripts(userId={USER},startDateTime=" in p for p in paths)
    assert any(f"getAllTranscripts(meetingOrganizerUserId='{USER}',startDateTime=" in p for p in paths)


def test_check_says_what_is_turned_off(settings):
    status, text = run_check(Tenant())
    assert status == 0
    assert "meeting transcripts: works" in text
    for name in ("GRAPH_MEETING_DETAILS", "GRAPH_RECORDINGS", "GRAPH_CALL_RECORDS", "GRAPH_ADHOC", "GRAPH_EMAIL"):
        assert f"turned off ({name})" in text


def test_check_with_nothing_to_download(settings):
    everything_on(settings)
    tenant = Tenant()
    tenant.items = False
    status, text = run_check(tenant)
    assert status == 0
    assert "downloading was not tested" in text
    assert "meeting details: not tested" in text


@pytest.mark.parametrize(
    "response,expected",
    [
        (forbidden("GraphAccessToTranscriptsDisabled"), "turned off in the Teams admin center"),
        (forbidden(message="No application access policy found for this app."), "no Teams application access policy"),
        (forbidden(), "most likely missing: OnlineMeetingTranscript.Read.All"),
    ],
)
def test_check_explains_a_refusal(settings, response, expected):
    tenant = Tenant()
    tenant.answers = {"getAllTranscripts": response}
    status, text = run_check(tenant)
    assert status == 1
    assert "meeting transcripts: not permitted (HTTP 403 Forbidden" in text
    assert expected in text


def test_check_reports_failures_that_are_not_about_permission(settings):
    everything_on(settings)
    tenant = Tenant()
    tenant.answers = {
        "/recordings/art1/content": httpx.Response(302, headers={"Location": "https://elsewhere.invalid/x"}),
        "callRecords": httpx.Response(429, json={"error": {"code": "TooManyRequests"}}, headers={"Retry-After": "1"}),
    }
    status, text = run_check(tenant)
    assert status == 1
    assert "recordings: failed (HTTP 302): the download redirects" in text
    assert "call records: failed (HTTP 429 TooManyRequests)" in text
    assert "mail: works" in text  # one failure does not stop the others


def test_check_names_an_expired_secret(settings):
    tenant = Tenant()
    tenant.token = httpx.Response(
        401, json={"error": "invalid_client", "error_description": f"AADSTS7000222: expired. {SECRET} {PRIVATE}"}
    )
    status, text = run_check(tenant)
    assert status == 1
    assert "sign-in: failed (HTTP 401 invalid_client AADSTS7000222)" in text


def test_check_works_without_speaker_names(settings):
    tenant = Tenant()
    tenant.attribution = False
    status, text = run_check(tenant)
    assert status == 0
    assert "meeting transcripts: works, without speaker names" in text


def test_check_names_bad_settings_without_their_values(settings):
    settings.setenv("GRAPH_TENANT_ID", "")
    settings.setenv("GRAPH_CLIENT_SECRET", CLIENT)
    settings.setenv("GRAPH_APPROVED_USER_IDS", f"{USER},someone@example.invalid")
    settings.setenv("GRAPH_RECORDINGS", "yes")
    settings.setenv("GRAPH_LOOKBACK_DAYS", "a week")
    tenant = Tenant()
    status, text = run_check(tenant)
    assert status == 1 and not tenant.requests
    for expected in (
        "GRAPH_TENANT_ID is missing",
        "copy the secret's Value",
        "GRAPH_APPROVED_USER_IDS: entry 2 is not a user object ID",
        "GRAPH_RECORDINGS must be true or false",
        "GRAPH_LOOKBACK_DAYS must be a whole number",
    ):
        assert expected in text
    assert "someone@example.invalid" not in text and CLIENT not in text


def test_check_wants_mailboxes_from_the_approved_users(settings):
    settings.setenv("GRAPH_EMAIL", "true")
    assert "GRAPH_APPROVED_MAILBOX_IDS is empty" in run_check(Tenant())[1]
    settings.setenv("GRAPH_APPROVED_MAILBOX_IDS", CLIENT)
    assert "not in GRAPH_APPROVED_USER_IDS" in run_check(Tenant())[1]


def sync(tenant):
    g = graph.Graph(httpx.MockTransport(tenant))
    graph.sync_artifacts(g, USER, "2026-12-17T00:00:00Z", "2026-12-24T00:00:00Z")
    with store.db() as c:
        return c.execute("SELECT detail FROM sync_runs ORDER BY id DESC").fetchone()[0]


def test_transcript_without_speaker_attribution_is_imported(settings):
    tenant = Tenant()
    tenant.attribution = False
    assert sync(tenant) == "1 imported; 0 errors; 1 without speaker names (speaker attribution is off in the tenant)"
    original = store.get(store.search()[0]["id"])["original"]
    assert original == UNATTRIBUTED_BODY  # kept as received
    cues = speech.parse(original)
    assert [(c["start"], c["end"], c["speaker"], c["text"]) for c in cues] == [
        (1.5, 4.0, "Unknown", f"{PRIVATE}."),
        (4.0, 7.2, "Unknown", "Glad to be here."),
    ]


def test_transcripts_turned_off_in_the_tenant_is_logged_by_code(settings):
    tenant = Tenant()
    tenant.answers = {"/content": forbidden("GraphAccessToTranscriptsDisabled")}
    sync(tenant)
    with store.db() as c:
        details = [r[0] for r in c.execute("SELECT detail FROM sync_runs")]
    assert "HTTP 403 Forbidden GraphAccessToTranscriptsDisabled" in details
    assert not any(PRIVATE in d for d in details)


def test_a_participant_without_a_user_identity(settings):
    settings.setenv("GRAPH_MEETING_DETAILS", "true")
    tenant = Tenant()
    meeting = {"subject": "Weekly", "participants": {"organizer": {"upn": None, "identity": {"user": None}}}}
    tenant.answers = {
        "/content": httpx.Response(200, text=ATTRIBUTED_BODY),  # first: its path names the meeting too
        "/onlineMeetings/meet1": httpx.Response(200, json=meeting),
    }
    assert sync(tenant) == "1 imported; 0 errors"
    with store.db() as c:
        assert not c.execute("SELECT 1 FROM sync_runs WHERE status='metadata_error'").fetchone()


def test_a_disabled_service_waits_and_does_not_exit(monkeypatch, capsys):
    class Waited(Exception):
        pass

    def sleep(seconds):
        raise Waited

    monkeypatch.setattr(graph.time, "sleep", sleep)
    graph.main(["--once"])  # returns
    with pytest.raises(Waited):
        graph.main([])
    assert "Graph disabled" in capsys.readouterr().out


def test_once_prints_what_happened(settings, capsys):
    for name in ("GRAPH_ENABLED", "GRAPH_AUTHORIZED_POLICY"):
        settings.setenv(name, "true")
    real = graph.Graph
    settings.setattr(graph, "Graph", lambda: real(httpx.MockTransport(Tenant())))
    graph.main(["--once"])
    out = capsys.readouterr().out
    assert "meetings: ok: 1 imported; 0 errors" in out and PRIVATE not in out


def test_once_says_why_nothing_is_synced_without_approval(settings, capsys):
    settings.setenv("GRAPH_ENABLED", "true")
    graph.main(["--once"])
    assert "graph: error: Graph disabled; administrator must confirm" in capsys.readouterr().out
