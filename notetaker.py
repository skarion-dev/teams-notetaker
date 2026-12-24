#!/usr/bin/env python3
"""Join / Pause / Resume / Leave panel for a self-hosted Vexa bot in Teams.

Vexa has no pause, so this also sits between Vexa and Whisper as a relay:
while paused, audio gets an empty reply and never reaches Whisper.
The relay also keeps the meeting's audio for deploy/bilingual.py, which rewrites
the transcript in Bangla and English after the meeting and then deletes it.
Given a calendar's ICS link, Vexa joins its meetings by itself; the panel follows along.
"""
import array
import base64
import hmac
import http.client
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

TEAMS_HOSTS = ("teams.microsoft.com", "teams.live.com", "teams.microsoft.us")
MARGIN_BEFORE, MARGIN_AFTER = 1.0, 3.0  # seconds dropped around each pause
MAX_WINDOW = 35.0  # Vexa resends at most about 28 s of audio
BYTES_PER_SECOND = 32000  # 16 kHz, mono, 16-bit
KEY = 8000  # bytes: the quarter second used to find where a clip continues audio already kept
TAIL = int(MAX_WINDOW + 5) * BYTES_PER_SECOND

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
    "data_dir": os.environ.get("DATA_DIR", ""),  # for audio and Bangla transcripts; unset keeps no audio
}


class State:
    """Pause state, saved to disk so a restart never silently resumes."""

    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.paused_since, self.pauses, self.meeting, self.last_audio = None, [], None, None
        self.meeting_id = None  # Vexa's number for this visit; a link can be joined more than once
        self.live = False  # whether that visit is still going
        if os.path.exists(path):
            with open(path) as f:
                saved = json.load(f)
            self.paused_since, self.pauses, self.meeting = saved["paused_since"], saved["pauses"], saved["meeting"]
            self.meeting_id = saved.get("meeting_id")
            self.live = self.meeting_id is not None

    def _save(self):
        with open(self.path + ".tmp", "w") as f:
            json.dump({"paused_since": self.paused_since, "pauses": self.pauses, "meeting": self.meeting,
                       "meeting_id": self.meeting_id}, f)
        os.replace(self.path + ".tmp", self.path)

    def pause(self):
        with self.lock:
            self.paused_since = self.paused_since or time.time()
            self._save()

    def resume(self):
        with self.lock:
            if self.paused_since:
                now = time.time()
                recent = [p for p in self.pauses if p[1] > now - 120]
                self.pauses, self.paused_since = recent + [[self.paused_since, now]], None
                self._save()

    def reset(self, meeting, meeting_id=None):
        with self.lock:
            self.paused_since, self.pauses, self.meeting, self.meeting_id = None, [], meeting, meeting_id
            self.live = meeting_id is not None
            self._save()

    def follow(self, meeting, meeting_id):
        """The bot that is running, however it was started. A pause lasts until a different meeting begins."""
        with self.lock:
            if meeting_id is None:
                return
            self.live = True
            if meeting_id != self.meeting_id:
                self.paused_since, self.pauses, self.meeting, self.meeting_id = None, [], meeting, meeting_id
                self._save()

    def ended(self):
        self.live = False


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
        self.root, self.lock, self.meeting, self.tracks = root, threading.Lock(), None, []

    def add(self, meeting_id, pcm, arrived):
        samples = array.array("h", pcm)
        # Match on a piece with sound in it: one stretch of silence looks like any other.
        at = next((i * 2 for i in range(0, len(samples), KEY // 2)
                   if max(samples[i:i + KEY // 2]) > 100 or min(samples[i:i + KEY // 2]) < -100), None)
        if at is None:
            return
        key = pcm[at:at + KEY]
        with self.lock:
            if meeting_id != self.meeting:
                self.meeting, self.tracks = meeting_id, []
            for track in reversed(self.tracks[-20:]):
                found = track[1].rfind(key)
                if found >= 0 and found % 2 == 0:
                    new = pcm[at + len(track[1]) - found:]
                    break
            else:
                folder = os.path.join(self.root, "audio", str(meeting_id))
                os.makedirs(folder, exist_ok=True)
                began = arrived - len(pcm) / BYTES_PER_SECOND
                track, new = [os.path.join(folder, f"{int(began * 1000)}.pcm"), b""], pcm
                self.tracks.append(track)
            if new:
                with open(track[0], "ab") as f:
                    f.write(new)
                track[1] = (track[1] + new)[-TAIL:]


def final_path(meeting_id):
    """Where deploy/bilingual.py puts the rewritten transcript of a meeting."""
    return os.path.join(CFG["data_dir"], "transcripts", f"{meeting_id}.json")


def being_checked(meeting_id):
    """Whether the meeting's audio is still waiting to be looked at for Bangla."""
    return bool(CFG["data_dir"]) and os.path.isdir(os.path.join(CFG["data_dir"], "audio", str(meeting_id)))


def call(method, url, body=None, headers=None, timeout=20):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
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


def running_bot():
    """Vexa's record of the bot that is running, or None. Raises if Vexa can't say."""
    status, data = vexa("GET", "/bots/status")
    if status != 200:
        raise RuntimeError(data.get("detail", f"Vexa answered {status}"))
    bots = data.get("running_bots", data.get("running", []))
    return next((b for b in bots if b.get("native_meeting_id")), None)


def active_meeting():
    """Meeting link id of the running bot, or None. Raises if Vexa can't say."""
    bot = running_bot()
    return bot["native_meeting_id"] if bot else None


def follow(state):
    """Note which meeting the bot is in. Calendar meetings are joined without anyone touching the panel."""
    try:
        bot = running_bot()
    except RuntimeError:
        return
    if bot:
        state.follow(bot["native_meeting_id"], bot.get("id"))
    else:
        state.ended()


def watch(state, every=5):
    while True:
        follow(state)
        time.sleep(every)


def vexa_or_raise(method, path, payload=None):
    status, data = vexa(method, path, payload)
    if status >= 300:
        raise RuntimeError(str(data.get("detail") or f"Vexa answered {status}"))
    return data


def planned_meetings():
    """Meetings Vexa means to join, soonest first."""
    rows = vexa_or_raise("GET", "/meetings?status=scheduled&limit=100").get("meetings", [])
    return sorted((m for m in rows if m.get("status") == "scheduled"),
                  key=lambda m: (m.get("data") or {}).get("scheduled_at") or "")


def calendar_status():
    """Whether a calendar is connected, when it was last read, and the next meetings it will join."""
    calendars = vexa_or_raise("GET", "/user/calendars").get("calendars", [])
    if not calendars:
        return {"on": False}
    stamp = vexa_or_raise("GET", "/user/calendar/sync")
    upcoming = [{"time": (m.get("data") or {}).get("scheduled_at"), "title": (m.get("data") or {}).get("title")}
                for m in planned_meetings()
                if m.get("native_meeting_id") and (m.get("data") or {}).get("auto_join") is not False]
    return {"on": True, "link": calendars[0].get("ics_url_masked"), "checked": stamp.get("last_sync"),
            "error": stamp.get("last_error"), "next": upcoming[:8]}


def calendar_on(url):
    """Have Vexa join the meetings in this calendar. Returns an error to show, or None."""
    url = url.strip()
    if url.startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return "Paste the calendar's ICS link. It starts with https:// or webcal://."
    calendar_off()  # one calendar at a time
    vexa_or_raise("POST", "/user/calendars",
                  {"name": "Calendar", "ics_url": url, "auto_join": True, "bot_name": CFG["bot_name"]})
    vexa("POST", "/user/calendar/sync")  # read it now; if that fails, Vexa tries again by itself
    return None


def calendar_off():
    """Forget the calendar, and the joins already planned from it, which would otherwise still happen."""
    for calendar in vexa_or_raise("GET", "/user/calendars").get("calendars", []):
        vexa_or_raise("DELETE", f"/user/calendars/{quote(str(calendar['id']), safe='')}")
    for meeting in planned_meetings():
        vexa_or_raise("DELETE", f"/meetings/{int(meeting['id'])}")


def saved_lines(meeting_id):
    """One meeting's text as [{time, speaker, text}], oldest first, or None if Vexa cannot give it.

    A meeting with Bangla in it has been rewritten, and that is then its only transcript."""
    if CFG["data_dir"] and os.path.exists(final_path(meeting_id)):
        with open(final_path(meeting_id), encoding="utf-8") as f:
            return json.load(f)
    status, data = vexa("GET", f"/transcripts/by-id/{meeting_id}")
    if status != 200:
        return None
    segments = sorted(data.get("segments", []), key=lambda s: s.get("start") or 0)
    return [{"time": s.get("absolute_start_time"), "speaker": s.get("speaker") or "Speaker", "text": s["text"].strip()}
            for s in segments if (s.get("text") or "").strip()]


def saved_meetings():
    """Every meeting that has text, newest first."""
    found, offset = {}, 0
    while True:
        status, data = vexa("GET", f"/meetings?limit=100&offset={offset}")
        if status != 200:
            raise RuntimeError(data.get("detail", f"Vexa answered {status}"))
        new = {m["id"]: m for m in data.get("meetings", []) if m["id"] not in found}
        found.update(new)
        offset += 100
        if len(new) < 100:
            break
    out = []
    for m in found.values():
        if not m.get("start_time"):  # the bot never got in
            continue
        lines = saved_lines(m["id"])
        if lines is None:
            raise RuntimeError("Vexa could not give one of the transcripts")
        pending = being_checked(m["id"])
        if lines or pending:
            out.append({"id": m["id"], "start": m["start_time"], "lines": len(lines), "pending": pending})
    return sorted(out, key=lambda m: m["start"], reverse=True)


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
        state.last_audio = arrived
        if state.paused_since:
            return self.reply(200, empty_result())
        self.keep(body, arrived, state)
        content_type = self.headers.get("Content-Type", "")
        status, raw = call("POST", CFG["whisper"] + self.path, with_hints(body, content_type),
                           {"Content-Type": content_type}, timeout=120)
        if status != 200:
            return self.reply(status, raw)
        pauses = state.pauses
        since = state.paused_since
        if since:  # paused while Whisper was working: keep what was said before the pause
            pauses = pauses + [[since, time.time()]]
        self.reply(200, strip_paused(without_noise(json.loads(raw)), arrived, audio_seconds(body), pauses))


    def keep(self, body, arrived, state):
        recorder, meeting_id = self.server.recorder, state.meeting_id if state.live else None
        pcm = pcm_of(body) if recorder and meeting_id else None
        if not pcm:
            return
        try:
            recorder.add(meeting_id, silence_pauses(pcm, arrived, state.pauses), arrived)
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
        if self.path == "/":
            return self.reply(200, PAGE.encode(), "text/html; charset=utf-8")
        url = urlsplit(self.path)
        if url.path == "/api/calendar":
            try:
                return self.reply(200, calendar_status())
            except RuntimeError as e:
                return self.reply(502, {"detail": str(e)})
        if url.path == "/api/meetings":
            try:
                return self.reply(200, {"meetings": saved_meetings()})
            except RuntimeError as e:
                return self.reply(502, {"detail": str(e)})
        one = re.fullmatch(r"/api/meetings/(\d+)(\.txt)?", url.path)
        if one:
            return self.transcript(one[1], bool(one[2]), url.query)
        if self.path != "/api/state":
            return self.reply(404, {"detail": "not found"})
        state = self.server.state
        out = {"paused": bool(state.paused_since), "meeting": None, "segments": [], "error": None,
               "audio_age": None if state.last_audio is None else round(time.time() - state.last_audio)}
        try:
            out["meeting"] = active_meeting()
        except RuntimeError as e:
            out["error"] = str(e)
        shown = out["meeting"] or state.meeting
        if shown:
            status, data = vexa("GET", f"/transcripts/teams/{quote(shown, safe='')}")
            if status == 200:
                out["segments"] = [{"speaker": s.get("speaker"), "text": s.get("text")}
                                   for s in data.get("segments", [])]
        self.reply(200, out)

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
        except RuntimeError as e:
            return self.reply(502, {"detail": str(e)})
        self.reply(200, {"ok": True})

    def transcript(self, meeting_id, download, query):
        lines = saved_lines(meeting_id)
        if lines is None:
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
        if self.path == "/api/pause":
            follow(state)  # a pause belongs to the meeting running now, even one just joined from the calendar
            state.pause()
            return self.reply(200, {"ok": True})
        if self.path == "/api/resume":
            state.resume()
            return self.reply(200, {"ok": True})
        if self.path in ("/api/calendar", "/api/calendar/off"):
            return self.calendar(raw)
        try:
            current = active_meeting()
        except RuntimeError as e:
            return self.reply(502, {"detail": str(e)})
        if self.path == "/api/leave":
            if not current:
                return self.reply(409, {"detail": "The notetaker is not in a meeting."})
            status, data = vexa("DELETE", f"/bots/teams/{quote(current, safe='')}")
            return self.reply(status, data)
        if self.path != "/api/join":
            return self.reply(404, {"detail": "not found"})
        try:
            url = json.loads(raw).get("meeting_url", "").strip()
            parts = urlsplit(url)
            host = parts.hostname or ""
        except (ValueError, AttributeError):
            return self.reply(400, {"detail": "That is not a meeting link."})
        if parts.scheme != "https" or not any(host == h or host.endswith("." + h) for h in TEAMS_HOSTS):
            return self.reply(400, {"detail": "Paste a Microsoft Teams meeting link."})
        if current:
            return self.reply(409, {"detail": "Already in a meeting. Leave it first."})
        state.reset(None)
        status, data = vexa("POST", "/bots", {"meeting_url": url, "bot_name": CFG["bot_name"],
                                             "recording_enabled": False})
        if status < 300:
            state.reset(data.get("native_meeting_id"), data.get("id"))
        self.reply(status, data)


PAGE = """<!doctype html>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Skarion Notetaker</title>
<style>
 :root{color-scheme:light dark;background:Canvas;color:CanvasText}
 body{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:2rem auto;padding:0 1rem}
 input{width:100%;box-sizing:border-box;padding:.6rem;font:inherit}
 button{font:inherit;padding:.5rem 1rem;margin:.5rem .5rem 0 0}
 #log p,#past p{margin:.4rem 0}
 h2{font-size:1.2rem;margin-top:2rem}
 #past{list-style:none;padding:0}
 #past li{display:flex;flex-wrap:wrap;align-items:baseline;gap:.25rem 1rem;padding:.6rem 0;
  border-top:1px solid color-mix(in srgb,CanvasText 20%,transparent)}
 #past details{flex:1 1 16rem}
 summary{cursor:pointer}
</style>
<h1>Notetaker</h1>
<label for="url">Teams meeting link</label>
<input id="url" type="url" placeholder="https://teams.microsoft.com/...">
<div>
 <button id="join">Add to meeting</button>
 <button id="pause">Pause</button>
 <button id="resume">Resume</button>
 <button id="leave">Leave meeting</button>
</div>
<p id="status" role="status"></p><p id="msg" role="alert"></p>
<div id="log"></div>
<h2>Join meetings automatically</h2>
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
<h2>Saved transcripts</h2>
<p id="past-note">Loading&hellip;</p>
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
async function refresh() {
  const s = await (await fetch('/api/state')).json();
  let text = s.error ? 'Problem: ' + s.error : !s.meeting ? 'Not in a meeting.'
    : s.paused ? 'In the meeting. PAUSED, nothing is being transcribed.'
    : 'In the meeting (if it is waiting in the lobby, click Admit in Teams).';
  if (s.meeting && !s.paused && s.audio_age !== null && s.audio_age < 30) text += ' Transcribing.';
  $('status').textContent = text;
  $('join').disabled = !!s.meeting;
  $('leave').disabled = !s.meeting;
  $('pause').disabled = !s.meeting || s.paused;
  $('resume').disabled = !s.paused;
  $('log').replaceChildren(...(s.meeting ? s.segments.map(line) : []));
}
async function showLines(box, id) {
  const r = await fetch('/api/meetings/' + id);
  if (r.ok) box.replaceChildren(...(await r.json()).lines.map(line));
}
let listed = null;
async function loadSaved() {
  const r = await fetch('/api/meetings');
  if (!r.ok) { $('past-note').textContent = 'Could not load saved transcripts.'; listed = null; return; }
  const {meetings} = await r.json();
  if (JSON.stringify(meetings) === listed) return;  // redrawing would close what is being read
  listed = JSON.stringify(meetings);
  const open = new Set([...document.querySelectorAll('#past details[open]')].map(d => d.dataset.id));
  $('past-note').textContent = meetings.length ? '' : 'Nothing saved yet.';
  $('past').replaceChildren(...meetings.map(m => {
    const item = document.createElement('li'), box = document.createElement('details'),
      title = document.createElement('summary'), text = document.createElement('div'),
      save = document.createElement('a');
    const when = new Date(m.start).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
    title.textContent = `${when} \u00b7 ${m.lines} ${m.lines === 1 ? 'line' : 'lines'}`
      + (m.pending ? ' \u00b7 checking for Bangla\u2026' : '');
    box.dataset.id = m.id;
    box.ontoggle = () => { if (box.open) showLines(text, m.id); };
    box.open = open.has(String(m.id));
    save.href = `/api/meetings/${m.id}.txt?tz=${-new Date().getTimezoneOffset()}`;
    save.download = '';
    save.textContent = 'Download .txt';
    box.append(title, text);
    item.append(box, save);
    return item;
  }));
}
async function loadCalendar() {
  const r = await fetch('/api/calendar');
  if (!r.ok) return;
  const c = await r.json();
  $('cal-setup').hidden = c.on;
  $('cal-running').hidden = !c.on;
  if (!c.on) return;
  const when = t => new Date(t).toLocaleString([], {dateStyle: 'medium', timeStyle: 'short'});
  $('cal-state').textContent = `On, reading ${c.link}. ` + (c.error ? 'Problem: ' + c.error
    : !c.checked ? 'Not read yet.'
    : `Last read ${when(c.checked)}. ` + (c.next.length ? 'Next to join:' : 'No coming meetings with a link.'));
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
$('join').onclick = () => post('/api/join', {meeting_url: $('url').value});
for (const a of ['pause','resume','leave']) $(a).onclick = () => post('/api/' + a);
refresh(); setInterval(refresh, 3000);
loadSaved(); setInterval(loadSaved, 15000);
</script>
"""


def serve(handler, bind, port, state, recorder=None):
    server = ThreadingHTTPServer((bind, port), handler)
    server.state, server.recorder = state, recorder
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    missing = [k for k in ("vexa_key", "relay_token", "password") if not CFG[k]]
    if missing:
        raise SystemExit("Set VEXA_API_KEY, RELAY_TOKEN and PANEL_PASSWORD. Missing: " + ", ".join(missing))
    state = State(CFG["state_file"])
    serve(Panel, os.environ.get("PANEL_BIND", "127.0.0.1"), int(os.environ.get("PANEL_PORT", "18500")), state)
    recorder = Recorder(CFG["data_dir"]) if CFG["data_dir"] else None
    serve(Relay, os.environ.get("RELAY_BIND", "127.0.0.1"), int(os.environ.get("RELAY_PORT", "18501")), state,
          recorder)
    threading.Thread(target=watch, args=(state,), daemon=True).start()
    threading.Event().wait()


if __name__ == "__main__":
    main()
