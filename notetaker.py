#!/usr/bin/env python3
"""Join / Pause / Resume / Leave panel for self-hosted Vexa bots in Teams.

It can be in several meetings at once (MAX_MEETINGS), each paused and left on its own.
Meetings that look private (deploy/privacy.py) are never joined by itself.

Vexa has no pause, so this also sits between Vexa and Whisper as a relay:
while paused, audio gets an empty reply and never reaches Whisper.

If switched on, it also sends the saved text of finished meetings to Cortex (see cortex_on).

The relay also keeps the meeting's audio for deploy/bilingual.py, which rewrites
the transcript in Bangla and English after the meeting and then deletes it.
Given a calendar's ICS link, Vexa joins its meetings by itself; the panel follows along.
With an app in your Microsoft 365, it also joins the meetings anyone there starts (deploy/org_meetings.py).
Turned on in the page, it saves each call to SharePoint and files it by candidate (deploy/archive.py).
A calendar's meetings are armed one by one from here, so that a private one is never joined while in doubt.
"""
import array
import base64
import contextlib
import hmac
import html
import http.client
import json
import math
import os
import re
import shutil
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy"))  # in the container: beside this
from archive import Archive  # noqa: E402
from org_meetings import OrgMeetings  # noqa: E402
from privacy import Privacy  # noqa: E402

TEAMS_HOSTS = ("teams.microsoft.com", "teams.live.com", "teams.microsoft.us")
MARGIN_BEFORE, MARGIN_AFTER = 1.0, 3.0  # seconds dropped around each pause
MAX_WINDOW = 35.0  # Vexa resends at most about 28 s of audio
LOOK_EVERY = 60  # seconds between looks for finished meetings to send to Cortex
LONGEST_GAP = 3600  # between tries when sending keeps failing
EMPTY_LOOKS = 10  # unchanged looks before a meeting with no text is given up on
REMEMBERED = 1000  # meetings the record of what was sent keeps
BYTES_PER_SECOND = 32000  # 16 kHz, mono, 16-bit
KEY = 8000  # bytes: the quarter second used to find where a clip continues audio already kept
TAIL = int(MAX_WINDOW + 5) * BYTES_PER_SECOND
FORGET = 48 * 3600  # seconds after a meeting last ran before its pause state is dropped
SAME_TIME = 15 * 60  # seconds between a planned time and a start that still mean the same meeting
ARM_EVERY = 30  # seconds between looks at what the calendar means to join


def at_least_one(text):
    try:
        return max(1, int(text))
    except ValueError:
        return 1

CFG = {
    "vexa": os.environ.get("VEXA_URL", "http://127.0.0.1:18056"),
    "vexa_key": os.environ.get("VEXA_API_KEY", ""),
    "whisper": os.environ.get("WHISPER_URL", "http://127.0.0.1:8083"),
    "relay_token": os.environ.get("RELAY_TOKEN", ""),
    "user": os.environ.get("PANEL_USER", "skarion"),
    "password": os.environ.get("PANEL_PASSWORD", ""),
    "bot_name": os.environ.get("BOT_NAME", "Skarion Notetaker"),
    "names": os.environ.get("NAMES", ""),  # names and words Whisper should expect, comma separated
    "state_file": os.environ.get("STATE_FILE", "state.json"),
    "cortex_url": os.environ.get("CORTEX_URL", "").rstrip("/"),
    "cortex_token": os.environ.get("CORTEX_TOKEN", ""),
    "cortex_notice": os.environ.get("CORTEX_NOTICE", ""),
    "data_dir": os.environ.get("DATA_DIR", ""),  # for audio and Bangla transcripts; unset keeps no audio
    "max_meetings": at_least_one(os.environ.get("MAX_MEETINGS", "1")),
}


class State:
    """Pause state of each meeting, saved to disk so a restart never silently resumes.

    A meeting is Vexa's number for one visit, as a string. "" is audio that belongs to no known meeting.
    """

    def __init__(self, path):
        self.path, self.lock, self.saved_at = path, threading.Lock(), 0
        self.visits, self.running = {}, None  # running: the meetings with a bot, None until Vexa has said
        self.last_audio, self.audio_at = None, {}
        if not os.path.exists(path):
            return
        with open(path) as f:
            saved = json.load(f)
        if "visits" in saved:
            self.visits = saved["visits"]
        else:  # written when there was only ever one meeting
            number = saved.get("meeting_id")
            visit = self._visit("" if number is None else str(number))
            visit.update(paused_since=saved["paused_since"], pauses=saved["pauses"], native=saved["meeting"])

    def _visit(self, key):
        return self.visits.setdefault(key, {"paused_since": None, "pauses": [], "native": None, "title": None,
                                            "seen": time.time()})

    def _save(self):
        with open(self.path + ".tmp", "w") as f:
            json.dump({"visits": self.visits}, f)
        os.replace(self.path + ".tmp", self.path)
        self.saved_at = time.time()

    def _meet(self, key, native, title):
        """Note a meeting a bot is in. Returns whether there is something new to save."""
        visit, new = self.visits.get(key), key not in self.visits
        if visit and native and visit["native"] not in (None, native):  # Vexa's numbers started over
            del self.visits[key]
            new = True
        visit = self._visit(key)
        new = new or bool(native and native != visit["native"]) or bool(title and title != visit["title"])
        visit.update(native=native or visit["native"], title=title or visit["title"], seen=time.time())
        return new

    def follow(self, bots):
        """The bots that are running, however they were started."""
        with self.lock:
            changed, running, now = False, [], time.time()
            for bot in bots:
                if bot.get("id") is not None:
                    running.append(str(bot["id"]))
                    title = (bot.get("data") or {}).get("title")
                    changed = self._meet(running[-1], bot.get("native_meeting_id"), title) or changed
            self.running = running
            old = [k for k, v in self.visits.items() if k and k not in running and v["seen"] < now - FORGET]
            for key in old:
                del self.visits[key]
                self.audio_at.pop(key, None)
            if changed or old or now - self.saved_at > 600:  # not at every look, only to keep "seen" roughly right
                self._save()

    def joined(self, bot, title=None):
        """A bot that was just sent. A title means the notetaker went by itself."""
        if bot.get("id") is None:
            return
        with self.lock:
            key = str(bot["id"])
            self._meet(key, bot.get("native_meeting_id"), title)
            if title:
                self.visits[key]["joined"] = time.time()
            if self.running is not None and key not in self.running:
                self.running = self.running + [key]
            self._save()

    def _keys(self, meeting_id):
        if meeting_id is not None:
            return [str(meeting_id)]
        running = list(self.visits) if self.running is None else self.running
        return [k for k in running if k] + [""]

    def pause(self, meeting_id=None):
        """Pause one meeting, or without an id every running one."""
        with self.lock:
            for key in self._keys(meeting_id):
                visit = self._visit(key)
                visit["paused_since"] = visit["paused_since"] or time.time()
            self._save()

    def resume(self, meeting_id=None):
        with self.lock:
            now = time.time()
            for key in self._keys(meeting_id):
                visit = self.visits.get(key)
                if visit and visit["paused_since"]:
                    recent = [p for p in visit["pauses"] if p[1] > now - 120]
                    visit.update(pauses=recent + [[visit["paused_since"], now]], paused_since=None)
            self._save()

    def hearing(self, meeting_id, arrived):
        """Whose audio has arrived: (the meeting it belongs to or None, the meetings whose pauses apply to it).

        Audio without a meeting's number is the only running meeting's. With several it could be any of theirs, so
        every pause applies. Before Vexa has said which are running, every pause known applies.
        """
        with self.lock:
            self.last_audio = arrived
            if meeting_id is None and self.running is not None and len(self.running) == 1:
                meeting_id = self.running[0]
            if meeting_id is not None:
                self._visit(meeting_id)["seen"] = self.audio_at[meeting_id] = arrived
                return meeting_id, [meeting_id]
            if self.running is None:
                return None, list(self.visits) + [""]
            return None, list(self.running) or [""]

    def paused(self, keys):
        with self.lock:
            return any(self.visits[k]["paused_since"] for k in keys if k in self.visits)

    def spans(self, keys):
        """Every pause of these meetings as [start, end], one still going on ending now."""
        with self.lock:
            out = []
            for visit in (self.visits[k] for k in keys if k in self.visits):
                out += visit["pauses"]
                if visit["paused_since"]:
                    out.append([visit["paused_since"], time.time()])
            return out

    def audio_age(self, meeting_id=None):
        """Seconds since audio arrived, for one meeting or for any, or None."""
        with self.lock:
            at = self.last_audio if meeting_id is None else self.audio_at.get(str(meeting_id))
        return None if at is None else round(time.time() - at)

    def known(self, meeting_id):
        with self.lock:
            return str(meeting_id) in self.visits

    def title(self, meeting_id):
        with self.lock:
            return self.visits.get(str(meeting_id), {}).get("title")

    def went_by_itself(self, title, at):
        """Whether the notetaker joined a meeting of this name by itself at about this time."""
        with self.lock:
            return any(v.get("joined") and abs(v["joined"] - at) <= SAME_TIME
                       and (v["title"] or "").casefold() == title.casefold() for v in self.visits.values())


def audio_seconds(body):
    """Length of the FLAC or WAV clip inside a multipart upload, or None."""
    i = body.find(b"fLaC")
    if i >= 0 and len(body) >= i + 26:
        v = int.from_bytes(body[i + 18:i + 26], "big")
        rate, samples = v >> 44, v & ((1 << 36) - 1)
        return samples / rate if rate and samples else None
    i = body.find(b"RIFF")
    if i < 0:
        return None
    byte_rate, pos = 0, i + 12
    while pos + 8 <= len(body):  # walk the chunks: some writers put padding before "data"
        name, size = body[pos:pos + 4], struct.unpack_from("<I", body, pos + 4)[0]
        if name == b"fmt " and pos + 20 <= len(body):
            byte_rate = struct.unpack_from("<I", body, pos + 16)[0]
        elif name == b"data":
            return size / byte_rate if byte_rate else None
        pos += 8 + size + (size & 1)
    return None


def empty_result():
    return {"text": "", "segments": [], "language": "en", "duration": 0}


def strip_paused(result, arrived, seconds, pauses):
    """Drop words spoken during a pause. Vexa resends unconfirmed audio after resume."""
    spans = [(a - MARGIN_BEFORE, b + MARGIN_AFTER) for a, b in pauses]
    if seconds is None:
        return empty_result() if any(arrived - b < MAX_WINDOW for _, b in spans) else result
    start = arrived - seconds
    if not any(b > start for _, b in spans):
        return result
    kept = [s for s in result.get("segments", [])
            if not any(start + s.get("start", 0) < b and start + s.get("end", seconds) > a for a, b in spans)]
    text = " ".join(s.get("text", "").strip() for s in kept).strip()
    return {**result, "segments": kept, "text": text}


def with_hints(body, content_type):
    """Tell Whisper to skip silence, where it invents words, and which names to expect."""
    boundary = re.search(r'boundary="?([^";]+)', content_type)
    if not boundary:
        return body
    dashes = b"--" + boundary[1].encode()
    end = body.rfind(dashes + b"--")
    if end < 0:
        return body
    fields = {"vad_filter": "true", "hotwords": CFG["names"]}
    parts = b"".join(dashes + f'\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
                     for name, value in fields.items() if value)
    return body[:end] + parts + body[end:]


def without_noise(result):
    """Drop "lines" that are only punctuation, which Whisper makes out of background noise."""
    segments = result.get("segments", [])
    kept = [s for s in segments if re.search(r"\w", s.get("text", ""))]
    if len(kept) == len(segments):
        return result
    return {**result, "segments": kept, "text": " ".join(s["text"].strip() for s in kept)}


def pcm_of(body):
    """The 16 kHz mono 16-bit samples of the WAV clip inside a multipart upload, or None."""
    i = body.find(b"RIFF")
    if i < 0:
        return None
    form, pos = None, i + 12
    while pos + 8 <= len(body):
        name, size = body[pos:pos + 4], struct.unpack_from("<I", body, pos + 4)[0]
        if name == b"fmt " and pos + 24 <= len(body):
            form = struct.unpack_from("<HHIIHH", body, pos + 8)
        elif name == b"data":
            if not form or (form[0], form[1], form[2], form[5]) != (1, 1, 16000, 16):
                return None
            data = body[pos + 8:pos + 8 + size]
            return data[:len(data) // 2 * 2]
        pos += 8 + size + (size & 1)
    return None


def silence_pauses(pcm, arrived, pauses):
    """The clip with everything said during a pause blanked. Vexa resends that audio after resume."""
    start, out = arrived - len(pcm) / BYTES_PER_SECOND, bytearray(pcm)
    for a, b in pauses:
        first = max(0, int((a - MARGIN_BEFORE - start) * 16000) * 2)
        last = min(len(out), int((b + MARGIN_AFTER - start) * 16000) * 2)
        if last > first:
            out[first:last] = bytes(last - first)
    return bytes(out)


class Recorder:
    """Keeps a meeting's audio on disk, one file for each stretch of speech.

    Vexa sends a stretch again and again, longer each time and later without its beginning,
    so a clip that starts inside audio already kept only adds what is new.
    """

    def __init__(self, root):
        self.root, self.lock = root, threading.Lock()
        self.tracks, self.heard = {}, {}  # meeting -> its files being written, and when it last sent sound

    def add(self, meeting_id, pcm, arrived):
        samples = array.array("h", pcm)
        # Match on a piece with sound in it: one stretch of silence looks like any other.
        at = next((i * 2 for i in range(0, len(samples), KEY // 2)
                   if max(samples[i:i + KEY // 2]) > 100 or min(samples[i:i + KEY // 2]) < -100), None)
        if at is None:
            return
        key = pcm[at:at + KEY]
        with self.lock:
            tracks, self.heard[meeting_id] = self.tracks.setdefault(meeting_id, []), arrived
            for track in reversed(tracks[-20:]):
                found = track[1].rfind(key)
                if found >= 0 and found % 2 == 0:
                    new = pcm[at + len(track[1]) - found:]
                    break
            else:
                folder = os.path.join(self.root, "audio", str(meeting_id))
                os.makedirs(folder, exist_ok=True)
                began = arrived - len(pcm) / BYTES_PER_SECOND
                track, new = [os.path.join(folder, f"{int(began * 1000)}.pcm"), b""], pcm
                tracks.append(track)
            if new:
                with open(track[0], "ab") as f:
                    f.write(new)
                track[1] = (track[1] + new)[-TAIL:]

    def forget_ended(self, running, now=None):
        """Let go of meetings that are over. One just started may not be listed yet, so not the recent ones."""
        now = now or time.time()
        with self.lock:
            for meeting_id in [m for m, at in self.heard.items() if m not in running and now - at > MAX_WINDOW]:
                del self.tracks[meeting_id], self.heard[meeting_id]


def final_path(meeting_id):
    """Where deploy/bilingual.py puts the rewritten transcript of a meeting."""
    return os.path.join(CFG["data_dir"], "transcripts", f"{meeting_id}.json")


def being_checked(meeting_id):
    """Whether the meeting's audio is still waiting to be looked at for Bangla."""
    return bool(CFG["data_dir"]) and os.path.isdir(os.path.join(CFG["data_dir"], "audio", str(meeting_id)))


def call(method, url, body=None, headers=None, timeout=20, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with opener(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (OSError, http.client.HTTPException) as e:  # not listening yet, or dropped mid-reply
        return 502, json.dumps({"detail": f"cannot reach {urlsplit(url).netloc}: {e}"}).encode()


def vexa(method, path, payload=None):
    headers = {"X-API-Key": CFG["vexa_key"], "Content-Type": "application/json"}
    status, raw = call(method, CFG["vexa"] + path, json.dumps(payload).encode() if payload else None, headers)
    try:
        return status, json.loads(raw or b"{}")
    except ValueError:
        return status, {"detail": raw[:200].decode(errors="replace")}


def running_bots():
    """Vexa's records of the bots that are running. Raises if Vexa can't say."""
    status, data = vexa("GET", "/bots/status")
    if status != 200:
        raise RuntimeError(data.get("detail", f"Vexa answered {status}"))
    bots = data.get("running_bots", data.get("running", []))
    return [b for b in bots if b.get("native_meeting_id")]


def follow(state):
    """Note which meetings the bots are in; calendar meetings are joined without anyone touching the panel.

    Returns the bots, or None if Vexa can't say.
    """
    try:
        bots = running_bots()
    except RuntimeError:
        return None
    state.follow(bots)
    return bots


def watch(state, recorder=None, every=5):
    while True:
        if follow(state) is not None and recorder:
            recorder.forget_ended(state.running)
        time.sleep(every)


JOINING = threading.Lock()  # one join at a time, whoever asks


def teams_link(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in TEAMS_HOSTS)


def short_link(native_id):
    """A short Teams link gives digits, which cannot be compared with the long link of the same meeting."""
    return not str(native_id).startswith("19:")


def calendar_twin(bot, title):
    """Whether a calendar's bot is most likely in the meeting of this name that has just started."""
    data = bot.get("data") or {}
    at = moment(data.get("scheduled_at"))
    return bool(title and data.get("calendar_uid") and short_link(bot["native_meeting_id"])
                and (data.get("title") or "").casefold() == title.casefold()
                and at is not None and abs(time.time() - at) <= SAME_TIME)


def why_not(bots, url, title=None):
    """Why no bot should be sent: "already" (one is in that meeting), "busy" (there are no more), or None."""
    if any(b["native_meeting_id"] in unquote(url) or calendar_twin(b, title) for b in bots):
        return "already"
    return "busy" if len(bots) >= CFG["max_meetings"] else None


def add_to_meeting(state, url, title=None):
    """Send the notetaker to a Teams meeting. Returns Vexa's (status, answer)."""
    status, data = vexa("POST", "/bots", {"meeting_url": url, "bot_name": CFG["bot_name"], "recording_enabled": False})
    if status < 300:
        state.joined(data, title)
    return status, data


def join_started(state, url, title=None):
    """Join a meeting that has just started: "joined", "already" (it is in it), "busy" or what went wrong."""
    with JOINING:
        try:
            bots = running_bots()
        except RuntimeError as e:
            return str(e)
        state.follow(bots)
        reason = why_not(bots, url, title)
        if reason:
            return reason
        if not teams_link(url):
            return "not a Teams link"
        status, data = add_to_meeting(state, url, title)
        return "joined" if status < 300 else str(data.get("detail") or f"Vexa answered {status}")


def vexa_or_raise(method, path, payload=None):
    status, data = vexa(method, path, payload)
    if status >= 300:
        raise RuntimeError(str(data.get("detail") or f"Vexa answered {status}"))
    return data


def planned_meetings():
    """Meetings Vexa means to join, soonest first. Vexa lists the furthest first, so every page is read."""
    found, offset = {}, 0
    while True:
        data = vexa_or_raise("GET", f"/meetings?status=scheduled&limit=100&offset={offset}")
        new = {m["id"]: m for m in data.get("meetings", []) if m["id"] not in found}
        found.update(new)
        offset += 100
        if not new or not data.get("has_more"):
            break
    return sorted((m for m in found.values() if m.get("status") == "scheduled"),
                  key=lambda m: (m.get("data") or {}).get("scheduled_at") or "")


def calendars():
    return vexa_or_raise("GET", "/user/calendars").get("calendars", [])


def private_meeting(privacy, data):
    """Whether what a calendar says about a meeting marks it private."""
    return privacy.title(data.get("title") or "") or any(
        privacy.person(email=a["email"]) for a in data.get("attendees") or [] if a.get("email"))


ARMING = threading.Lock()


def arm_calendar(state, privacy):
    """Decide meeting by meeting which of the calendar's ones are joined.

    Calendars are kept at auto_join false, so a meeting nobody has judged yet is not joined.
    """
    def patch(path, value):
        status, _ = vexa("PATCH", path, {"auto_join": value})
        if status >= 300 and status != 409:  # 409: a bot has that meeting already
            print(f"calendar: could not change what is joined ({status})", flush=True)

    with ARMING:
        connected = calendars()
        if not connected:
            return
        for calendar in connected:
            if calendar.get("auto_join") is not False:
                patch(f"/user/calendars/{quote(str(calendar['id']), safe='')}", False)
        for meeting in planned_meetings():
            if not meeting.get("native_meeting_id"):
                continue
            data = meeting.get("data") or {}
            title, at = data.get("title"), moment(data.get("scheduled_at"))
            twin = bool(title and at is not None and short_link(meeting["native_meeting_id"])
                        and state.went_by_itself(title, at))
            wanted = not twin and not private_meeting(privacy, data)
            if wanted != (data.get("auto_join") is not False):
                patch(f"/meetings/{int(meeting['id'])}", wanted)


def try_arming(state, privacy):
    try:
        arm_calendar(state, privacy)
    except Exception as e:  # the type only: a message could carry an address
        print(f"calendar: could not look at what will be joined ({type(e).__name__})", flush=True)


def keep_arming(state, privacy):
    while True:
        try_arming(state, privacy)
        time.sleep(ARM_EVERY)


def calendar_status(privacy=None):
    """Whether a calendar is connected, when it was last read, and the next meetings it will join."""
    connected = calendars()
    if not connected:
        return {"on": False}
    stamp = vexa_or_raise("GET", "/user/calendar/sync")
    upcoming, private = [], 0
    for m in planned_meetings():
        data = m.get("data") or {}
        if not m.get("native_meeting_id"):
            continue
        if privacy and private_meeting(privacy, data):
            private += 1
        elif data.get("auto_join") is not False:
            upcoming.append({"time": data.get("scheduled_at"), "title": data.get("title")})
    return {"on": True, "link": connected[0].get("ics_url_masked"), "checked": stamp.get("last_sync"),
            "error": stamp.get("last_error"), "next": upcoming[:8], "private": private}


def calendar_on(url):
    """Have Vexa read the meetings in this calendar. Returns an error to show, or None."""
    url = url.strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return "Paste the calendar's ICS link. It starts with https:// or webcal://."
    calendar_off()  # one calendar at a time
    vexa_or_raise("POST", "/user/calendars",
                  {"name": "Calendar", "ics_url": url, "auto_join": False, "bot_name": CFG["bot_name"]})
    vexa("POST", "/user/calendar/sync")  # read it now; if that fails, Vexa tries again by itself
    return None


def calendar_off():
    """Forget the calendar, and the joins already planned from it, which would otherwise still happen."""
    for calendar in calendars():
        vexa_or_raise("DELETE", f"/user/calendars/{quote(str(calendar['id']), safe='')}")
    for meeting in planned_meetings():
        vexa_or_raise("DELETE", f"/meetings/{int(meeting['id'])}")


def final_lines(meeting_id):
    """The rewritten transcript of a meeting that had Bangla in it, or None."""
    if not (CFG["data_dir"] and os.path.exists(final_path(meeting_id))):
        return None
    with open(final_path(meeting_id), encoding="utf-8") as f:
        return json.load(f)


def spoken(meeting_id):
    """One meeting's segments that have text, oldest first, or None if Vexa cannot give them.

    A meeting with Bangla in it has been rewritten, and that is then its only transcript."""
    final = final_lines(meeting_id)
    if final is not None:
        return [{"absolute_start_time": x["time"], "speaker": x["speaker"], "text": x["text"]} for x in final]
    status, data = vexa("GET", f"/transcripts/by-id/{meeting_id}")
    if status == 404:  # what Vexa says once a meeting's text has been deleted
        return []
    if status != 200:
        return None
    segments = sorted(data.get("segments", []), key=lambda s: s.get("start") or 0)
    return [s for s in segments if (s.get("text") or "").strip()]


def saved_lines(meeting_id):
    """One meeting's text as [{time, speaker, text}], oldest first, or None if Vexa cannot give it."""
    segments = spoken(meeting_id)
    if segments is None:
        return None
    return [{"time": s.get("absolute_start_time"), "speaker": s.get("speaker") or "Speaker", "text": s["text"].strip()}
            for s in segments]


def delete_transcript(meeting_id):
    """Remove every copy of one finished meeting's words. Returns (status, answer) for the panel."""
    status, data = vexa("DELETE", f"/meetings/{meeting_id}")
    if status == 409:
        return 409, {"detail": "That meeting is still going on. Delete it once it has ended."}
    if status >= 300:
        return status, {"detail": str(data.get("detail") or f"Vexa answered {status}")}
    if CFG["data_dir"]:
        audio = os.path.join(CFG["data_dir"], "audio", meeting_id)
        try:
            if os.path.isdir(audio):
                shutil.rmtree(audio)
            for path in (final_path(meeting_id), final_path(meeting_id) + ".tmp"):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(path)
        except OSError:
            return 500, {"detail": "Only part of it could be deleted. Press Delete again."}
    return 200, {"ok": True}


def all_meetings():
    """Every meeting Vexa knows of, without their text."""
    found, offset = {}, 0
    while True:
        status, data = vexa("GET", f"/meetings?limit=100&offset={offset}")
        if status != 200:
            raise RuntimeError(data.get("detail", f"Vexa answered {status}"))
        new = {m["id"]: m for m in data.get("meetings", []) if m["id"] not in found}
        found.update(new)
        offset += 100
        if len(new) < 100:
            return list(found.values())


def saved_meetings():
    """Every meeting that has text, newest first."""
    out = []
    for m in all_meetings():
        if not m.get("start_time"):  # the bot never got in
            continue
        lines = saved_lines(m["id"])
        if lines is None:
            raise RuntimeError("Vexa could not give one of the transcripts")
        pending = being_checked(m["id"])
        if lines or pending:
            out.append({"id": m["id"], "start": m["start_time"], "lines": len(lines), "pending": pending,
                        "rewritten": final_lines(m["id"]) is not None})
    return sorted(out, key=lambda m: m["start"], reverse=True)


def finished_meetings(state):
    """Every meeting that is over, as deploy/archive.py wants them. Raises RuntimeError if Vexa cannot say."""
    meetings, running = all_meetings(), {b["native_meeting_id"] for b in running_bots()}
    out = []
    for m in meetings:
        began = moment(m.get("start_time"))
        if began is None or m.get("native_meeting_id") in running:
            continue
        if m.get("status") not in ("completed", "failed") and not m.get("end_time"):
            continue
        out.append({"id": m["id"], "began": began, "ended": moment(m.get("end_time")),
                    "title": state.title(m["id"]) or (m.get("data") or {}).get("title"),
                    "waiting": being_checked(m["id"])})
    return out


def as_text(lines, minutes_east):
    """(file name, contents) of a transcript, with times in the reader's time zone."""
    zone = timezone(timedelta(minutes=minutes_east))

    def local(stamp):
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(zone) if stamp else None

    first = next((t for t in (local(x["time"]) for x in lines) if t), None)
    head, name = "Meeting transcript", "meeting.txt"
    if first:
        offset = first.strftime("%z")
        head = f"Meeting of {first.day} {first:%B %Y, %H:%M} (UTC{offset[:3]}:{offset[3:]})"
        name = f"meeting-{first:%Y-%m-%d-%H%M}.txt"
    body = []
    for x in lines:
        at = local(x["time"])
        body.append(f"[{at:%H:%M:%S}] {x['speaker']}: {x['text']}" if at else f"{x['speaker']}: {x['text']}")
    return name, "\n".join([head, ""] + body) + "\n"


def cortex_on():
    """Whether finished meetings are sent to Cortex: only with its address, its token and CORTEX_NOTICE=confirmed.

    CORTEX_NOTICE=confirmed is the operator's statement that the people in these meetings are told about, and have
    authorised, transcription and processing. Without it no meeting leaves the notetaker.
    """
    return bool(CFG["cortex_url"] and CFG["cortex_token"]) and CFG["cortex_notice"] == "confirmed"


def moment(stamp):
    """Seconds since 1970 for an ISO time from Vexa (UTC unless it says otherwise), or None."""
    try:
        at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp()


def as_vtt(segments, began):
    """A transcript as WEBVTT with one cue per line, timed from the moment the meeting began."""
    def number(x):
        return x if isinstance(x, (int, float)) and math.isfinite(x) else None

    def clean(text):  # one line, and nothing in it can be read as markup or as the next cue
        return html.escape(" ".join(text.split()), quote=False)

    def stamp(ms):
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"

    cues, clock = [], 0.0
    for s in segments:
        absolute, start, end = moment(s.get("absolute_start_time")), number(s.get("start")), number(s.get("end"))
        at = absolute - began if absolute is not None else start if start is not None else clock
        at = max(0.0, at)
        length = end - start if start is not None and end is not None and end > start else 1.0
        clock = at + length
        first = round(at * 1000)
        cues.append((first, max(first + 1, round(clock * 1000)),
                     f"<v {clean(s.get('speaker') or '') or 'Speaker'}>{clean(s['text'])}"))
    body = [f"{stamp(a)} --> {stamp(b)}\n{said}" for a, b, said in sorted(cues, key=lambda c: c[0])]
    return "\n\n".join(["WEBVTT"] + body) + "\n"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect must not carry the token elsewhere, or turn a POST into a GET that looks like success."""

    def redirect_request(self, *args):
        return None


def to_cortex(meeting_id, began, segments):
    """Hand one meeting to Cortex and return the HTTP status."""
    when = datetime.fromtimestamp(began, timezone.utc)
    meeting = {"title": f"Teams meeting {when:%Y-%m-%d %H:%M} UTC", "text": as_vtt(segments, began),
               "participants": [], "kind": "meeting", "consent": True, "occurred": when.isoformat(),
               # Vexa numbers meetings from 1 again if its database is made anew, so the start time is part of the id.
               "external_id": f"{meeting_id}-{int(began)}", "source": "notetaker"}
    headers = {"Authorization": f"Bearer {CFG['cortex_token']}", "Content-Type": "application/json"}
    return call("POST", CFG["cortex_url"] + "/api/ingest/text", json.dumps(meeting).encode(), headers,
                timeout=30, opener=urllib.request.build_opener(NoRedirect).open)[0]


class Outbox:
    """Finished meetings on their way to Cortex, and a record on disk of what became of them.

    Only meetings that began after sending was switched on are sent. Starting with it off forgets that time,
    so meetings held while it is off are never sent later.
    """

    def __init__(self, path, on):
        self.path, self.since, self.done = path, None, {}  # done: id -> [began, "sent", "refused" or "empty"]
        self.seen, self.later = {}, {}  # id -> (text, unchanged looks) and id -> (not before, gap)
        try:
            with open(path) as f:
                saved = json.load(f)
            self.since, self.done = saved["since"], saved["done"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            pass  # no record, or an unreadable one: start from now
        if on != (self.since is not None):
            self.since = time.time() if on else None
            self._save()

    def _save(self):
        with open(self.path + ".tmp", "w") as f:
            json.dump({"since": self.since, "done": self.done}, f)
        os.replace(self.path + ".tmp", self.path)

    def outcome(self, meeting_id, began=None):
        """What became of a meeting, or None. With began, only if it is the meeting that started then."""
        started, outcome = self.done.get(str(meeting_id), [None, None])
        return outcome if began is None or began == started else None

    def _finish(self, key, began, outcome):
        self.done[key] = [began, outcome]
        self.seen.pop(key, None)
        self.later.pop(key, None)
        while len(self.done) > REMEMBERED:  # what is forgotten must not be sent again, so move the start line up
            oldest = min(self.done, key=lambda k: self.done[k][0])
            self.since = max(self.since, self.done.pop(oldest)[0])
        self._save()

    def _retry(self, key, now):
        gap = min(self.later.get(key, (0, LOOK_EVERY / 2))[1] * 2, LONGEST_GAP)
        self.later[key] = (now + gap, gap)

    def look(self, now=None):
        """Send every meeting that is finished and whose text has stopped growing."""
        now = now or time.time()
        meetings, bots = all_meetings(), running_bots()
        going = {b["native_meeting_id"] for b in bots}
        for m in meetings:
            key, began = str(m["id"]), moment(m.get("start_time"))
            if began is None or began <= self.since or self.outcome(key, began):
                continue
            if m.get("native_meeting_id") in going:
                self.seen.pop(key, None)
                continue
            if being_checked(key):  # wait for the transcript it will end up with
                continue
            if m.get("status") not in ("completed", "failed") and not m.get("end_time"):
                continue
            if now < self.later.get(key, (0, 0))[0]:
                continue
            try:
                self._offer(key, began, now)
            except Exception as e:  # one odd meeting must not hold up the others
                self._retry(key, now)
                print(f"cortex: meeting {key} not sent ({type(e).__name__}), will try again", flush=True)

    def _offer(self, key, began, now):
        segments = spoken(key)
        if segments is None:
            return self._retry(key, now)
        text = [(s.get("speaker"), s["text"]) for s in segments]
        before, looks = self.seen.get(key, (None, 0))
        looks = looks + 1 if before == text else 0
        self.seen[key] = (text, looks)
        if not segments:
            if looks >= EMPTY_LOOKS:
                self._finish(key, began, "empty")
        elif looks:
            status = to_cortex(key, began, segments)
            if 200 <= status < 300:
                self._finish(key, began, "sent")
                print(f"cortex: meeting {key} sent", flush=True)
            # A wrong token or address is for the operator to put right, so it does not count as a refusal.
            elif 400 <= status < 500 and status not in (401, 403, 404, 405, 408, 429):
                self._finish(key, began, "refused")
                print(f"cortex: meeting {key} refused ({status})", flush=True)
            else:
                self._retry(key, now)
                print(f"cortex: meeting {key} not sent ({status}), will try again", flush=True)

    def run(self):
        while True:
            try:
                self.look()
            except Exception as e:  # the type only: a message could carry an address
                print(f"cortex: could not look for finished meetings ({type(e).__name__})", flush=True)
            time.sleep(LOOK_EVERY)


class Base(BaseHTTPRequestHandler):
    def reply(self, status, body, ctype="application/json", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     *extra):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def log_message(self, *args):
        pass  # request logs would carry meeting links


class Relay(Base):
    def do_GET(self):
        self.reply(200, {"status": "ok"})

    def do_POST(self):
        arrived, body, state = time.time(), self.body(), self.server.state
        expected = f"Bearer {CFG['relay_token']}"
        if not hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
            return self.reply(401, {"detail": "bad token"})
        tagged = re.fullmatch(r"/m/(\d+)(/.*)", self.path)  # which meeting's bot sent it
        number, path = (str(int(tagged[1])), tagged[2]) if tagged else (None, self.path)
        meeting_id, keys = state.hearing(number, arrived)
        if state.paused(keys):
            return self.reply(200, empty_result())
        self.keep(body, arrived, meeting_id, state)
        content_type = self.headers.get("Content-Type", "")
        status, raw = call("POST", CFG["whisper"] + path, with_hints(body, content_type),
                           {"Content-Type": content_type}, timeout=120)
        if status != 200:
            return self.reply(status, raw)
        # Asked again: paused while Whisper was working keeps what was said before the pause.
        self.reply(200, strip_paused(without_noise(json.loads(raw)), arrived, audio_seconds(body), state.spans(keys)))

    def keep(self, body, arrived, meeting_id, state):
        recorder = self.server.recorder
        pcm = pcm_of(body) if recorder and meeting_id else None
        if not pcm:
            return
        try:
            recorder.add(meeting_id, silence_pauses(pcm, arrived, state.spans([meeting_id])), arrived)
        except OSError as e:  # a full disk must not stop the live transcript
            print("could not keep audio:", e, flush=True)


class Panel(Base):
    def authed(self):
        if self.headers.get("X-Forwarded-Proto") == "http":  # never ask for the password unencrypted
            host = self.headers.get("Host", "")
            self.reply(301, {"detail": "use https"}, extra=[("Location", f"https://{host}{self.path}")])
            return False
        expected = "Basic " + base64.b64encode(f"{CFG['user']}:{CFG['password']}".encode()).decode()
        if hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
            return True
        self.reply(401, {"detail": "sign in"}, extra=[("WWW-Authenticate", 'Basic realm="Notetaker"')])
        return False

    def do_GET(self):
        if not self.authed():
            return
        url = urlsplit(self.path)
        if url.path == "/":
            return self.reply(200, PAGE.encode(), "text/html; charset=utf-8")
        if url.path == "/api/microsoft":
            org = getattr(self.server, "org", None)
            return self.reply(200, org.status()) if org else self.reply(404, {"detail": "not found"})
        if url.path == "/api/archive":
            archive = getattr(self.server, "archive", None)
            return self.reply(200, archive.status()) if archive else self.reply(404, {"detail": "not found"})
        if url.path == "/api/calendar":
            try:
                return self.reply(200, calendar_status(getattr(self.server, "privacy", None)))
            except RuntimeError as e:
                return self.reply(502, {"detail": str(e)})
        if url.path == "/api/meetings":
            try:
                meetings = saved_meetings()
            except RuntimeError as e:
                return self.reply(502, {"detail": str(e)})
            outbox = getattr(self.server, "outbox", None)  # only there when sending is on
            for m in meetings if outbox else []:
                outcome = outbox.outcome(m["id"], moment(m["start"]))
                if outcome in ("sent", "refused"):
                    m["cortex"] = outcome
            archive = getattr(self.server, "archive", None)
            stored = archive.calls() if archive else {}
            for m in meetings:
                entry = stored.get(str(m["id"]))  # Vexa may use a number again, so the start must agree too
                if entry and int(entry["began"]) == int(moment(m["start"]) or 0):
                    m["archive"] = entry
            return self.reply(200, {"meetings": meetings})
        one = re.fullmatch(r"/api/meetings/(\d+)(\.txt)?", url.path)
        if one:
            return self.transcript(one[1], bool(one[2]), url.query)
        if url.path == "/api/private":
            privacy = getattr(self.server, "privacy", None)
            return self.reply(200, privacy.status()) if privacy else self.reply(404, {"detail": "not found"})
        if self.path != "/api/state":
            return self.reply(404, {"detail": "not found"})
        self.reply(200, self.now())

    def now(self):
        """What the page shows of the meetings going on. "meeting" stays: the deploy script reads it."""
        state = self.server.state
        out = {"meeting": None, "meetings": [], "max": CFG["max_meetings"], "error": None,
               "audio_age": state.audio_age()}
        try:
            bots = running_bots()
        except RuntimeError as e:
            out["error"] = str(e)
            return out
        state.follow(bots)
        out["meeting"] = bots[0]["native_meeting_id"] if bots else None
        for bot in bots:
            number = bot.get("id")
            status, data = vexa("GET", f"/transcripts/by-id/{number}")
            out["meetings"].append({
                "id": number, "title": state.title(number), "start": bot.get("start_time"),
                "paused": state.paused([str(number)]), "audio_age": state.audio_age(number),
                "segments": [{"speaker": s.get("speaker"), "text": s.get("text")}
                             for s in data.get("segments", [])] if status == 200 else []})
        return out

    def private(self, raw):
        privacy = getattr(self.server, "privacy", None)
        if not privacy:
            return self.reply(404, {"detail": "not found"})
        try:
            asked = json.loads(raw)
            words, people = asked["words"], asked["people"]
            if not all(isinstance(x, list) and all(isinstance(e, str) for e in x) for x in (words, people)):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"detail": "Those are not two lists."})
        problem = privacy.save(words, people)
        if problem:
            return self.reply(400, {"detail": problem})
        try_arming(self.server.state, privacy)
        self.reply(200, {"ok": True})

    def control(self, raw):
        """Pause, Resume or Leave, for the meeting named or, without a name, for all (Leave: for the only one)."""
        state, action = self.server.state, self.path.rsplit("/", 1)[1]
        try:
            number = json.loads(raw or b"{}").get("id")
        except (ValueError, AttributeError):
            return self.reply(400, {"detail": "That request could not be read."})
        unknown = {"detail": "The notetaker is not in that meeting."}
        if number is not None and type(number) is not int:
            return self.reply(404, unknown)
        try:
            bots, problem = running_bots(), None
            state.follow(bots)  # a pause belongs to the meetings running now, even one just joined from the calendar
        except RuntimeError as e:
            bots, problem = None, str(e)
        if action != "leave":  # works also while Vexa cannot be asked
            if number is not None and not (state.known(number) if bots is None
                                           else any(b.get("id") == number for b in bots)):
                return self.reply(404, unknown)
            (state.pause if action == "pause" else state.resume)(number)
            return self.reply(200, {"ok": True})
        if bots is None:
            return self.reply(502, {"detail": problem})
        if number is None:
            if len(bots) != 1:
                return self.reply(409, {"detail": "Say which meeting to leave." if bots
                                        else "The notetaker is not in a meeting."})
            chosen = bots
        else:
            chosen = [b for b in bots if b.get("id") == number]
            if not chosen:
                return self.reply(404, unknown)
        self.reply(*vexa("DELETE", f"/bots/teams/{quote(chosen[0]['native_meeting_id'], safe='')}"))

    def microsoft(self, raw):
        org = getattr(self.server, "org", None)
        if not org:
            return self.reply(404, {"detail": "not found"})
        if self.path == "/api/microsoft/disconnect":
            org.disconnect()
            return self.reply(200, {"ok": True})
        try:
            asked = json.loads(raw)
            problem = org.connect(str(asked["tenant"]), str(asked["client"]), str(asked["secret"]))
        except (ValueError, KeyError, TypeError):
            problem = "Fill in all three boxes."
        self.reply(400 if problem else 200, {"detail": problem} if problem else {"ok": True})

    def archiving(self, raw):
        archive = getattr(self.server, "archive", None)
        if not archive:
            return self.reply(404, {"detail": "not found"})
        try:
            if self.path == "/api/archive/disconnect":
                problem = archive.disconnect()
            elif self.path == "/api/archive/connect":
                wrong = "Fill in the boxes."
                asked = json.loads(raw)
                given = [asked[k] for k in ("tenant", "client", "secret", "site", "alert", "zone")]
                if not all(isinstance(x, str) for x in given):
                    raise TypeError
                problem = archive.connect(*given, asked.get("told"))
            elif self.path == "/api/archive/candidates":
                wrong = "Send the list as text."
                text = json.loads(raw)["text"]
                if not isinstance(text, str):
                    raise TypeError
                problem = archive.set_candidates(text)
            else:
                wrong = "Choose a candidate."
                asked = json.loads(raw)
                name, yes = asked["name"], asked["yes"]
                if not isinstance(name, str) or not isinstance(yes, bool):
                    raise TypeError
                problem = archive.decide(self.path.split("/")[3], name, yes)
        except (ValueError, KeyError, TypeError):
            problem = wrong
        except OSError:
            return self.reply(500, {"detail": "It could not be written to disk. Try again."})
        self.reply(400 if problem else 200, {"detail": problem} if problem else {"ok": True})

    def calendar(self, raw):
        try:
            if self.path == "/api/calendar/off":
                calendar_off()
            else:
                try:
                    url = str(json.loads(raw).get("url", ""))
                except (ValueError, AttributeError):
                    url = ""
                problem = calendar_on(url)
                if problem:
                    return self.reply(400, {"detail": problem})
                privacy = getattr(self.server, "privacy", None)
                if privacy:
                    try_arming(self.server.state, privacy)
        except RuntimeError as e:
            return self.reply(502, {"detail": str(e)})
        self.reply(200, {"ok": True})

    def transcript(self, meeting_id, download, query):
        lines = saved_lines(meeting_id)
        if not lines:
            return self.reply(404, {"detail": "No transcript for that meeting."})
        if not download:
            return self.reply(200, {"lines": lines})
        try:
            minutes_east = max(-840, min(840, int(parse_qs(query)["tz"][0])))
        except (KeyError, ValueError):
            minutes_east = 0
        name, text = as_text(lines, minutes_east)
        self.reply(200, text.encode(), "text/plain; charset=utf-8",
                   [("Content-Disposition", f'attachment; filename="{name}"')])

    def do_POST(self):
        if not self.authed():
            return
        if self.headers.get("X-Panel") != "1":  # blocks forms posted from other sites
            return self.reply(403, {"detail": "forbidden"})
        state, raw = self.server.state, self.body()
        if self.path in ("/api/pause", "/api/resume", "/api/leave"):
            return self.control(raw)
        if self.path == "/api/private":
            return self.private(raw)
        if self.path in ("/api/calendar", "/api/calendar/off"):
            return self.calendar(raw)
        if self.path in ("/api/microsoft/connect", "/api/microsoft/disconnect"):
            return self.microsoft(raw)
        if (self.path in ("/api/archive/connect", "/api/archive/disconnect", "/api/archive/candidates")
                or re.fullmatch(r"/api/meetings/\d+/candidate", self.path)):
            return self.archiving(raw)
        gone = re.fullmatch(r"/api/meetings/(\d+)/delete", self.path)
        if gone:
            status, answer = delete_transcript(gone[1])
            archive = getattr(self.server, "archive", None)
            if status == 200 and archive:
                try:
                    archive.forget(gone[1])
                except OSError:
                    return self.reply(500, {"detail": "Only part of it could be deleted. Press Delete again."})
            return self.reply(status, answer)
        if self.path != "/api/join":
            return self.reply(404, {"detail": "not found"})
        try:
            url = json.loads(raw).get("meeting_url", "").strip()
            teams = teams_link(url)
        except (ValueError, AttributeError):
            return self.reply(400, {"detail": "That is not a meeting link."})
        if not teams:
            return self.reply(400, {"detail": "Paste a Microsoft Teams meeting link."})
        with JOINING:
            try:
                bots = running_bots()  # it may have joined by itself a moment ago
            except RuntimeError as e:
                return self.reply(502, {"detail": str(e)})
            state.follow(bots)
            reason = why_not(bots, url)  # the private lists do not apply: pasting a link is a person's choice
            if reason == "already":
                return self.reply(409, {"detail": "The notetaker is already in that meeting."})
            if reason:
                most = CFG["max_meetings"]
                return self.reply(409, {"detail": "The notetaker can be in one meeting at a time. Leave it first."
                                        if most == 1 else
                                        f"The notetaker can be in {most} meetings at once, and is. Leave one first."})
            status, data = add_to_meeting(state, url)
        self.reply(status, data)


PAGE = """<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Skarion Notetaker</title>
<style>
 :root{color-scheme:light dark;background:Canvas;color:CanvasText}
 body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}
 input{width:100%;box-sizing:border-box;padding:.6rem;font:inherit}
 button{font:inherit;padding:.5rem 1rem;margin:.5rem .5rem 0 0}
 .log p,#past p{margin:.4rem 0}
 .log{max-height:16rem;overflow:auto;overflow-wrap:anywhere;margin-top:.75rem;padding:0 .6rem;
  border:1px solid color-mix(in srgb,CanvasText 20%,transparent)}
 .log:empty{display:none}
 .meeting{border-top:1px solid color-mix(in srgb,CanvasText 20%,transparent);margin-top:1.25rem}
 .meeting h2{margin:.75rem 0 0;overflow-wrap:anywhere}
 .meeting p{margin:.25rem 0}
 textarea{display:block;width:100%;box-sizing:border-box;padding:.6rem;font:inherit}
 h2{font-size:1.2rem;margin-top:2rem}
 #past{list-style:none;padding:0}
 #past li{display:flex;flex-wrap:wrap;align-items:baseline;gap:.25rem 1rem;padding:.6rem 0;
  border-top:1px solid color-mix(in srgb,CanvasText 20%,transparent)}
 #past details{flex:1 1 16rem}
 #past small{flex-basis:100%}
 #past button{margin:0;padding:.1rem .6rem}
 summary{cursor:pointer}
 label{display:block;margin-top:.6rem}
 input[type=checkbox]{width:auto;margin-right:.5rem}
 pre{white-space:pre-wrap;overflow-wrap:anywhere}
 #past .filed{flex-basis:100%;display:flex;flex-wrap:wrap;align-items:center;gap:.4rem 1rem}
 #past .filed input{width:12rem;max-width:100%;padding:.1rem .4rem}
</style>
<h1>Notetaker</h1>
<label for="url">Teams meeting link</label>
<input id="url" type="url" placeholder="https://teams.microsoft.com/...">
<div><button id="join">Add to meeting</button></div>
<p id="status" role="status"></p><p id="msg" role="alert"></p>
<p id="live-note" hidden>The live text is English only. Bangla is written properly a few minutes after the meeting.</p>
<div id="meetings"></div>
<h2>Join meetings automatically</h2>
<div id="ms-setup" hidden>
 <p>The notetaker can join every meeting anyone in your organisation starts, also with Meet now. That takes an app
 in your Microsoft 365, approved once by an administrator. It lets this server read everyone&rsquo;s Teams chats,
 where it only looks for a meeting starting. Tell your people first.</p>
 <ol>
  <li>On <a href="https://entra.microsoft.com" target="_blank" rel="noopener">entra.microsoft.com</a> open
   App registrations, New registration. Name it Skarion Notetaker, for this organization only, and Register.</li>
  <li>API permissions, Add a permission, Microsoft Graph, <b>Application</b> permissions: tick Chat.Read.All
   and User.Read.All, add them, then press Grant admin consent.</li>
  <li>Certificates &amp; secrets, New client secret. Copy its <b>Value</b> at once.</li>
  <li>Overview: copy the two IDs. Paste all three here.</li>
 </ol>
 <label for="ms-tenant">Directory (tenant) ID</label>
 <input id="ms-tenant" autocomplete="off">
 <label for="ms-client">Application (client) ID</label>
 <input id="ms-client" autocomplete="off">
 <label for="ms-secret">Client secret value (keep it private)</label>
 <input id="ms-secret" type="password" autocomplete="off">
 <button id="ms-connect">Turn on</button>
</div>
<div id="ms-running" hidden>
 <p id="ms-state"></p>
 <p id="ms-last"></p>
 <button id="ms-off">Turn off</button>
</div>
<p id="ms-msg" role="alert"></p>
<details id="cal-box">
<summary>Also join meetings on your calendar, such as ones another company runs</summary>
<div id="cal-setup" hidden>
 <p>Paste your calendar&rsquo;s ICS link, and the notetaker joins every meeting in it that has a meeting link.
 In Outlook on the web: Settings, Calendar, Shared calendars, Publish a calendar, choose
 &ldquo;Can view all details&rdquo;, Publish, then copy the ICS link.</p>
 <label for="cal-url">Calendar link (keep it private: anyone with it can read your calendar)</label>
 <input id="cal-url" type="password" autocomplete="off" placeholder="https://outlook.office365.com/...calendar.ics">
 <button id="cal-on">Turn on</button>
</div>
<div id="cal-running" hidden>
 <p id="cal-state"></p>
 <ul id="cal-next"></ul>
 <button id="cal-off">Turn off</button>
</div>
</details>
<h2>Save calls to SharePoint</h2>
<p id="ar-state" hidden></p>
<div id="ar-running" hidden>
 <button id="ar-change">Change details</button>
 <button id="ar-off">Turn off</button>
</div>
<div id="ar-setup" hidden>
 <p>Every finished call can be saved to one SharePoint site: its recording and its text in a folder under
 Calls, and a link to that folder under Candidates for each candidate it is about. That takes a second app
 in your Microsoft 365, which may write to that one site and nothing else.</p>
 <p><b>Pick a site only the right people can open: everyone who can open it can hear the calls.</b></p>
 <ol>
  <li>On <a href="https://entra.microsoft.com" target="_blank" rel="noopener">entra.microsoft.com</a> open
   App registrations, New registration. Name it Skarion Call Storage (a separate app: it needs only this),
   for this organization only, and Register.</li>
  <li>API permissions, Add a permission, Microsoft Graph, <b>Application</b> permissions: tick Sites.Selected,
   add it, then press Grant admin consent.</li>
  <li>Give the app write access to the one site. An administrator who is a member of it opens
   <a href="https://developer.microsoft.com/graph/graph-explorer" target="_blank" rel="noopener">Graph
   Explorer</a>, signs in and consents to Sites.FullControl.All. First run this, with your site in it,
   and copy the id from the answer:
   <pre>GET https://graph.microsoft.com/v1.0/sites/yourcompany.sharepoint.com:/sites/YourSite</pre>
   Then run this, with that id, and the app&rsquo;s Application (client) ID in place of APP ID:
   <pre>POST https://graph.microsoft.com/v1.0/sites/{id}/permissions

{"roles":["write"],"grantedToIdentities":[{"application":{"id":"APP ID",
"displayName":"Skarion Call Storage"}}]}</pre></li>
  <li>Certificates &amp; secrets, New client secret. Copy its <b>Value</b> at once.</li>
  <li>Paste the app&rsquo;s two IDs (on its Overview), the secret and the site&rsquo;s link here.</li>
 </ol>
 <label for="ar-tenant">Directory (tenant) ID</label>
 <input id="ar-tenant" autocomplete="off">
 <label for="ar-client">Application (client) ID</label>
 <input id="ar-client" autocomplete="off">
 <label for="ar-secret">Client secret value (keep it private)</label>
 <input id="ar-secret" type="password" autocomplete="off">
 <label for="ar-site">SharePoint site link</label>
 <input id="ar-site" type="url" placeholder="https://yourcompany.sharepoint.com/sites/Recruiting">
 <label for="ar-alert">Teams alert link (optional)</label>
 <input id="ar-alert" type="password" autocomplete="off">
 <small>Says when calls are not being saved. In Teams, pick a channel, then Workflows,
 &ldquo;When a Teams webhook request is received&rdquo;, and copy the link.</small>
 <label><input id="ar-told" type="checkbox">The people in our meetings are told they are recorded and stored</label>
 <button id="ar-connect">Turn on</button>
</div>
<p id="ar-msg" role="alert"></p>
<details>
<summary>Candidates</summary>
<p>One per line: &ldquo;Name, other spelling&rdquo;. A full name in the meeting&rsquo;s title or among the speakers
files the call by itself; anything less certain waits for you under Saved transcripts.</p>
<label for="ar-names">Candidates, one per line</label>
<textarea id="ar-names" rows="6"></textarea>
<button id="ar-save">Save list</button>
<p id="ar-saved" role="status"></p>
</details>
<datalist id="ar-listed"></datalist>
<div id="private" hidden>
<h2>Meetings it never joins by itself</h2>
<label for="private-words">Words in the title (one per line)</label>
<textarea id="private-words" rows="6"></textarea>
<label for="private-people">People or departments (one email address or department name per line)</label>
<textarea id="private-people" rows="4"></textarea>
<button id="private-save">Save</button>
<p id="private-msg" role="alert"></p>
<p><small>It judges by the title, by who starts or organises a meeting and who is in its chat. A Meet now without a
title has no title to judge. From a calendar link mostly only the title is known. A link you paste above is always
joined. Anyone in a meeting can still remove the notetaker from it.</small></p>
</div>
<h2>Saved transcripts</h2>
<p id="past-note">Loading&hellip;</p>
<p id="past-msg" role="alert"></p>
<ul id="past"></ul>
<script>
const $ = id => document.getElementById(id);
async function post(path, body) {
  $('msg').textContent = '';
  const r = await fetch(path, {method:'POST', headers:{'X-Panel':'1'}, body: body && JSON.stringify(body)});
  if (!r.ok) $('msg').textContent = String((await r.json()).detail || r.status);
  refresh();
  loadSaved();
  loadCalendar();
  return r.ok;
}
function line(x) {
  const p = document.createElement('p');
  p.textContent = (x.speaker || 'Speaker') + ': ' + x.text;
  return p;
}
function say(el, text) {  // only on a change, so that nothing flickers or is read out again
  if (el.textContent !== text) el.textContent = text;
}
function able(button, on) {
  if (button.disabled === on) button.disabled = !on;
}
const shown = new Map();  // meeting id -> its block on the page
function block(id) {
  const make = tag => document.createElement(tag);
  const b = {box: make('section'), title: make('h2'), state: make('p'), log: make('div')};
  b.box.className = 'meeting';
  b.log.className = 'log';
  b.log.tabIndex = 0;
  b.state.setAttribute('role', 'status');
  b.box.append(b.title, b.state);
  for (const [action, label] of [['pause', 'Pause'], ['resume', 'Resume'], ['leave', 'Leave meeting']]) {
    const button = b[action] = make('button');
    button.textContent = label;
    button.onclick = async () => {
      const held = document.activeElement === button;
      const ok = await post('/api/' + action, {id});
      // the pressed button goes grey, so hand the keyboard to its opposite
      const next = {pause: b.resume, resume: b.pause}[action];
      if (ok && held && next) { next.disabled = false; next.focus(); }
    };
    b.box.append(button);
  }
  b.box.append(b.log);
  $('meetings').append(b.box);
  return b;
}
function show(b, m) {
  const since = m.start
    ? ', since ' + new Date(m.start).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'}) : '';
  const name = m.title || 'Meeting without a title' + since;
  say(b.title, name);
  for (const [el, verb] of [[b.pause, 'Pause'], [b.resume, 'Resume'], [b.leave, 'Leave'], [b.log, 'Live text of']]) {
    if (el.getAttribute('aria-label') !== verb + ' ' + name) el.setAttribute('aria-label', verb + ' ' + name);
  }
  let text = m.paused ? 'In the meeting. PAUSED, nothing is being transcribed.'
    : 'In the meeting (if it is waiting in the lobby, click Admit in Teams).';
  if (!m.paused && m.audio_age !== null && m.audio_age < 30) text += ' Transcribing.';
  say(b.state, text);
  able(b.pause, !m.paused);
  able(b.resume, m.paused);
  const atEnd = b.log.scrollHeight - b.log.scrollTop - b.log.clientHeight < 8;
  let changed = false;
  m.segments.forEach((x, i) => {
    const p = line(x), old = b.log.children[i];
    if (!old) b.log.append(p);
    else if (old.textContent !== p.textContent) old.textContent = p.textContent;
    else return;
    changed = true;
  });
  while (b.log.children.length > m.segments.length) b.log.lastChild.remove();
  if (atEnd && changed) b.log.scrollTop = b.log.scrollHeight;
}
async function refresh() {
  const s = await (await fetch('/api/state')).json();
  if (s.error) {  // what is on the page stays, its Pause buttons still work
    say($('status'), 'Problem: ' + s.error);
    able($('join'), true);
    return;
  }
  const here = new Set(s.meetings.map(m => m.id));
  for (const [id, b] of shown) if (!here.has(id)) { b.box.remove(); shown.delete(id); }
  for (const m of s.meetings) {
    if (!shown.has(m.id)) shown.set(m.id, block(m.id));
    show(shown.get(m.id), m);
  }
  say($('status'), !s.meetings.length ? 'Not in a meeting.'
    : s.max > 1 ? `In ${s.meetings.length} of at most ${s.max} meetings at once.` : '');
  able($('join'), s.meetings.length < s.max);
  $('live-note').hidden = !s.meetings.length;
}
async function loadPrivate() {
  const r = await fetch('/api/private');
  if (!r.ok) return;
  const p = await r.json();
  $('private').hidden = false;
  $('private-words').value = p.words.join('\\n');
  $('private-people').value = p.people.join('\\n');
  say($('private-msg'), p.error ? 'Problem: ' + p.error : '');
}
$('private-save').onclick = async () => {
  const lines = id => $(id).value.split('\\n').map(x => x.trim()).filter(x => x);
  say($('private-msg'), 'Saving\u2026');
  const r = await fetch('/api/private', {method:'POST', headers:{'X-Panel':'1'},
    body: JSON.stringify({words: lines('private-words'), people: lines('private-people')})});
  if (!r.ok) return say($('private-msg'), String((await r.json()).detail || r.status));
  await loadPrivate();
  if (!$('private-msg').textContent) say($('private-msg'), 'Saved.');
  loadCalendar();
};
loadPrivate();
async function showLines(box, id) {
  const r = await fetch('/api/meetings/' + id);
  if (r.ok) box.replaceChildren(...(await r.json()).lines.map(line));
}
async function drop(m, when, button) {
  const sent = (m.cortex === 'sent' ? ' The copy sent to Cortex stays there.' : '')
    + (m.archive?.url ? ' The copy in SharePoint stays there.' : '');
  if (!confirm(`Delete the transcript of ${when}? This cannot be undone.${sent}`)) return;
  button.disabled = true;
  const r = await fetch(`/api/meetings/${m.id}/delete`, {method:'POST', headers:{'X-Panel':'1'}});
  $('past-msg').textContent = r.ok ? '' : String((await r.json()).detail || r.status);
  button.disabled = false;
  loadSaved();
}
async function decide(id, name, yes) {
  const r = await fetch(`/api/meetings/${id}/candidate`,
    {method:'POST', headers:{'X-Panel':'1'}, body: JSON.stringify({name, yes})});
  $('past-msg').textContent = r.ok ? '' : String((await r.json()).detail || r.status);
  if (r.ok) { loadSaved(); loadArchive(); setTimeout(loadSaved, 3000); }  // the links are made just after
  return r.ok;
}
function button(text, label, act) {
  const b = document.createElement('button');
  b.textContent = text;
  b.setAttribute('aria-label', label);
  b.onclick = act;
  return b;
}
function span(...parts) {
  const s = document.createElement('span');
  s.append(...parts);
  return s;
}
function storage(m, when) {
  const a = m.archive, row = document.createElement('div'), input = document.createElement('input');
  row.className = 'filed';
  if (a.url && a.url.startsWith('https://')) {
    const open = document.createElement('a');
    open.href = a.url;
    open.target = '_blank';
    open.rel = 'noopener';
    open.textContent = 'Open in SharePoint';
    row.append(open);
  }
  if (a.saving) row.append(span('Saving to SharePoint\u2026'));
  if (a.url && !a.audio) row.append(span('no audio'));
  for (const name of a.filed) row.append(span(`Filed under: ${name} `,
    button('Remove', `Remove ${name} from the call of ${when}`, () => decide(m.id, name, false))));
  for (const name of a.maybe) row.append(span(`About ${name}? `,
    button('Yes', `Yes, the call of ${when} is about ${name}`, () => decide(m.id, name, true)), ' ',
    button('No', `No, the call of ${when} is not about ${name}`, () => decide(m.id, name, false))));
  const add = async () => {
    const name = input.value.trim();
    if (name && await decide(m.id, name, true)) input.value = '';
  };
  input.dataset.id = m.id;
  input.setAttribute('list', 'ar-listed');
  input.setAttribute('aria-label', `Candidate to file the call of ${when} under`);
  input.placeholder = 'Add candidate';
  input.onkeydown = e => { if (e.key === 'Enter') { input.blur(); add(); } };
  row.append(span(input, ' ', button('Add', `Add a candidate to the call of ${when}`, add)));
  return row;
}
let listed = null;
async function loadSaved() {
  const r = await fetch('/api/meetings');
  if (!r.ok) { $('past-note').textContent = 'Could not load saved transcripts.'; listed = null; return; }
  const {meetings} = await r.json();
  if (JSON.stringify(meetings) === listed) return;  // redrawing would close what is being read
  if (document.activeElement?.matches('#past input')) return;  // nor take away what is being typed
  const typed = new Map([...document.querySelectorAll('#past input')].map(i => [i.dataset.id, i.value]));
  listed = JSON.stringify(meetings);
  const open = new Set([...document.querySelectorAll('#past details[open]')].map(d => d.dataset.id));
  $('past-note').textContent = meetings.length ? '' : 'Nothing saved yet.';
  $('past').replaceChildren(...meetings.map(m => {
    const item = document.createElement('li'), box = document.createElement('details'),
      title = document.createElement('summary'), text = document.createElement('div'),
      save = document.createElement('a'), remove = document.createElement('button');
    const when = new Date(m.start).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
    title.textContent = `${when} \u00b7 ${m.lines} ${m.lines === 1 ? 'line' : 'lines'}`
      + (m.pending ? ' \u00b7 checking for Bangla\u2026' : m.rewritten ? ' \u00b7 Bangla + English' : '');
    box.dataset.id = m.id;
    box.ontoggle = () => { if (box.open) showLines(text, m.id); };
    box.open = open.has(String(m.id));
    save.href = `/api/meetings/${m.id}.txt?tz=${-new Date().getTimezoneOffset()}`;
    save.download = '';
    save.textContent = 'Download .txt';
    remove.textContent = 'Delete';
    remove.setAttribute('aria-label', `Delete the transcript of ${when}`);
    remove.onclick = () => drop(m, when, remove);
    box.append(title, text);
    item.append(box, save, remove);
    if (m.cortex) {
      const note = document.createElement('small');
      note.textContent = m.cortex === 'sent' ? 'Sent to Cortex' : 'Refused by Cortex';
      item.append(note);
    }
    if (m.archive) {
      const row = storage(m, when);
      row.querySelector('input').value = typed.get(String(m.id)) || '';
      item.append(row);
    }
    return item;
  }));
}
let archive = {}, changing = false, edited = false;
function showArchive() {
  $('ar-state').hidden = $('ar-running').hidden = !archive.on;
  $('ar-setup').hidden = archive.on && !changing;
  $('ar-connect').textContent = archive.on ? 'Save details' : 'Turn on';
  if (!archive.on) return;
  const waiting = archive.waiting === 1 ? '1 call is' : `${archive.waiting} calls are`;
  $('ar-state').textContent = `On, saving to ${archive.site}. ${waiting} waiting to be saved.`
    + (archive.problem ? ' Problem: ' + archive.problem : '');
}
async function loadArchive() {
  const r = await fetch('/api/archive');
  if (!r.ok) return;
  archive = await r.json();
  showArchive();
  $('ar-listed').replaceChildren(...archive.candidates.map(x => new Option(x.split(',')[0])));
  if (!edited && document.activeElement !== $('ar-names')) $('ar-names').value = archive.candidates.join('\\n');
}
async function archivePost(path, body) {
  const r = await fetch('/api/archive/' + path,
    {method:'POST', headers:{'X-Panel':'1'}, body: JSON.stringify(body || {})});
  return r.ok ? '' : String((await r.json()).detail || r.status);
}
$('ar-names').oninput = () => { edited = true; $('ar-saved').textContent = ''; };
$('ar-save').onclick = async () => {
  const sent = $('ar-names').value, problem = await archivePost('candidates', {text: sent});
  $('ar-saved').textContent = problem || 'Saved.';
  if (!problem && $('ar-names').value === sent) edited = false;
  loadArchive(); loadSaved(); setTimeout(loadSaved, 3000);
};
$('ar-connect').onclick = async () => {
  $('ar-msg').textContent = 'Checking with Microsoft\u2026';
  const problem = await archivePost('connect', {tenant: $('ar-tenant').value, client: $('ar-client').value,
    secret: $('ar-secret').value, site: $('ar-site').value, alert: $('ar-alert').value,
    zone: Intl.DateTimeFormat().resolvedOptions().timeZone, told: $('ar-told').checked});
  $('ar-msg').textContent = problem;
  if (!problem) {
    $('ar-secret').value = $('ar-alert').value = '';
    $('ar-told').checked = changing = false;
  }
  loadArchive();
};
$('ar-change').onclick = () => { changing = !changing; showArchive(); };
$('ar-off').onclick = async () => {
  if (!confirm(`Turn off saving to SharePoint? Recordings not saved yet are deleted (calls not saved yet: ${
    archive.waiting}). What is already in SharePoint stays there.`)) return;
  $('ar-msg').textContent = await archivePost('disconnect');
  changing = false;
  loadArchive(); loadSaved();
};
loadArchive(); setInterval(loadArchive, 10000);
async function loadCalendar() {
  const r = await fetch('/api/calendar');
  if (!r.ok) return;
  const c = await r.json();
  $('cal-setup').hidden = c.on;
  $('cal-running').hidden = !c.on;
  if (!c.on) return;
  $('cal-box').open = true;
  const when = t => new Date(t).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
  $('cal-state').textContent = `On, reading ${c.link}. ` + (c.error ? 'Problem: ' + c.error
    : !c.checked ? 'Not read yet.'
    : `Last read ${when(c.checked)}. `
    + (c.private ? `Left out as private: ${c.private} coming ${c.private === 1 ? 'meeting' : 'meetings'}. ` : '')
    + (c.next.length ? 'Next to join:' : c.private ? 'No other coming meetings with a link.'
      : 'No coming meetings with a link.'));
  $('cal-next').replaceChildren(...c.next.map(m => {
    const item = document.createElement('li');
    item.textContent = `${when(m.time)} \u00b7 ${m.title || 'Meeting'}`;
    return item;
  }));
}
$('cal-on').onclick = async () => {
  if (await post('/api/calendar', {url: $('cal-url').value})) $('cal-url').value = '';
};
$('cal-off').onclick = () => post('/api/calendar/off');
loadCalendar(); setInterval(loadCalendar, 30000);
async function loadMicrosoft() {
  const r = await fetch('/api/microsoft');
  if (!r.ok) return;
  const m = await r.json();
  $('ms-setup').hidden = m.on;
  $('ms-running').hidden = !m.on;
  if (!m.on) return;
  const time = t => new Date(t).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  let state = m.error ? 'On, but there is a problem: ' + m.error
    : m.checked ? `On. Watching ${m.people} people for a meeting starting (checked ${time(m.checked)}).`
    : 'On. Starting to watch.';
  if (m.skipped) state += ` Private meeting chats left alone: ${m.skipped}.`;
  if (m.extra && m.extra.length) {
    state += ` The app has permissions it does not need: ${m.extra.join(', ')}. Remove them from the app.`;
  }
  $('ms-state').textContent = state;
  const said = {joined: 'the notetaker joined', already: 'the notetaker was already there',
    busy: 'the notetaker is in as many meetings as it can be'};
  $('ms-last').textContent = m.last
    ? `Last: ${m.last.title}, started ${time(m.last.time)}: ${said[m.last.result] || m.last.result}.` : '';
}
async function microsoft(action, body) {
  $('ms-msg').textContent = action === 'connect' ? 'Checking with Microsoft\u2026' : '';
  const r = await fetch('/api/microsoft/' + action,
    {method:'POST', headers:{'X-Panel':'1'}, body: JSON.stringify(body || {})});
  $('ms-msg').textContent = r.ok ? '' : String((await r.json()).detail || r.status);
  if (r.ok) $('ms-secret').value = '';
  loadMicrosoft();
}
$('ms-connect').onclick = () => microsoft('connect',
  {tenant: $('ms-tenant').value, client: $('ms-client').value, secret: $('ms-secret').value});
$('ms-off').onclick = () => microsoft('disconnect');
loadMicrosoft(); setInterval(loadMicrosoft, 10000);
$('join').onclick = () => post('/api/join', {meeting_url: $('url').value});
refresh(); setInterval(refresh, 3000);
loadSaved(); setInterval(loadSaved, 15000);
</script>
"""


def serve(handler, bind, port, state, recorder=None):
    server = ThreadingHTTPServer((bind, port), handler)
    server.state, server.recorder = state, recorder
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def start_sending(panel):
    """Start the thread that sends to Cortex, if that is switched on. Nothing here may stop the panel."""
    on = cortex_on()
    if CFG["cortex_url"] and CFG["cortex_token"] and not on:
        print("cortex: nothing is sent. Set CORTEX_NOTICE=confirmed only if the people in your meetings are told "
              "about, and have authorised, transcription and processing.", flush=True)
    try:
        outbox = Outbox(os.path.join(os.path.dirname(CFG["state_file"]), "cortex.json"), on)
    except OSError as e:
        print(f"cortex: nothing is sent, its record cannot be written ({type(e).__name__})", flush=True)
        return
    if on:
        panel.outbox = outbox
        threading.Thread(target=outbox.run, daemon=True).start()


def start_archive(panel, state):
    """Start the thread that saves calls to SharePoint; it idles until turned on. Nothing here may stop the panel."""
    if not CFG["data_dir"]:
        return
    try:
        panel.archive = Archive(os.path.join(CFG["data_dir"], "archive"), lambda: finished_meetings(state),
                                saved_lines, as_text)
    except Exception as e:  # the type only: a message could carry what the files hold
        print(f"archive: calls are not saved ({type(e).__name__})", flush=True)
        return
    threading.Thread(target=panel.archive.run, daemon=True).start()


def main():
    missing = [k for k in ("vexa_key", "relay_token", "password") if not CFG[k]]
    if missing:
        raise SystemExit("Set VEXA_API_KEY, RELAY_TOKEN and PANEL_PASSWORD. Missing: " + ", ".join(missing))
    state = State(CFG["state_file"])
    panel = serve(Panel, os.environ.get("PANEL_BIND", "127.0.0.1"), int(os.environ.get("PANEL_PORT", "18500")), state)
    recorder = Recorder(CFG["data_dir"]) if CFG["data_dir"] else None
    serve(Relay, os.environ.get("RELAY_BIND", "127.0.0.1"), int(os.environ.get("RELAY_PORT", "18501")), state,
          recorder)
    threading.Thread(target=watch, args=(state, recorder), daemon=True).start()
    start_sending(panel)
    start_archive(panel, state)
    beside = os.path.dirname(CFG["state_file"])
    panel.privacy = privacy = Privacy(os.path.join(beside, "private.json"))
    threading.Thread(target=keep_arming, args=(state, privacy), daemon=True).start()
    panel.org = OrgMeetings(os.path.join(beside, "microsoft.json"),
                            lambda url, title=None: join_started(state, url, title), privacy=privacy)
    threading.Thread(target=panel.org.run, daemon=True).start()
    threading.Event().wait()


if __name__ == "__main__":
    main()
