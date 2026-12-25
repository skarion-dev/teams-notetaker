"""Join the Teams meetings anyone in your organisation starts, also unscheduled ones ("Meet now").

Teams writes "Meeting started" into a meeting's chat. An app registered in your Microsoft 365 tenant looks
at everyone's most recently active meeting chats for that line and hands the meeting's link to the notetaker.
Microsoft leaves such system lines out of a chat's preview and message feed, so the chat itself is read.

Meetings the lists in privacy.py mark as private are left alone: by their title or organiser before a message is
read, by who started them or is in their chat before the notetaker is sent. Their titles are never kept or logged.

The app needs the application permissions User.Read.All and Chat.Read.All, so the secret kept on the server
could read every chat in the organisation. An app with any other permission is turned away. Nothing from the chats
is stored but the name of the last meeting. Standard library only.
"""
import base64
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

from privacy import Privacy

LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
PEOPLE = "/users?$select=id,userType,accountEnabled,mail,userPrincipalName,department&$top=999"
PERMISSIONS = {"Chat.Read.All", "User.Read.All"}  # all the app may be allowed to do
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


def extra_permissions(token):
    """What the app may do beyond what it needs. Only advice, so the token is not verified."""
    try:
        claims = token.split(".")[1]
        roles = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["roles"]
        return sorted(set(roles) - PERMISSIONS)
    except (IndexError, KeyError, TypeError, ValueError):
        return []


def call_event(message):
    """(started or ended, call id, who by, when) for a call's system message, else None."""
    detail = (message or {}).get("eventDetail") or {}
    kind = EVENTS.get(detail.get("@odata.type"))
    if not kind:
        return None
    user = (detail.get("initiator") or {}).get("user") or {}
    return kind, detail.get("callId"), user.get("id"), seconds(message.get("createdDateTime"))


class OrgMeetings:
    def __init__(self, path, join, pace=PACE, privacy=None):
        """join(link, title) answers "joined", "already" (it is in that meeting), "busy" or what went wrong."""
        self.path, self.join, self.pace, self.lock = path, join, pace, threading.Lock()
        self.privacy = privacy or Privacy(os.path.join(os.path.dirname(path), "private.json"))
        self.tries = {}  # meeting -> failed attempts
        self._forget()
        try:
            with open(path, encoding="utf-8") as f:
                self.saved = json.load(f)
        except (OSError, ValueError):
            pass

    def _forget(self):
        self.saved, self.access, self.expires = {}, None, 0
        self.people, self.records, self.listed, self.extra = [], {}, 0, []
        self.checked = self.error = self.last = self.last_chat = None
        self.skipped = set()  # calls, or chats whose messages were never read, left alone as private
        self.wait = 0

    def on(self):
        return bool(self.saved.get("secret"))

    def status(self):
        if not self.on():
            return {"on": False}
        last = self.last  # the lists may have changed since it was noted
        status = {"on": True, "people": len(self.people), "checked": iso(self.checked), "error": self.error,
                  "last": None if last and self.privacy.title(last["title"]) else last, "skipped": len(self.skipped)}
        if self.extra:
            status["extra"] = self.extra
        return status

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
        if self.privacy.error:
            return self.privacy.error
        with self.lock:
            before = self.saved
            self._forget()
            self.saved = {"tenant": tenant, "client": client, "secret": secret, "done": []}
            try:
                self._token()
                if self.extra:
                    raise Refused(0, f"The app has permissions it does not need: {', '.join(self.extra)}. "
                                     "Remove them from the app, then try again.")
                self._try_reading()
            except (Refused, OSError) as e:
                self._forget()
                self.saved = before
                return str(e) if isinstance(e, Refused) else "Could not reach Microsoft. Try again."
            self._save()
        return None

    def _try_reading(self):
        people = self._people(time.time())
        asked = [p for p in people if not self._private(p)]
        if people and not asked:  # everyone is private, so there is nobody to try
            return
        refused = Refused(0, "Microsoft lists nobody in this organisation.")
        for person in asked[:5]:  # an account without Teams has no chats to ask for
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
            self.extra = extra_permissions(self.access)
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
            found, records, page = [], {}, PEOPLE
            while page:
                answer = self._get(page)
                for u in answer.get("value", []):
                    records[u["id"]] = u  # guests too: one may be in a chat
                    if u.get("userType") != "Guest" and u.get("accountEnabled") is not False:
                        found.append(u["id"])
                page = answer.get("@odata.nextLink")
            self.people, self.records, self.listed = found, records, now
        return self.people

    def _private(self, user):
        """Whether the lists name this person, by email or department."""
        record = self.records.get(user, {})
        return (self.privacy.person(record.get("mail"), record.get("department"))
                or self.privacy.person(record.get("userPrincipalName")))

    def _private_member(self, chat):
        """Whether anyone in the chat is private. Raises if who is in it cannot be told."""
        page, seen = f"/chats/{quote(chat, safe='')}/members", False
        while page:
            answer = self._get(page)
            for member in answer.get("value", []):
                seen = True
                if self._private(member.get("userId")) or self.privacy.person(member.get("email")):
                    return True
            page = answer.get("@odata.nextLink")
        if not seen:  # a meeting's chat is never empty
            raise ValueError("no members")
        return False

    def _skip(self, chat, call):
        """Count a private meeting, and keep nothing that names it."""
        self.skipped.add(call)
        if self.last_chat == chat:
            self.last = self.last_chat = None

    def _consider(self, chat, ours, now):
        """Send the notetaker to this chat's meeting if one of our people's has just started.

        Returns whether the chat's messages had to be read.
        """
        meeting = chat.get("onlineMeetingInfo") or {}
        active = max(seconds(chat.get("createdDateTime")), seconds(chat.get("lastUpdatedDateTime")),
                     seconds((chat.get("lastMessagePreview") or {}).get("createdDateTime")))
        if chat.get("chatType") != "meeting" or not meeting.get("joinWebUrl") or now - active > FRESH:
            return False
        organizer = (meeting.get("organizer") or {}).get("id")
        if self.privacy.title(chat.get("topic")) or self._private(organizer):
            self._skip(chat["id"], chat["id"])  # before a message is read
            return False
        messages = self._get(f"/chats/{quote(chat['id'], safe='')}/messages?$top=30").get("value", [])  # newest first
        event = next(filter(None, map(call_event, messages)), None)
        if not event:
            return True
        kind, call, starter, at = event
        if kind != "started" or now - at > FRESH or not ours & {starter, organizer}:
            return True
        call = call or f"{chat['id']} {int(at)}"
        if call in self.saved["done"] or self.tries.get(call, 0) >= TRIES:
            return True
        if self._private(starter):
            self._skip(chat["id"], call)
            return True
        if self.privacy.people:
            try:
                private = self._private_member(chat["id"])
            except (Refused, OSError, ValueError) as e:
                if isinstance(e, Refused) and e.status in (401, 429):
                    raise  # not about this chat: say so and wait
                result = "could not check who is in it"
                self.tries[call] = self.tries.get(call, 0) + 1
                self.last, self.last_chat = {"time": iso(at), "title": "Meeting", "result": result}, chat["id"]
                print(f"org meetings: one started, not joined: {result}", flush=True)
                return True
            if private:
                self._skip(chat["id"], call)
                return True
        result = self.join(meeting["joinWebUrl"], chat.get("topic"))
        self.last = {"time": iso(at), "title": chat.get("topic") or "Meeting", "result": result}
        self.last_chat = chat["id"]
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
            if self.privacy.error:
                raise Refused(0, self.privacy.error)
            saved, people = self.saved, self._people(now)
            self._token()
        asked = [p for p in people if not self._private(p)]  # a private person's chats are not asked for
        with ThreadPoolExecutor(READERS) as readers:
            lists = list(readers.map(self._chats, asked))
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
        if asked and len(without) == len(asked):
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
