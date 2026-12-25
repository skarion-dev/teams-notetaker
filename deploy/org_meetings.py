"""Join the Teams meetings anyone in your organisation starts, also unscheduled ones ("Meet now").

Teams writes "Meeting started" into a meeting's chat. An app registered in your Microsoft 365 tenant looks
at everyone's most recently active meeting chats for that line and hands the meeting's link to the notetaker.
Microsoft leaves such system lines out of a chat's preview and message feed, so the chat itself is read.

The app needs the application permissions User.Read.All and Chat.Read.All, so the secret kept on the server
could read every chat in the organisation. Nothing from the chats is stored but the name of the last meeting.
Standard library only.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
PEOPLE = "/users?$select=id,userType,accountEnabled&$top=999"
CHATS = "/users/{}/chats?$top=20&$expand=lastMessagePreview"  # comes back with recently active chats first
EVERY = 10  # seconds, at least, from one look at everyone to the next
PACE = 0.1  # seconds each reader waits between two people; Teams allows an app 20 requests a second
READERS = 4
PEOPLE_FOR = 3600  # seconds a list of the organisation's people is good for
FRESH = 600  # a meeting that started longer ago than this is not joined
TRIES = 3  # attempts to send the notetaker to one meeting
REMEMBERED = 500  # meetings kept, so that one it was sent away from is not joined again
ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
EVENTS = {"#microsoft.graph.callStartedEventMessageDetail": "started",
          "#microsoft.graph.callEndedEventMessageDetail": "ended"}


class Refused(Exception):
    """Microsoft said no. The message is fit for the page."""

    def __init__(self, status, message, wait=0):
        super().__init__(message)
        self.status, self.wait = status, wait


def request(url, form=None, token=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    data = None
    if form is not None:
        data, headers["Content-Type"] = urlencode(form).encode(), "application/x-www-form-urlencoded"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers), timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read())
        except ValueError:
            body = {}
        error = body.get("error")
        message = (error.get("message") if isinstance(error, dict)  # Graph
                   else (body.get("error_description") or "").split("\r\n")[0])  # the sign-in service
        wait = e.headers.get("Retry-After") or ""
        raise Refused(e.code, message or f"Microsoft answered {e.code}.", int(wait) if wait.isdigit() else 0)


def seconds(stamp):
    """Seconds since 1970 for a time from Microsoft, or 0."""
    try:
        return datetime.fromisoformat(re.sub(r"\.\d+", "", stamp).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0


def iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat() if at else None


def call_event(message):
    """(started or ended, call id, who by, when) for a call's system message, else None."""
    detail = (message or {}).get("eventDetail") or {}
    kind = EVENTS.get(detail.get("@odata.type"))
    if not kind:
        return None
    user = (detail.get("initiator") or {}).get("user") or {}
    return kind, detail.get("callId"), user.get("id"), seconds(message.get("createdDateTime"))


class OrgMeetings:
    def __init__(self, path, join, pace=PACE):
        """join(link, title) answers "joined", "already" (it is in that meeting), "busy" or what went wrong."""
        self.path, self.join, self.pace, self.lock = path, join, pace, threading.Lock()
        self.tries = {}  # meeting -> failed attempts
        self._forget()
        try:
            with open(path, encoding="utf-8") as f:
                self.saved = json.load(f)
        except (OSError, ValueError):
            pass

    def _forget(self):
        self.saved, self.access, self.expires = {}, None, 0
        self.people, self.listed = [], 0
        self.checked = self.error = self.last = None
        self.wait = 0

    def on(self):
        return bool(self.saved.get("secret"))

    def status(self):
        if not self.on():
            return {"on": False}
        return {"on": True, "people": len(self.people), "checked": iso(self.checked), "error": self.error,
                "last": self.last}

    def _save(self):
        temp = self.path + ".tmp"
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self.saved, f)
        os.replace(temp, self.path)

    def connect(self, tenant, client, secret):
        """Keep the app's details if Microsoft accepts them and lets it read. Returns what is wrong, or None."""
        tenant, client, secret = tenant.strip(), client.strip(), secret.strip()
        if not ID.fullmatch(tenant) or not ID.fullmatch(client):
            return "Each ID looks like 00000000-0000-0000-0000-000000000000. Copy both from the app's Overview."
        if not secret or ID.fullmatch(secret):
            return "Paste the secret's Value, not its Secret ID."
        with self.lock:
            before = self.saved
            self._forget()
            self.saved = {"tenant": tenant, "client": client, "secret": secret, "done": []}
            try:
                self._try_reading()
            except (Refused, OSError) as e:
                self.saved, self.access = before, None
                return str(e) if isinstance(e, Refused) else "Could not reach Microsoft. Try again."
            self._save()
        return None

    def _try_reading(self):
        people = self._people(time.time())
        refused = Refused(0, "Microsoft lists nobody in this organisation.")
        for person in people[:5]:  # an account without Teams has no chats to ask for
            try:
                return self._get(CHATS.format(person))
            except Refused as e:
                refused = e
        raise refused

    def disconnect(self):
        with self.lock:
            self._forget()
            if os.path.exists(self.path):
                os.remove(self.path)

    def _token(self):
        if not self.access or time.time() > self.expires - 60:
            tokens = request(f"{LOGIN}/{self.saved['tenant']}/oauth2/v2.0/token",
                             {"client_id": self.saved["client"], "client_secret": self.saved["secret"],
                              "grant_type": "client_credentials", "scope": "https://graph.microsoft.com/.default"})
            self.access, self.expires = tokens["access_token"], time.time() + tokens.get("expires_in", 0)
        return self.access

    def _get(self, path):
        try:
            return request(path if path.startswith("http") else GRAPH + path, token=self._token())
        except Refused as e:
            if e.status == 401:
                self.access = None
            raise

    def _people(self, now):
        """The ids of the organisation's own people."""
        if not self.people or now - self.listed > PEOPLE_FOR:
            found, page = [], PEOPLE
            while page:
                answer = self._get(page)
                found += [u["id"] for u in answer.get("value", [])
                          if u.get("userType") != "Guest" and u.get("accountEnabled") is not False]
                page = answer.get("@odata.nextLink")
            self.people, self.listed = found, now
        return self.people

    def _consider(self, chat, ours, now):
        """Send the notetaker to this chat's meeting if one of our people's has just started.

        Returns whether the chat's messages had to be read.
        """
        meeting = chat.get("onlineMeetingInfo") or {}
        active = max(seconds(chat.get("createdDateTime")), seconds(chat.get("lastUpdatedDateTime")),
                     seconds((chat.get("lastMessagePreview") or {}).get("createdDateTime")))
        if chat.get("chatType") != "meeting" or not meeting.get("joinWebUrl") or now - active > FRESH:
            return False
        messages = self._get(f"/chats/{quote(chat['id'], safe='')}/messages?$top=30").get("value", [])  # newest first
        event = next(filter(None, map(call_event, messages)), None)
        if not event:
            return True
        kind, call, starter, at = event
        organizer = (meeting.get("organizer") or {}).get("id")
        if kind != "started" or now - at > FRESH or not ours & {starter, organizer}:
            return True
        call = call or f"{chat['id']} {int(at)}"
        if call in self.saved["done"] or self.tries.get(call, 0) >= TRIES:
            return True
        result = self.join(meeting["joinWebUrl"], chat.get("topic") or None)
        self.last = {"time": iso(at), "title": chat.get("topic") or "Meeting", "result": result}
        if result in ("joined", "already"):
            print(f"org meetings: one started, {result}", flush=True)
            self.saved["done"] = (self.saved["done"] + [call])[-REMEMBERED:]
            self._save()
        elif result != "busy":
            print(f"org meetings: one started, not joined: {result}", flush=True)
            self.tries[call] = self.tries.get(call, 0) + 1
        return True

    def _chats(self, person):
        """One person's latest chats, or what Microsoft said instead."""
        time.sleep(self.pace)
        try:
            return self._get(CHATS.format(person)).get("value", [])
        except Refused as e:
            return e

    def check(self, now=None):
        """One look through everyone's chats."""
        now = now or time.time()
        with self.lock:  # not held while reading, so that Turn off does not wait for everyone
            if not self.on():
                return
            saved, people = self.saved, self._people(now)
            self._token()
        with ThreadPoolExecutor(READERS) as readers:
            lists = list(readers.map(self._chats, people))
        ours, looked, without, unread, read = set(people), set(), [], [], False
        for chats in lists:
            if isinstance(chats, Refused):
                if chats.status not in (403, 404):  # that is an account without Teams
                    raise chats
                without.append(chats)
                continue
            for chat in chats:
                if chat.get("id") in looked:  # a meeting's chat is in each member's list
                    continue
                looked.add(chat.get("id"))
                with self.lock:
                    if self.saved is not saved:  # turned off meanwhile
                        return
                    try:
                        read = self._consider(chat, ours, now) or read
                    except Refused as e:
                        if e.status not in (403, 404):
                            raise
                        unread.append(e)  # one chat that may not be read must not hide the others
        if people and len(without) == len(people):
            raise without[-1]
        if unread and not read:
            raise unread[-1]

    def tick(self, now=None):
        """check(), keeping what went wrong for the page."""
        if not self.on():
            return
        before = self.error
        try:
            self.check(now)
            self.checked, self.error, self.wait = time.time(), None, 0
        except Refused as e:
            self.error, self.wait = str(e), e.wait
        except Exception as e:  # the type only: a message could carry an address
            self.error = f"Could not look for meetings ({type(e).__name__})."
        if self.error and self.error != before:
            print(f"org meetings: {self.error}", flush=True)

    def run(self):
        while True:
            began = time.time()
            self.tick()
            time.sleep(max(EVERY - (time.time() - began), 1, self.wait))
