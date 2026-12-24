"""Opt-in Microsoft Graph polling. Does not join or initiate recording."""

import os
import re
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import quote, urlsplit

import httpx

from . import speech, store

BASE = "https://graph.microsoft.com/v1.0"
# What a transcript is asked for as when the tenant does not allow speaker names.
UNATTRIBUTED = "application/vnd.microsoft.graph.transcript+text"
CODE = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,79}")


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def flag(name):
    return os.getenv(name, "false").lower() == "true"


def guid(s):
    return str(uuid.UUID(s))


def approved():
    return sorted({guid(s.strip()) for s in os.getenv("GRAPH_APPROVED_USER_IDS", "").split(",") if s.strip()})


def approved_mailboxes():
    return {guid(x.strip()) for x in os.getenv("GRAPH_APPROVED_MAILBOX_IDS", "").split(",") if x.strip()}


def window():
    """The start and end of the lookback period, as Graph writes times."""
    end = datetime.now(UTC)
    days = min(29, max(1, int(os.getenv("GRAPH_LOOKBACK_DAYS", "7"))))
    return iso(end - timedelta(days=days)), iso(end)


def transcripts_path(user, start, end, adhoc=False):
    if adhoc:  # the documented form has no quotes around the user id
        return f"/users/{user}/adhocCalls/getAllTranscripts(userId={user},startDateTime={start},endDateTime={end})"
    return f"/users/{user}/onlineMeetings/getAllTranscripts(meetingOrganizerUserId='{user}',startDateTime={start},endDateTime={end})"


def recordings_path(user, start, end):
    return f"/users/{user}/onlineMeetings/getAllRecordings(meetingOrganizerUserId='{user}',startDateTime={start},endDateTime={end})"


def calls_filter(user, start, end):
    return f"participants_v2/any(p:p/id eq '{user}') and startDateTime ge {start} and startDateTime lt {end}"


class Graph:
    def __init__(self, transport=None):
        tenant = guid(os.environ["GRAPH_TENANT_ID"])
        client = guid(os.environ["GRAPH_CLIENT_ID"])
        self.http = httpx.Client(timeout=90, follow_redirects=False, transport=transport)
        r = self.http.post(
            f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
            data={
                "client_id": client,
                "client_secret": os.environ["GRAPH_CLIENT_SECRET"],
                "scope": "https://graph.microsoft.com/.default",
                "grant_type": "client_credentials",
            },
        )
        r.raise_for_status()
        self.token = r.json()["access_token"]

    def close(self):
        self.http.close()

    def url(self, path):
        u = BASE + path if path.startswith("/") else path
        p = urlsplit(u)
        if p.scheme != "https" or p.netloc != "graph.microsoft.com" or not p.path.startswith("/v1.0/"):
            raise ValueError("Untrusted Graph URL")
        return u

    def get(self, path, params=None, accept="application/json"):
        u = self.url(path)
        for i in range(4):
            r = self.http.get(u, params=params, headers={"Authorization": "Bearer " + self.token, "Accept": accept})
            if r.status_code not in (429, 503, 504):
                break
            if i < 3:
                try:
                    delay = int(r.headers.get("Retry-After", "2"))
                except ValueError:
                    delay = 2
                time.sleep(min(60, max(1, delay)))
        r.raise_for_status()
        return r

    def pages(self, path, params=None):
        seen = set()
        while path:
            if path in seen or len(seen) >= 1000:
                raise ValueError("Graph pagination loop or cap")
            seen.add(path)
            result = self.get(path, params).json()
            yield from result.get("value", [])
            path = result.get("@odata.nextLink")
            params = None


def log(scope, status, detail):
    with store.db() as c:
        c.execute("INSERT INTO sync_runs(at,scope,status,detail) VALUES(?,?,?,?)", (store.now(), scope, status, detail))


def error_codes(response):
    """Graph's or Entra's error identifiers. Never the message, which can quote names or content."""
    try:
        body = response.json()
        error = body["error"]
        if isinstance(error, str):  # the sign-in endpoint
            found = re.search(r"AADSTS\d+", str(body.get("error_description")))
            codes = [error, found.group() if found else None]
        else:
            codes = [error.get("code"), (error.get("innerError") or {}).get("code")]
    except Exception:  # noqa: BLE001 - no body, or not the documented shape
        return []
    return [c for c in dict.fromkeys(codes) if isinstance(c, str) and CODE.fullmatch(c)]


def safe_error(e):
    if isinstance(e, httpx.HTTPStatusError):
        return " ".join([f"HTTP {e.response.status_code}", *error_codes(e.response)])
    return type(e).__name__


def existing(source, ext):
    """True if already imported, or deleted here and so not to be imported again."""
    return store.known(source, ext)


def transcript(g, url):
    """The transcript, and whether it names the speakers."""
    try:
        return g.get(url, accept="text/vtt"), True
    except httpx.HTTPStatusError as e:
        if "SpeakerAttributionNotAllowed" not in error_codes(e.response):
            raise
    # The tenant allows the text only without speaker names, and Graph documents this second request for it.
    return g.get(url, accept=UNATTRIBUTED), False


def sync_artifacts(g, user, start, end, adhoc=False):
    scope = "adhoc" if adhoc else "meetings"
    source = "graph_adhoc_transcript" if adhoc else "graph_meeting_transcript"
    path = transcripts_path(user, start, end, adhoc)
    count = 0
    errors = 0
    unnamed = 0
    for t in g.pages(path):
        try:
            ext = t["id"]
            parent = t.get("callId") if adhoc else t.get("meetingId")
            ext = f"{parent}:{ext}"
            if existing(source, ext):
                continue
            title = "Teams ad hoc call" if adhoc else "Teams meeting"
            people = []
            if parent and not adhoc and flag("GRAPH_MEETING_DETAILS"):
                try:
                    m = g.get(f"/users/{user}/onlineMeetings/{quote(parent, safe='')}").json()
                    title = m.get("subject") or title
                    attendees = m.get("participants") or {}
                    roster = [attendees.get("organizer") or {}] + (attendees.get("attendees") or [])
                    # Invitation roster only; not evidence of actual participation.
                    people = [
                        str(p.get("upn") or ((p.get("identity") or {}).get("user") or {}).get("displayName") or "")
                        for p in roster
                    ]
                    people = [p for p in people if p]
                except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
                    log(scope, "metadata_error", safe_error(e))
            response, named = transcript(g, t["transcriptContentUrl"])
            if len(response.content) > 10 * 1024 * 1024:
                raise ValueError("Transcript size cap")
            text = response.content.decode("utf-8-sig")
            # Without speaker names the documented body starts at the first time, with no WEBVTT line.
            if not (text.lstrip().startswith("WEBVTT") or (not named and speech.CUE.match(text.lstrip()))):
                raise ValueError("Unexpected transcript format")
            cid, created = store.ingest(
                source=source,
                external_id=ext,
                title=title,
                kind=scope,
                consent="native_policy",
                participants=people,
                occurred=t.get("createdDateTime"),
                original=text,
                actor="graph",
            )
            if cid is None:  # deleted while downloading
                continue
            count += int(created)
            unnamed += int(created and not named)
            # Preserve provider artifact identifiers, not raw Graph payloads or join URLs.
            with store.db() as c:
                c.execute(
                    "INSERT OR REPLACE INTO artifacts(communication_id,provider_parent,provider_artifact,organizer) VALUES(?,?,?,?)",
                    (cid, parent, t["id"], user),
                )
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            errors += 1
            log(scope, "artifact_error", safe_error(e))
    detail = f"{count} imported; {errors} errors"
    if unnamed:
        detail += f"; {unnamed} without speaker names (speaker attribution is off in the tenant)"
    log(scope, "partial" if errors else "ok", detail)


def sync_recordings(g, user, start, end):
    path = recordings_path(user, start, end)
    count = 0
    errors = 0
    for t in g.pages(path):
        try:
            parent = t.get("meetingId")
            ext = f"{parent}:{t['id']}"
            if existing("graph_meeting_recording", ext):
                continue
            url = g.url(t["recordingContentUrl"])
            with g.http.stream("GET", url, headers={"Authorization": "Bearer " + g.token}, timeout=120) as r:
                if not r.is_success:
                    r.read()  # so that the error code can be logged
                    r.raise_for_status()
                staged = store.stage(r.iter_bytes(), store.upload_limit())
            cid, new = store.ingest(
                source="graph_meeting_recording",
                external_id=ext,
                title="Teams recording (ASR)",
                kind="meetings",
                consent="native_policy",
                occurred=t.get("createdDateTime"),
                media_path=staged,
                extension=".mp4",
                actor="graph",
            )
            if cid is None:
                continue
            with store.db() as c:
                c.execute(
                    "INSERT OR REPLACE INTO artifacts(communication_id,provider_parent,provider_artifact,organizer) VALUES(?,?,?,?)",
                    (cid, parent, t["id"], user),
                )
            count += int(new)
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            errors += 1
            log("recordings", "artifact_error", safe_error(e))
    log("recordings", "partial" if errors else "ok", f"{count} imported; {errors} errors")


def sync_calls(g, user, start, end):
    # The server-side participant filter limits ingestion to the approved cohort.
    filt = calls_filter(user, start, end)
    count = 0
    for r in g.pages("/communications/callRecords", {"$filter": filt}):
        with store.db() as c:
            c.execute(
                """INSERT INTO calls(id,started,ended,kind,metadata) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET started=excluded.started,ended=excluded.ended,kind=excluded.kind""",
                (
                    r["id"],
                    r.get("startDateTime"),
                    r.get("endDateTime"),
                    r.get("type"),
                    store.dump({"modalities": r.get("modalities", [])}),
                ),
            )
        count += 1
    log("call_records", "ok", f"{count} observed for approved user (not unique total)")


def sync_mail(g, user, start):
    # Opt-in dedicated business mailboxes only. No attachments or personal mailbox discovery.
    count = 0
    errors = 0
    for m in g.pages(
        f"/users/{user}/messages",
        {
            "$filter": f"lastModifiedDateTime ge {start}",
            "$select": "id,subject,body,from,toRecipients,ccRecipients,sentDateTime,receivedDateTime,internetMessageId",
        },
    ):
        try:
            ext = m.get("internetMessageId") or f"{user}:{m['id']}"
            if existing("graph_mail", ext):
                continue
            body = m.get("body") or {}
            text = body.get("content", "")
            if body.get("contentType", "").lower() == "html":
                from html.parser import HTMLParser

                class Plain(HTMLParser):
                    def __init__(self):
                        super().__init__()
                        self.parts = []
                        self.skip = 0

                    def handle_starttag(self, t, a):
                        if t in ("script", "style"):
                            self.skip += 1
                        if t in ("br", "p", "div"):
                            self.parts.append("\n")

                    def handle_endtag(self, t):
                        if t in ("script", "style"):
                            self.skip = max(0, self.skip - 1)

                    def handle_data(self, d):
                        if not self.skip:
                            self.parts.append(d)

                p = Plain()
                p.feed(text)
                text = "".join(p.parts)
            if not text.strip():
                continue
            if len(text) > 2_000_000:
                raise ValueError("Mail body too large")
            people = [
                (x.get("emailAddress") or {}).get("address", "")
                for x in ([m.get("from") or {}] + m.get("toRecipients", []) + m.get("ccRecipients", []))
            ]
            _, new = store.ingest(
                source="graph_mail",
                external_id=ext,
                title=m.get("subject") or "(No subject)",
                kind="email",
                consent="native_policy",
                participants=[p for p in people if p],
                occurred=m.get("sentDateTime") or m.get("receivedDateTime"),
                original=text,
                actor="graph",
            )
            count += int(new)
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            errors += 1
            log("mail", "artifact_error", safe_error(e))
    log("mail", "partial" if errors else "ok", f"{count} imported; {errors} errors")


def run_once(g=None):
    if not flag("GRAPH_ENABLED") or not flag("GRAPH_AUTHORIZED_POLICY"):
        raise RuntimeError("Graph disabled; administrator must confirm approved scope and recording/processing policy")
    users = approved()
    if not users:
        raise RuntimeError("No approved Graph users")
    start, end = window()
    own = g is None
    g = g or Graph()
    try:
        for user in users:
            actions = [("meetings", partial(sync_artifacts, g, user, start, end))]
            if flag("GRAPH_RECORDINGS"):
                actions.append(("recordings", partial(sync_recordings, g, user, start, end)))
            if flag("GRAPH_CALL_RECORDS"):
                actions.append(("call_records", partial(sync_calls, g, user, start, end)))
            if flag("GRAPH_ADHOC"):
                actions.append(("adhoc", partial(sync_artifacts, g, user, start, end, True)))
            if flag("GRAPH_EMAIL") and user in approved_mailboxes():
                actions.append(("mail", partial(sync_mail, g, user, start)))
            for scope, action in actions:
                try:
                    action()
                except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
                    log(scope, "error", safe_error(e))
    finally:
        if own:
            g.close()


# The preflight: python -m cortex.graph --check

# What each feature needs in Entra or the tenant, named when Graph refuses.
NEEDS = {
    "meeting transcripts": "OnlineMeetingTranscript.Read.All with admin consent, or the Teams application access policy",
    "meeting details": "OnlineMeetings.Read.All with admin consent, or the Teams application access policy",
    "recordings": "OnlineMeetingRecording.Read.All with admin consent, or the Teams application access policy",
    "call records": "CallRecords.Read.All with admin consent",
    "ad hoc call transcripts": "CallTranscripts.Read.All with admin consent",
    "mail": "Mail.Read, granted to this app for this mailbox in Exchange",
}
FLAGS = ("GRAPH_ENABLED", "GRAPH_AUTHORIZED_POLICY", "GRAPH_MEETING_DETAILS", "GRAPH_RECORDINGS")
FLAGS += ("GRAPH_CALL_RECORDS", "GRAPH_ADHOC", "GRAPH_EMAIL")


def is_guid(value):
    try:
        guid(value)
    except ValueError:
        return False
    return True


def settings_problems():
    """What is missing or malformed, by name. Values are not repeated: one could be a secret or an address."""
    problems = []
    for name in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID"):
        value = os.getenv(name, "").strip()
        if not is_guid(value):
            problems.append(f"{name} is {'not a GUID' if value else 'missing'}")
    secret = os.getenv("GRAPH_CLIENT_SECRET", "")
    if not secret:
        problems.append("GRAPH_CLIENT_SECRET is missing")
    elif secret != secret.strip() or is_guid(secret):
        problems.append("GRAPH_CLIENT_SECRET has spaces around it or is the secret's ID; copy the secret's Value")
    for name in ("GRAPH_APPROVED_USER_IDS", "GRAPH_APPROVED_MAILBOX_IDS"):
        for i, item in enumerate((x.strip() for x in os.getenv(name, "").split(",") if x.strip()), 1):
            if not is_guid(item):
                problems.append(f"{name}: entry {i} is not a user object ID (a GUID, not an email address)")
    if not os.getenv("GRAPH_APPROVED_USER_IDS", "").strip(" ,"):
        problems.append("GRAPH_APPROVED_USER_IDS is missing")
    for name in FLAGS:
        if os.getenv(name, "").lower() not in ("", "true", "false"):
            problems.append(f"{name} must be true or false")
    for name in ("GRAPH_LOOKBACK_DAYS", "GRAPH_POLL_SECONDS"):
        if name in os.environ and not os.environ[name].strip().isdigit():
            problems.append(f"{name} must be a whole number")
    if not problems:
        users, mailboxes = set(approved()), approved_mailboxes()
        if mailboxes - users:
            problems.append("GRAPH_APPROVED_MAILBOX_IDS has an ID that is not in GRAPH_APPROVED_USER_IDS")
        if flag("GRAPH_EMAIL") and not mailboxes:
            problems.append("GRAPH_EMAIL is true but GRAPH_APPROVED_MAILBOX_IDS is empty")
    return problems


def refusal(feature, e):
    """One line for a request that did not work."""
    what = safe_error(e)
    if not isinstance(e, httpx.HTTPStatusError):
        return f"failed ({what})"
    status = e.response.status_code
    if 300 <= status < 400:
        return f"failed ({what}): the download redirects elsewhere, which Cortex does not follow"
    if status not in (401, 403):
        return f"failed ({what})"
    if "GraphAccessToTranscriptsDisabled" in error_codes(e.response):
        missing = "Graph access to transcripts is turned off in the Teams admin center"
    elif "application access policy" in e.response.text.lower():
        missing = "no Teams application access policy covers this user"
    else:
        missing = "most likely missing: " + NEEDS[feature]
    return f"not permitted ({what}): {missing}"


def first(g, path, params=None):
    return (g.get(path, params).json().get("value") or [None])[0]


def try_download(g, url, accept):
    """Ask for a file and look at the answer's status only; the content is not read."""
    headers = {"Authorization": "Bearer " + g.token, "Accept": accept}
    with g.http.stream("GET", g.url(url), headers=headers) as r:
        if not r.is_success:
            r.read()
            r.raise_for_status()


def check_user(g, user, start, end, report):
    """One smallest request per enabled feature for one approved user."""
    nothing = "works (listing is allowed; there is nothing in the lookback period, so downloading was not tested)"
    meeting = None

    def transcripts(adhoc):
        nonlocal meeting
        # $top is documented for the meeting list, not for the ad hoc one.
        item = first(g, transcripts_path(user, start, end, adhoc), None if adhoc else {"$top": 1})
        if not item:
            return nothing
        if not adhoc:
            meeting = item.get("meetingId")
        try:
            try_download(g, item["transcriptContentUrl"], "text/vtt")
        except httpx.HTTPStatusError as e:
            if "SpeakerAttributionNotAllowed" not in error_codes(e.response):
                raise
            try_download(g, item["transcriptContentUrl"], UNATTRIBUTED)
            return "works, without speaker names (speaker attribution is off in the Teams admin center)"
        return "works"

    def details():
        if not meeting:
            return "not tested (needs a meeting with a transcript in the lookback period)"
        g.get(f"/users/{user}/onlineMeetings/{quote(meeting, safe='')}")
        return "works"

    def recordings():
        item = first(g, recordings_path(user, start, end), {"$top": 1})
        if not item:
            return nothing
        try_download(g, item["recordingContentUrl"], "*/*")
        return "works"

    def calls():
        found = first(g, "/communications/callRecords", {"$filter": calls_filter(user, start, end)})
        return "works" if found else "works (no call records in the lookback period)"

    def mail():
        params = {"$filter": f"lastModifiedDateTime ge {start}", "$select": "id", "$top": 1}
        first(g, f"/users/{user}/messages", params)
        return "works"

    mail_off = None
    if not flag("GRAPH_EMAIL"):
        mail_off = "turned off (GRAPH_EMAIL)"
    elif user not in approved_mailboxes():
        mail_off = "turned off (not in GRAPH_APPROVED_MAILBOX_IDS)"
    features = [
        ("meeting transcripts", None, partial(transcripts, False)),
        ("meeting details", "GRAPH_MEETING_DETAILS", details),
        ("recordings", "GRAPH_RECORDINGS", recordings),
        ("call records", "GRAPH_CALL_RECORDS", calls),
        ("ad hoc call transcripts", "GRAPH_ADHOC", partial(transcripts, True)),
        ("mail", "GRAPH_EMAIL", mail),
    ]
    ok = True
    for feature, switch, probe in features:
        if feature == "mail" and mail_off:
            result = mail_off
        elif switch and not flag(switch):
            result = f"turned off ({switch})"
        else:
            try:
                result = probe()
            except Exception as e:  # noqa: BLE001 - reported; the other checks carry on
                result = refusal(feature, e)
                ok = False
        report(f"user {user}: {feature}: {result}")
    return ok


def check(transport=None, report=print):
    """Read-only preflight: imports and stores nothing, and prints no token, title, name or content.

    It works while syncing is off, so that access can be tested before syncing is allowed. Returns the exit status.
    """
    problems = settings_problems()
    ok = not problems
    for problem in problems:
        report("settings: " + problem)
    if ok:
        report("settings: works")
        try:
            g = Graph(transport)
        except Exception as e:  # noqa: BLE001 - reported
            report(f"sign-in: failed ({safe_error(e)}): check the tenant ID, client ID and client secret")
            ok = False
        else:
            report("sign-in: works")
            try:
                start, end = window()
                for user in approved():
                    ok = check_user(g, user, start, end, report) and ok
            finally:
                g.close()
    if flag("GRAPH_ENABLED") and flag("GRAPH_AUTHORIZED_POLICY"):
        report("syncing: on")
    else:
        report("syncing: still off (GRAPH_ENABLED and GRAPH_AUTHORIZED_POLICY are not both true)")
    return 0 if ok else 1


def last_run():
    with store.db() as c:
        return c.execute("SELECT coalesce(max(id),0) FROM sync_runs").fetchone()[0]


def main(argv=None):
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true", help="sync once, print the outcome and stop")
    p.add_argument("--check", action="store_true", help="test settings and access; import and store nothing")
    args = p.parse_args(argv)
    if args.check:
        sys.exit(check())
    store.init()
    if not flag("GRAPH_ENABLED"):
        print("Graph disabled", flush=True)
        # A service that stops is started again at once, so stay up and do nothing.
        while not args.once:
            time.sleep(3600)
        return
    while True:
        before = last_run()
        try:
            run_once()
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            # A RuntimeError here is one of run_once's own messages, which name the setting at fault.
            why = str(e) if type(e) is RuntimeError else safe_error(e)
            log("graph", "error", why)
            print("Graph sync failed:", why, flush=True)
        if args.once:
            with store.db() as c:
                for row in c.execute("SELECT scope,status,detail FROM sync_runs WHERE id>? ORDER BY id", (before,)):
                    print(f"{row['scope']}: {row['status']}: {row['detail']}")
            return
        time.sleep(max(60, int(os.getenv("GRAPH_POLL_SECONDS", "900"))))


if __name__ == "__main__":
    main()
