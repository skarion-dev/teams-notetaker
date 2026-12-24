"""Opt-in Microsoft Graph polling. Does not join or initiate recording."""

import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial
from urllib.parse import quote, urlsplit

import httpx

from . import store

BASE = "https://graph.microsoft.com/v1.0"


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def flag(name):
    return os.getenv(name, "false").lower() == "true"


def guid(s):
    return str(uuid.UUID(s))


def approved():
    return sorted({guid(s.strip()) for s in os.getenv("GRAPH_APPROVED_USER_IDS", "").split(",") if s.strip()})


class Graph:
    def __init__(self):
        tenant = guid(os.environ["GRAPH_TENANT_ID"])
        client = guid(os.environ["GRAPH_CLIENT_ID"])
        self.http = httpx.Client(timeout=90, follow_redirects=False)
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


def safe_error(e):
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return type(e).__name__


def existing(source, ext):
    """True if already imported, or deleted here and so not to be imported again."""
    return store.known(source, ext)


def sync_artifacts(g, user, start, end, adhoc=False):
    scope = "adhoc" if adhoc else "meetings"
    source = "graph_adhoc_transcript" if adhoc else "graph_meeting_transcript"
    path = (
        f"/users/{user}/adhocCalls/getAllTranscripts(userId='{user}',startDateTime={start},endDateTime={end})"
        if adhoc
        else f"/users/{user}/onlineMeetings/getAllTranscripts(meetingOrganizerUserId='{user}',startDateTime={start},endDateTime={end})"
    )
    count = 0
    errors = 0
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
                        str(p.get("upn") or (p.get("identity") or {}).get("user", {}).get("displayName") or "")
                        for p in roster
                    ]
                    people = [p for p in people if p]
                except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
                    log(scope, "metadata_error", safe_error(e))
            response = g.get(t["transcriptContentUrl"], accept="text/vtt")
            if len(response.content) > 10 * 1024 * 1024:
                raise ValueError("Transcript size cap")
            text = response.content.decode("utf-8-sig")
            if not text.lstrip().startswith("WEBVTT"):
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
            # Preserve provider artifact identifiers, not raw Graph payloads or join URLs.
            with store.db() as c:
                c.execute(
                    "INSERT OR REPLACE INTO artifacts(communication_id,provider_parent,provider_artifact,organizer) VALUES(?,?,?,?)",
                    (cid, parent, t["id"], user),
                )
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            errors += 1
            log(scope, "artifact_error", safe_error(e))
    log(scope, "partial" if errors else "ok", f"{count} imported; {errors} errors")


def sync_recordings(g, user, start, end):
    path = f"/users/{user}/onlineMeetings/getAllRecordings(meetingOrganizerUserId='{user}',startDateTime={start},endDateTime={end})"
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
    filt = f"participants_v2/any(p:p/id eq '{user}') and startDateTime ge {start} and startDateTime lt {end}"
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
    end = datetime.now(UTC)
    start = iso(end - timedelta(days=min(29, max(1, int(os.getenv("GRAPH_LOOKBACK_DAYS", "7"))))))
    end = iso(end)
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
            if flag("GRAPH_EMAIL") and user in [
                guid(x.strip()) for x in os.getenv("GRAPH_APPROVED_MAILBOX_IDS", "").split(",") if x.strip()
            ]:
                actions.append(("mail", partial(sync_mail, g, user, start)))
            for scope, action in actions:
                try:
                    action()
                except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
                    log(scope, "error", safe_error(e))
    finally:
        if own:
            g.close()


def main():
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true")
    args = p.parse_args()
    store.init()
    if not flag("GRAPH_ENABLED"):
        print("Graph disabled")
        return
    while True:
        try:
            run_once()
        except Exception as e:  # noqa: BLE001 - recorded; the sync carries on
            log("graph", "error", safe_error(e))
            print("Graph sync failed:", safe_error(e), flush=True)
        if args.once:
            return
        time.sleep(max(60, int(os.getenv("GRAPH_POLL_SECONDS", "900"))))


if __name__ == "__main__":
    main()
