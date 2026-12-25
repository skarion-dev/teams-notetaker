"""Save every finished call to SharePoint, once, and link it from a folder for each candidate it is about.

The transcript and the recording (made by deploy/bilingual.py) go to Calls/<year>/<call> in one SharePoint site.
Candidates/<name> gets a small link file to that folder, so the original is never moved or copied.
It is on while settings.json exists. A recording is deleted here only once SharePoint has all of it.

The app needs write access to that one site. Nothing logged or sent as an alert names a person or a meeting.
Standard library only.
"""
import contextlib
import http.client
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from org_meetings import GRAPH, ID, LOGIN, Refused, iso

LOOK_EVERY = 60  # seconds between rounds, and the first wait after a failure
LONGEST_GAP = 3600  # between tries when a call keeps failing
EMPTY_LOOKS = 10  # unchanged looks before a call with no text and no recording is given up on
CHUNK = 16 * 320 * 1024  # SharePoint takes pieces in multiples of 320 KiB
LATE_AFTER, LATE_WAITING = 3 * 3600, 27 * 3600  # seconds after its end before an unsaved call is worth an alert
BLIND_AFTER = 3600
DAY = 24 * 3600
FORMATS = ("m4a", "wav")
ILLEGAL = '"*:<>?/\\|'
RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d|\.lock|desktop\.ini|forms)$|.*_vti_")


class NoSignIn(Refused):
    """No token to be had, so every call would fail alike."""


class SiteGone(Refused):
    """The document library itself is not there any more."""


class Dropped(Exception):
    """Turned off, or the call was deleted, while it was being saved."""


class Stop(Exception):
    """What went wrong would hit every call: end the round."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def http_json(method, url, body=None, data=None, token=None, headers=None):
    """One request. A redirect is an error, so that the token never follows one."""
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        with OPENER.open(urllib.request.Request(url, data, headers, method=method), timeout=60) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            error = json.loads(e.read())
            detail = error.get("error")
            message = (detail.get("message") if isinstance(detail, dict)
                       else (error.get("error_description") or "").split("\r\n")[0])
        except (ValueError, AttributeError):
            message = ""
        wait = e.headers.get("Retry-After") or ""
        raise Refused(e.code, message or f"Microsoft answered {e.code}.", int(wait) if wait.isdigit() else 0)
    try:
        return json.loads(raw or b"{}")
    except ValueError:  # a webhook may answer with plain text
        return {}


class Graph:
    """Microsoft Graph as one app, with its token kept until it runs out."""

    def __init__(self, tenant, client, secret):
        self.tenant, self.client, self.secret = tenant, client, secret
        self.access, self.expires, self.worked = None, 0, False

    def token(self):
        if not self.access or time.time() > self.expires - 60:
            form = urlencode({"client_id": self.client, "client_secret": self.secret,
                              "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default"})
            try:
                tokens = http_json("POST", f"{LOGIN}/{self.tenant}/oauth2/v2.0/token", data=form.encode(),
                                   headers={"Content-Type": "application/x-www-form-urlencoded"})
            except Refused as e:
                raise NoSignIn(e.status, str(e), e.wait)
            self.access, self.expires = tokens["access_token"], time.time() + tokens.get("expires_in", 0)
        return self.access

    def call(self, method, path, body=None, data=None, kind=None):
        try:
            answer = http_json(method, GRAPH + path, body, data, self.token(),
                               {"Content-Type": kind} if kind else None)
        except Refused as e:
            if e.status == 401:
                self.access = None
            raise
        self.worked = True
        return answer

    def folder(self, drive, parts):
        """The folder at this path from the drive's root, made if it is not there."""
        path = "/".join(quote(p, safe="") for p in parts)
        here = f"/drives/{drive}/root:/{path}"
        try:
            return self.call("GET", here)
        except Refused as e:
            if e.status != 404:
                raise
        if len(parts) > 1:
            self.folder(drive, parts[:-1])
            into = here.rsplit("/", 1)[0] + ":/children"
        else:
            into = f"/drives/{drive}/root/children"
        try:
            return self.call("POST", into, {"name": parts[-1], "folder": {},
                                            "@microsoft.graph.conflictBehavior": "fail"})
        except Refused as e:
            if e.status == 409:
                return self.call("GET", here)
            if e.status == 404 and len(parts) == 1:
                raise SiteGone(404, "The SharePoint site can no longer be found.")
            raise


def clean(text, cap=80):
    """A name SharePoint accepts, or "" if nothing usable is left."""
    kept = "".join(" " if c in ILLEGAL or (unicodedata.category(c)[0] == "C" and c not in "\u200c\u200d") else c
                   for c in unicodedata.normalize("NFC", text or ""))
    name = " ".join(kept.split()).lstrip("~. ")[:cap].rstrip(". ")
    return "" if RESERVED.match(name) else name


def words(text):
    """" the words of a text ", padded so that "in" finds whole words only. "" if it has none."""
    text = unicodedata.normalize("NFKC", text or "").casefold().replace("\u200c", "").replace("\u200d", "")
    found = "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split()
    return f" {' '.join(found)} " if found else ""


def match(candidates, title, speakers, lines):
    """(sure, maybe): the candidates a call is about, and those a person should be asked about."""
    listed = [(c["name"], [w for w in map(words, [c["name"], *c["others"]]) if w]) for c in candidates]
    title = words(title)
    speakers = [words(re.sub(r"\s*\([^()]*\)\s*$", "", s)) for s in speakers]
    said = [words(x["text"]) for x in lines]
    sure, maybe = [], []
    for i, (name, names) in enumerate(listed):
        others = [w for j, (_, theirs) in enumerate(listed) if j != i for w in theirs]
        is_sure = is_maybe = False
        for w in names:
            full = len(w.split()) > 1
            rest = title
            for longer in sorted((m for m in others if w in m and m != w), key=len, reverse=True):
                rest = rest.replace(longer, " | ")  # "Ann Lee" inside "Mary Ann Lee" is the other one
            if full and (w in rest or w in speakers):
                if w in others:
                    is_maybe = True
                else:
                    is_sure = True
            if any(w in t for t in said) or any(w in t for t in [title, *speakers]):
                is_maybe = True
        first = f" {names[0].split()[0]} " if names else ""
        if first and any(first in t for t in [title, *speakers]):
            is_maybe = True
        if is_sure:
            sure.append(name)
        elif is_maybe:
            maybe.append(name)
    return sure, maybe


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp"
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(temp, path)


def card(text):
    return {"type": "message", "attachments": [{
        "contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None,
        "content": {"type": "AdaptiveCard", "version": "1.2",
                    "body": [{"type": "TextBlock", "text": text, "wrap": True}]}}]}


class Archive:
    def __init__(self, folder, finished, lines, transcript):
        """folder is DATA_DIR/archive.

        finished() lists the meetings that are over as {id, began, ended, title, waiting}, lines(id) gives one's
        text or None, and transcript(lines, minutes_east) gives (file name, contents).
        """
        self.folder, self.finished, self.lines, self.transcript = folder, finished, lines, transcript
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.settings = read_json(self._path("settings.json"), None)
        self.data = {"calls": {}, "titles": {}, "alerted": {}, "forgotten": {}}
        self.data.update(read_json(self._path("calls.json"), {}))
        self.candidates = read_json(self._path("candidates.json"), [])
        self._reset()

    def _reset(self):
        s = self.settings
        self.graph = Graph(s["tenant"], s["client"], s["secret"]) if s else None
        self.seen, self.later = {}, {}  # key -> (text, unchanged looks) and key -> (not before, gap)
        self.problems, self.hold, self.waiting = {}, 0, 0
        self.worked, self.error = time.time(), None

    def _path(self, *parts):
        return os.path.join(self.folder, *parts)

    def _save(self):
        """Only with the lock held."""
        write_json(self._path("calls.json"), self.data)

    def _recordings(self, meeting_id, kinds=FORMATS):
        found = (self._path("audio", f"{meeting_id}.{kind}") for kind in kinds)
        return [path for path in found if os.path.exists(path)]

    def _discard(self, meeting_id, kinds=FORMATS):
        for path in self._recordings(meeting_id, kinds):
            with contextlib.suppress(FileNotFoundError):
                os.remove(path)

    # What the page asks for.

    def connect(self, tenant, client, secret, site, alert, zone, told):
        """Keep the details if the site can be written to and the alert arrives. Returns what is wrong, or None."""
        tenant, client, secret, alert = tenant.strip(), client.strip(), secret.strip(), alert.strip()
        if told is not True:
            return "Confirm first that people in these meetings are told they are recorded."
        if not ID.fullmatch(tenant) or not ID.fullmatch(client):
            return "Each ID looks like 00000000-0000-0000-0000-000000000000. Copy both from the app's Overview."
        if not secret or ID.fullmatch(secret):
            return "Paste the secret's Value, not its Secret ID."
        link = urlsplit(site.strip())
        host, parts = link.hostname or "", [unquote(p) for p in link.path.split("/") if p]
        if (link.scheme != "https" or not host.endswith(".sharepoint.com") or len(parts) < 2
                or parts[0] not in ("sites", "teams") or parts[1] in (".", "..")):
            return "Paste the site's link, like https://yourcompany.sharepoint.com/sites/Recruiting."
        if alert and (urlsplit(alert).scheme != "https" or not urlsplit(alert).hostname):
            return "The alert link starts with https://. Leave it empty for no alerts."
        try:
            ZoneInfo(zone)
        except Exception:
            zone = "UTC"
        graph = Graph(tenant, client, secret)
        try:
            found = graph.call("GET", f"/sites/{host}:/{parts[0]}/{quote(parts[1], safe='')}")
            drive = graph.call("GET", f"/sites/{found['id']}/drive")["id"]
            for name in ("Calls", "Candidates"):
                graph.folder(drive, [name])
        except Refused as e:
            if isinstance(e, NoSignIn):
                return str(e)
            if e.status == 403:
                return "The app has not been given write access to this site."
            return "SharePoint has no site at that link." if e.status == 404 else str(e)
        except (OSError, http.client.HTTPException, KeyError, ValueError):
            return "Could not reach Microsoft. Try again."
        if alert:
            try:
                http_json("POST", alert, card("Test: alerts about saving calls will arrive here."))
            except (Refused, OSError, http.client.HTTPException, ValueError):
                return "The test alert could not be sent. Check the alert link."
        with self.lock:
            since = self.settings["since"] if self.settings else time.time()
            self.settings = {"tenant": tenant, "client": client, "secret": secret,
                             "site": found.get("displayName") or parts[1], "drive": drive,
                             "alert": alert, "zone": zone, "since": since}
            write_json(self._path("settings.json"), self.settings)
            self.data["alerted"] = {}
            self._save()
            self._reset()
        self.wake.set()
        return None

    def disconnect(self):
        with self.lock:
            self.settings = None
            with contextlib.suppress(FileNotFoundError):
                os.remove(self._path("settings.json"))
            folder = self._path("audio")
            for name in os.listdir(folder) if os.path.isdir(folder) else []:
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(folder, name))
            self.data["calls"] = {k: r for k, r in self.data["calls"].items() if r.get("done")}
            self.data["alerted"] = {}
            self._save()
            self._reset()

    def status(self):
        with self.lock:
            lines = [", ".join([c["name"], *c["others"]]) for c in self.candidates]
            silent = sum(1 for r in self.data["calls"].values() if r.get("saved", 0) > time.time() - DAY
                         and not r.get("audio") and not r.get("empty") and not r.get("gone"))
            problems = list(self.problems.values())
            if silent:
                problems.append(f"Calls saved without audio in the last day: {silent}.")
            s = self.settings or {}
            return {"on": bool(s), "site": s.get("site"), "problem": " ".join(problems) if s and problems else None,
                    "waiting": self.waiting, "alerts": bool(s.get("alert")), "candidates": lines}

    def calls(self):
        """What became of each meeting, newest record for each id."""
        out = {}
        with self.lock:
            for r in sorted(self.data["calls"].values(), key=lambda r: r["began"]):
                if not r.get("gone") and not r.get("empty"):
                    out[str(r["id"])] = {"began": r["began"], "url": r.get("url"), "audio": r.get("audio", False),
                                         "filed": sorted(r.get("links", {})), "maybe": list(r.get("maybe", [])),
                                         "saving": bool(self.settings) and (  # links still to change count
                                             not r.get("done") or set(r.get("want", [])) != set(r.get("links", {})))}
        return out

    def decide(self, meeting_id, name, yes):
        """A person's choice about one call and one candidate. Returns what is wrong, or None."""
        name = clean(name)
        if yes and not words(name):
            return "That name cannot be used for a folder."
        with self.lock:
            found = [(r["began"], k) for k, r in self.data["calls"].items()
                     if str(r["id"]) == str(meeting_id) and not r.get("gone") and not r.get("empty")]
            if not found:
                return "That call is not stored."
            key = max(found)[1]
            record = self.data["calls"][key]
            known = next((c["name"] for c in self.candidates if c["name"].casefold() == name.casefold()), None)
            name = known or name
            for field in ("want", "maybe"):
                record[field] = [n for n in record.get(field, []) if n.casefold() != name.casefold()]
            if yes:
                record["want"].append(name)
                if not known:
                    self.candidates = self.candidates + [{"name": name, "others": []}]
                    write_json(self._path("candidates.json"), self.candidates)
            record["reviewed"] = True
            self.later.pop(key, None)
            self._save()
        self.wake.set()
        return None

    def set_candidates(self, text):
        """One candidate per line: "Name, other spelling, ...". Returns what is wrong, or None."""
        found, known = [], set()
        for number, line in enumerate(text.splitlines(), 1):
            names = [n.strip() for n in line.split(",") if n.strip()]
            if not names:
                continue
            name = clean(names[0])
            if not words(name):
                return f"Line {number} has a name that cannot be used for a folder."
            if name.casefold() not in known:
                known.add(name.casefold())
                found.append({"name": name, "others": names[1:]})
        with self.lock:
            self.candidates = found
            write_json(self._path("candidates.json"), found)
            for key, r in self.data["calls"].items():
                if not (r.get("want") or r.get("reviewed") or r.get("empty") or r.get("gone")):
                    r["match"] = True
                    self.later.pop(key, None)
            self._save()
        self.wake.set()
        return None

    def note_title(self, meeting_id, title):
        with self.lock:
            if self.settings and title and self.data["titles"].get(str(meeting_id)) != title:
                self.data["titles"][str(meeting_id)] = title
                self._save()

    def forget(self, meeting_id):
        """A meeting deleted from the page: nothing more of it is uploaded. SharePoint is left alone."""
        meeting_id = str(meeting_id)
        if not meeting_id.isdigit():  # it becomes part of a file name
            return
        with self.lock:
            for r in self.data["calls"].values():
                if str(r["id"]) == meeting_id:
                    r["gone"] = True
            self.data["titles"].pop(meeting_id, None)
            if self.settings:
                self.data["forgotten"][meeting_id] = time.time()
            self._discard(meeting_id)
            self._save()

    # Saving.

    def _record(self, key):
        with self.lock:
            return dict(self.data["calls"].get(key, {}))

    def _update(self, key, **changes):
        with self.lock:
            self.data["calls"][key].update(changes)
            self._save()

    def _alive(self, key, meeting_id, began):
        """Raises if nothing more of this call may be uploaded."""
        with self.lock:
            if (not self.settings or self.data["calls"].get(key, {}).get("gone")
                    or began <= self.data["forgotten"].get(str(meeting_id), 0)):
                raise Dropped

    def _retry(self, key, now):
        gap = min(self.later.get(key, (0, LOOK_EVERY / 2))[1] * 2, LONGEST_GAP)
        self.later[key] = (now + gap, gap)

    def _attempt(self, key, now, job):
        """Run one call's work. A failure waits longer each time and does not hold up the others."""
        if now < self.later.get(key, (0, 0))[0]:
            return
        try:
            job()
        except Dropped:
            pass
        except Refused as e:
            self._retry(key, now)
            print(f"archive: a call was not saved ({e.status}), will try again", flush=True)
            if isinstance(e, NoSignIn) and e.status in (400, 401, 403):
                raise Stop("Microsoft refuses the app's sign-in. Has its secret expired?")
            if isinstance(e, SiteGone):
                raise Stop(str(e))
            if e.status == 403:
                raise Stop("The app is no longer allowed to write to the SharePoint site.")
            if isinstance(e, NoSignIn) or e.status == 429 or e.wait:
                self.hold = now + e.wait
                raise Stop("")
        except Exception as e:  # the type only: a message could carry a name or an address
            self._retry(key, now)
            print(f"archive: a call was not saved ({type(e).__name__}), will try again", flush=True)
        else:
            self.later.pop(key, None)

    def _keep(self, meeting, key, now):
        """Upload one finished call, if its text has stopped growing."""
        meeting_id, began = meeting["id"], meeting["began"]
        lines = self.lines(meeting_id)
        if lines is None:
            raise LookupError
        text = [(x.get("speaker"), x["text"]) for x in lines]
        before, looks = self.seen.get(key, (None, 0))
        looks = looks + 1 if before == text else 0
        self.seen[key] = (text, looks)
        recording = next(iter(self._recordings(meeting_id)), None)
        if not lines and not recording:
            if looks >= EMPTY_LOOKS:
                with self.lock:
                    self.data["calls"][key] = {"id": meeting_id, "began": began, "empty": True, "done": True}
                    self._save()
            return
        if not looks:
            return
        self._alive(key, meeting_id, began)
        with self.lock:
            settings, graph = self.settings, self.graph
            if not settings:
                raise Dropped
            record = self.data["calls"].get(key)
            local = datetime.fromtimestamp(began, ZoneInfo(settings["zone"]))
            if not record or record.get("empty"):
                title = self.data["titles"].pop(str(meeting_id), None) or meeting.get("title") or ""
                # Kept from the first try on, so that a later one finds the same folder.
                record = self.data["calls"][key] = {
                    "id": meeting_id, "began": began, "title": title,
                    "name": f"{local:%Y-%m-%d %H%M} {clean(title) or 'Meeting'} ({meeting_id})",
                    "audio": False, "want": [], "links": {}, "maybe": [], "reviewed": False, "match": True}
            record["speakers"] = list(dict.fromkeys(x["speaker"] for x in lines if x.get("speaker")))
            record["done"] = False
            self._save()
            name = record["name"]
        drive = settings["drive"]
        folder = graph.folder(drive, ["Calls", str(local.year), name])
        inside = f"/drives/{drive}/items/{folder['id']}:/"
        if lines:
            self._alive(key, meeting_id, began)
            minutes = int(local.utcoffset().total_seconds() // 60)
            body = ("\ufeff" + self.transcript(lines, minutes)[1]).encode()
            graph.call("PUT", inside + "transcript.txt:/content", data=body, kind="text/plain")
        if recording:
            self._upload(graph, inside, recording, key, meeting_id, began)
        changes = {"folder": folder["id"], "url": folder["webUrl"], "audio": bool(recording), "done": True,
                   "saved": now, "untold": not recording}
        self._update(key, **changes)
        self.seen.pop(key, None)
        self._discard(meeting_id)

    def _upload(self, graph, inside, path, key, meeting_id, began):
        with open(path, "rb") as f:
            size, at, answer = os.fstat(f.fileno()).st_size, 0, {}
            self._alive(key, meeting_id, began)
            session = graph.call("POST", f"{inside}audio{os.path.splitext(path)[1]}:/createUploadSession",
                                 {"item": {"@microsoft.graph.conflictBehavior": "replace"}})
            while at < size:
                self._alive(key, meeting_id, began)
                piece = f.read(CHUNK)
                if not piece:
                    break
                try:  # the upload address carries its own permission and must not see the token
                    answer = http_json("PUT", session["uploadUrl"], data=piece, headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Range": f"bytes {at}-{at + len(piece) - 1}/{size}"})
                except Refused as e:
                    if e.status in (401, 403, 404):  # this upload's address ran out, not the app's access
                        raise OSError("upload session ended")
                    raise
                at += len(piece)
        if answer.get("size") != size:
            raise OSError("SharePoint has a different size")

    def _file(self, key, current):
        """Match one saved call against the candidates, then make its links equal what is wanted."""
        record = self._record(key)
        with self.lock:
            settings, graph, candidates = self.settings, self.graph, self.candidates
        if not settings:
            raise Dropped
        if record["match"] and not record["reviewed"]:
            lines = self.lines(record["id"]) if candidates and key in current else []
            if lines is None:
                raise LookupError
            sure, maybe = match(candidates, record["title"], record["speakers"], lines)
            with self.lock:
                fresh = self.data["calls"][key]
                if candidates is self.candidates and not fresh["reviewed"]:
                    fresh.update(want=sure, maybe=maybe, match=False)
                    self._save()
            record = self._record(key)
        drive = settings["drive"]
        for name in [n for n in record["want"] if n not in record["links"]]:
            self._alive(key, record["id"], record["began"])
            folder = graph.folder(drive, ["Candidates", name])
            body = f"[InternetShortcut]\r\nURL={record['url']}\r\n".encode()
            item = graph.call("PUT", f"/drives/{drive}/items/{folder['id']}:/{quote(record['name'], safe='')}.url"
                              ":/content", data=body, kind="text/plain")
            with self.lock:
                self.data["calls"][key]["links"][name] = item["id"]
                self._save()
        for name, item in list(record["links"].items()):  # it shrinks here
            if name in record["want"]:
                continue
            self._alive(key, record["id"], record["began"])
            try:
                graph.call("DELETE", f"/drives/{drive}/items/{item}")
            except Refused as e:
                if e.status != 404:
                    raise
            with self.lock:
                self.data["calls"][key]["links"].pop(name, None)
                self._save()

    def look(self, now=None):
        """One round: save what is finished, file what is saved, and say what is wrong."""
        now = now or time.time()
        with self.lock:
            settings, graph = self.settings, self.graph
        if not settings or now < self.hold:
            return
        meetings = self.finished()
        graph.worked, stopped = False, None
        current = {f"{m['id']}-{int(m['began'])}": m for m in meetings}
        try:
            for key, m in current.items():
                record = self._record(key)
                if (m["began"] <= settings["since"] or record.get("gone")
                        or m["began"] <= self.data["forgotten"].get(str(m["id"]), 0)):
                    self._discard(m["id"])
                elif record.get("done") and (record.get("audio") or not self._recordings(m["id"])):
                    self._discard(m["id"])  # left over from a stop between saving the record and deleting
                elif not m.get("waiting"):
                    self._attempt(key, now, lambda: self._keep(m, key, now))
            with self.lock:
                due = [k for k, r in self.data["calls"].items()
                       if r.get("done") and not r.get("empty") and not r.get("gone")
                       and ((r["match"] and not r["reviewed"]) or set(r["want"]) != set(r["links"]))]
            for key in due:
                self._attempt(key, now, lambda: self._file(key, current))
        except Stop as e:
            stopped = str(e)
        self.worked = now
        self._alarm("blind", None, now)
        if stopped:
            self._alarm("access", stopped, now)
        elif stopped is None and graph.worked:
            self._alarm("access", None, now)
        self._watch(current, settings, now)

    def _watch(self, current, settings, now):
        """Alerts about calls that are late or were saved without audio."""
        with self.lock:
            unsaved = [m for key, m in current.items()
                       if m["began"] > settings["since"] and not self.data["calls"].get(key, {}).get("done")
                       and not self.data["calls"].get(key, {}).get("gone")
                       and m["began"] > self.data["forgotten"].get(str(m["id"]), 0)]
            self.waiting = len(unsaved)
            silent = [r for r in self.data["calls"].values() if r.get("untold") and not r.get("gone")]
        late = sum(1 for m in unsaved
                   if now - (m.get("ended") or m["began"]) >= (LATE_WAITING if m.get("waiting") else LATE_AFTER))
        self._alarm("late", f"Finished calls not saved to SharePoint yet: {late}." if late else None, now)
        if silent and (not settings["alert"]
                       or self._send(f"Calls saved with their text but without audio: {len(silent)}.")):
            with self.lock:
                for r in silent:
                    r["untold"] = False
                self._save()

    def _send(self, text):
        with self.lock:
            link = (self.settings or {}).get("alert")
        if not link:
            return False
        try:
            http_json("POST", link, card(text))
            return True
        except Exception as e:  # the type only: the link is a secret
            print(f"archive: alert not sent ({type(e).__name__})", flush=True)
            return False

    def _alarm(self, kind, text, now):
        """Note a problem and send it at most once a day; with no text, it is over."""
        with self.lock:
            if text is None:
                self.problems.pop(kind, None)
                if self.data["alerted"].pop(kind, None) is not None:
                    self._save()
                return
            self.problems[kind] = text
            due = now - self.data["alerted"].get(kind, 0) >= DAY
        if due and self._send(text):
            with self.lock:
                self.data["alerted"][kind] = now
                self._save()

    def tick(self, now=None):
        """look(), keeping what went wrong for the page."""
        now = now or time.time()
        before, self.error = self.error, None
        try:
            self.look(now)
        except Exception as e:  # the type only: a message could carry an address
            self.error = type(e).__name__
            if self.error != before:
                print(f"archive: could not look for calls ({self.error})", flush=True)
            if self.settings and now - self.worked >= BLIND_AFTER:
                self._alarm("blind", "Calls could not be checked or saved for over an hour.", now)

    def run(self):
        while True:
            self.wake.clear()
            self.tick()
            self.wake.wait(LOOK_EVERY)
