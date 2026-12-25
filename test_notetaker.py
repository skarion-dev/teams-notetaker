"""Runs against stand-ins for Vexa and Whisper: python3 -m unittest -v"""
import base64
import contextlib
import http.client
import io
import json
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime, timezone
from urllib.parse import quote

import notetaker as n

LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0"


def flac_upload(seconds, rate=16000):
    v = (rate << 44) | (15 << 36) | int(seconds * rate)
    return b"--x\r\n\r\nfLaC" + bytes(14) + v.to_bytes(8, "big") + bytes(16) + b"\r\n--x--"


def noise(seconds, seed=1):
    """Audio unlike any other stretch of it, as speech is."""
    values = random.Random(seed)
    return b"".join(struct.pack("<h", values.randrange(-3000, 3000)) for _ in range(int(seconds * 16000)))


def wav_upload(pcm):
    fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
    wav = (b"RIFF\0\0\0\0WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(pcm)) + pcm)
    return b"--x\r\n\r\n" + wav + b"\r\n--x--"


def cut(pcm, start, end):
    return pcm[int(start * 32000):int(end * 32000)]


def said(second, speaker, text):
    return {"start": second, "absolute_start_time": f"2026-12-24T17:37:{second:02d}.000000Z",
            "speaker": speaker, "text": text}


class Vexa(n.Base):
    bots, calls, calendars, planned = [], [], [], []
    deleted, going = set(), set()  # meetings whose text is gone, and ones not over yet
    refused, down = set(), []  # planned meetings whose PATCH fails; non-empty: nothing is known of the bots
    meetings = [{"id": 1, "start_time": "2026-12-23T10:00:00Z"},
                {"id": 2, "start_time": "2026-12-24T17:37:16Z"},
                {"id": 3, "start_time": "2026-12-24T18:00:00Z"},  # got in, nobody spoke
                {"id": 4, "start_time": None}]                    # never got in
    texts = {1: [said(1, "B", "older")], 2: [said(40, "Zo\u00eb", " second "), said(32, "A", "first")],
             3: [said(1, "A", "  ")], 4: [said(1, "A", "never")]}

    def do_GET(self):
        if self.path == "/bots/status":
            if self.down:
                return self.reply(500, {"detail": "no bots list"})
            return self.reply(200, {"running_bots": self.bots})
        if self.path == "/user/calendars":
            return self.reply(200, {"calendars": self.calendars})
        if self.path == "/user/calendar/sync":
            return self.reply(200, {"last_sync": "2026-12-25T01:00:00+00:00", "last_error": None})
        if self.path.startswith("/meetings?status=scheduled"):
            offset = int(re.search(r"offset=(\d+)", self.path)[1])
            return self.reply(200, {"meetings": self.planned[offset:offset + 100],
                                    "has_more": len(self.planned) > offset + 100})
        if self.path.startswith("/meetings?"):
            return self.reply(200, {"meetings": self.meetings})
        if self.path.startswith("/transcripts/by-id/"):
            number = int(self.path.rsplit("/", 1)[1])
            if number not in self.texts or number in self.deleted:
                return self.reply(404, {"detail": "not found"})
            return self.reply(200, {"segments": self.texts[number]})
        self.reply(200, {"segments": [{"speaker": "A", "text": "hello", "completed": True}]})

    def do_POST(self):
        payload = json.loads(self.body() or b"null")
        self.calls.append(("POST", self.path, payload))
        if self.path == "/user/calendars":
            self.calendars.append({"id": "c1", "ics_url_masked": "outlook.office365.com/\u2026.ics"})
            return self.reply(201, self.calendars[-1])
        if self.path != "/bots":
            return self.reply(200, {})
        name = re.search(r"meeting_([a-z]+)", payload["meeting_url"])
        bot = {"id": 7 + len(self.bots), "native_meeting_id": f"19:meeting_{name[1] if name else 'x'}@thread.v2"}
        self.bots.append(bot)
        self.reply(201, bot)

    def do_PATCH(self):
        payload = json.loads(self.body())
        self.calls.append(("PATCH", self.path, payload))
        if self.path.startswith("/user/calendars/"):
            self.calendars[0].update(payload)
            return self.reply(200, self.calendars[0])
        number = int(self.path.rsplit("/", 1)[1])
        if number in self.refused:
            return self.reply(500, {"detail": "no"})
        next(m for m in self.planned if m["id"] == number)["data"].update(payload)
        self.reply(200, {})

    def do_DELETE(self):
        self.calls.append(("DELETE", self.path, None))
        if self.path.startswith("/user/calendars/"):
            self.calendars.clear()
        elif self.path.startswith("/meetings/"):
            if int(self.path.rsplit("/", 1)[1]) in self.going:
                return self.reply(409, {"detail": "not over"})
            self.deleted.add(int(self.path.rsplit("/", 1)[1]))
            self.planned[:] = [m for m in self.planned if m["id"] != int(self.path.rsplit("/", 1)[1])]
        else:
            self.bots[:] = [b for b in self.bots if quote(b["native_meeting_id"], safe="") != self.path.split("/")[-1]]
        self.reply(200, {"status": "stopping"})


class Whisper(n.Base):
    hits, meanwhile, got, path = 0, None, b"", None

    def do_POST(self):
        Whisper.got, Whisper.path = self.body(), self.path
        Whisper.hits += 1
        if Whisper.meanwhile:
            Whisper.meanwhile()
        self.reply(200, {"text": "early late", "language": "en", "segments": [
            {"start": 0, "end": 4, "text": "early"}, {"start": 16, "end": 19, "text": "late"}]})


class Tests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "state.json")
        self.state = n.State(self.path)
        self.data = tempfile.mkdtemp()
        n.CFG["data_dir"] = self.data
        self.addCleanup(n.CFG.update, data_dir="")
        self.servers = [n.serve(h, "127.0.0.1", 0, self.state, n.Recorder(self.data))
                        for h in (Vexa, Whisper, n.Panel, n.Relay)]
        urls = [f"http://127.0.0.1:{s.server_port}" for s in self.servers]
        n.CFG.update(vexa=urls[0], whisper=urls[1], vexa_key="k", relay_token="t", user="u", password="p")
        self.panel, self.relay = urls[2], urls[3]
        for kept in (Vexa.bots, Vexa.calls, Vexa.calendars, Vexa.planned, Vexa.deleted, Vexa.going, Vexa.refused,
                     Vexa.down):
            kept.clear()
        Whisper.hits, Whisper.meanwhile = 0, None

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def audio(self, token="t", seconds=20):
        status, raw = n.call("POST", self.relay + "/v1/audio/transcriptions", flac_upload(seconds),
                             {"Authorization": "Bearer " + token})
        return status, json.loads(raw)

    def ui(self, method, path, body=None, password="p", csrf=True):
        headers = {"Authorization": "Basic " + base64.b64encode(f"u:{password}".encode()).decode()}
        if csrf:
            headers["X-Panel"] = "1"
        status, raw = n.call(method, self.panel + path, json.dumps(body).encode() if body else None, headers)
        return status, raw

    def kept(self, meeting_id):
        """The audio files of a meeting, oldest first."""
        folder = os.path.join(self.data, "audio", str(meeting_id))
        names = sorted(os.listdir(folder), key=lambda f: int(f[:-4])) if os.path.isdir(folder) else []
        out = []
        for name in names:
            with open(os.path.join(folder, name), "rb") as f:
                out.append(f.read())
        return out

    def test_keeps_resent_audio_only_once(self):
        stretch, recorder = noise(20), n.Recorder(self.data)
        # Vexa sends a growing clip, then one that has lost its beginning, then only the latest part.
        for start, end in ((0, 6), (0, 10), (4, 14), (13, 20), (13, 18)):
            recorder.add(7, cut(stretch, start, end), 1000 + end)
        self.assertEqual(self.kept(7), [stretch])
        other = noise(3, seed=2)
        recorder.add(7, other, 1030)
        self.assertEqual(self.kept(7), [stretch, other])

    def test_audio_is_matched_past_leading_silence_and_silence_alone_is_not_kept(self):
        recorder, spoken = n.Recorder(self.data), bytes(32000) + noise(4)
        recorder.add(7, bytes(64000), 1000)
        self.assertEqual(self.kept(7), [])
        recorder.add(7, cut(spoken, 0, 3), 1003)
        recorder.add(7, spoken, 1005)
        self.assertEqual(self.kept(7), [spoken])

    def test_audio_resent_from_a_pause_is_blanked(self):
        pcm = noise(20)
        out = n.silence_pauses(pcm, 1020, [[1005, 1008]])  # blanked from 1 s before to 3 s after
        self.assertEqual(out, cut(pcm, 0, 4) + bytes(7 * 32000) + cut(pcm, 11, 20))

    def test_relay_keeps_audio_only_when_not_paused(self):
        def send(pcm):
            n.call("POST", self.relay + "/v1/audio/transcriptions", wav_upload(pcm), {"Authorization": "Bearer t"})

        Vexa.bots.append({"id": 7, "native_meeting_id": "19:x"})
        n.follow(self.state)
        first = noise(3)
        send(first)
        self.state.pause()
        send(noise(3, seed=2))
        self.assertEqual(self.kept(7), [first])

    def test_rewritten_transcript_replaces_the_live_one(self):
        os.makedirs(os.path.join(self.data, "transcripts"))
        line = {"time": "2026-12-24T17:37:32Z", "speaker": "A", "text": "\u0986\u09ae\u09be\u09b0 \u0995\u09be\u099c"}
        with open(n.final_path(2), "w", encoding="utf-8") as f:
            json.dump([line], f, ensure_ascii=False)
        self.assertEqual(json.loads(self.ui("GET", "/api/meetings/2")[1])["lines"], [line])
        self.assertIn(line["text"], self.ui("GET", "/api/meetings/2.txt?tz=0")[1].decode())
        listed = {m["id"]: m for m in json.loads(self.ui("GET", "/api/meetings")[1])["meetings"]}
        self.assertEqual((listed[2]["lines"], listed[2]["pending"]), (1, False))

    def copies(self, meeting_id):
        """Give a meeting a rewritten transcript and kept audio, and say where they are."""
        os.makedirs(os.path.join(self.data, "transcripts"), exist_ok=True)
        with open(n.final_path(meeting_id), "w", encoding="utf-8") as f:
            json.dump([{"time": "2026-12-24T17:37:32Z", "speaker": "A", "text": "x"}], f)
        audio = os.path.join(self.data, "audio", str(meeting_id))
        os.makedirs(audio)
        return n.final_path(meeting_id), audio

    def test_deleting_a_transcript_removes_every_copy(self):
        final, audio = self.copies(2)
        self.assertEqual(self.ui("POST", "/api/meetings/2/delete", csrf=False)[0], 403)
        self.assertEqual(self.ui("POST", "/api/meetings/2/delete", password="wrong")[0], 401)
        self.assertEqual(Vexa.calls, [])
        self.assertEqual(self.ui("POST", "/api/meetings/2/delete")[0], 200)
        self.assertEqual(Vexa.calls[-1][:2], ("DELETE", "/meetings/2"))
        self.assertEqual((os.path.exists(final), os.path.exists(audio)), (False, False))
        status, raw = self.ui("GET", "/api/meetings")
        self.assertEqual((status, [m["id"] for m in json.loads(raw)["meetings"]]), (200, [1]))  # the rest still load
        self.assertEqual(self.ui("GET", "/api/meetings/2")[0], 404)

    def test_a_meeting_still_going_on_is_not_deleted(self):
        final, audio = self.copies(2)
        Vexa.going.add(2)
        self.assertEqual(self.ui("POST", "/api/meetings/2/delete")[0], 409)
        self.assertEqual((os.path.exists(final), os.path.exists(audio)), (True, True))

    def test_meeting_still_to_be_checked_is_listed_even_with_no_lines(self):
        os.makedirs(os.path.join(self.data, "audio", "3"))  # all Bangla: the English model may hear nothing
        listed = {m["id"]: m for m in json.loads(self.ui("GET", "/api/meetings")[1])["meetings"]}
        self.assertTrue(listed[3]["pending"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_script_parses(self):  # a stray escape in PAGE stops every button, and nothing else notices
        script = n.PAGE.split("<script>")[1].split("</script>")[0]
        checked = subprocess.run(["node", "--check", "-"], input=script, text=True, capture_output=True)
        self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_reads_clip_length(self):
        self.assertEqual(n.audio_seconds(flac_upload(12.5)), 12.5)
        self.assertIsNone(n.audio_seconds(b"nothing"))

    def test_reads_wav_length_with_padding_chunk(self):
        def chunk(name, data):
            return name + len(data).to_bytes(4, "little") + data

        fmt = bytes(8) + (32000).to_bytes(4, "little") + bytes(4)
        wav = b"RIFF\0\0\0\0WAVE" + chunk(b"JUNK", bytes(28)) + chunk(b"fmt ", fmt) + chunk(b"data", bytes(64000))
        self.assertEqual(n.audio_seconds(wav), 2.0)

    def test_passes_audio_through(self):
        self.assertEqual(self.audio()[1]["text"], "early late")
        self.assertEqual(Whisper.hits, 1)

    def test_tells_whisper_to_skip_silence_and_which_names_to_expect(self):
        n.CFG["names"] = "Skarion, Zo\u00eb"
        self.addCleanup(n.CFG.update, names="")
        upload = flac_upload(20)
        n.call("POST", self.relay + "/v1/audio/transcriptions", upload,
               {"Authorization": "Bearer t", "Content-Type": "multipart/form-data; boundary=x"})
        added = ('--x\r\nContent-Disposition: form-data; name="vad_filter"\r\n\r\ntrue\r\n'
                 '--x\r\nContent-Disposition: form-data; name="hotwords"\r\n\r\nSkarion, Zo\u00eb\r\n--x--').encode()
        self.assertEqual(Whisper.got, upload[:-len(b"--x--")] + added)

    def test_drops_lines_made_of_punctuation(self):
        heard = {"text": ". . . yes", "segments": [{"text": " . . ."}, {"text": " yes"}]}
        self.assertEqual(n.without_noise(heard), {"text": "yes", "segments": [{"text": " yes"}]})

    def test_dropped_whisper_connection_is_an_error_not_a_hangup(self):
        class Dropper(n.Base):
            def do_POST(self):
                self.body()
                self.close_connection = True

        server = n.serve(Dropper, "127.0.0.1", 0, self.state)
        self.servers.append(server)
        n.CFG["whisper"] = f"http://127.0.0.1:{server.server_port}"
        self.assertEqual(self.audio()[0], 502)

    def test_paused_audio_never_reaches_whisper(self):
        self.state.pause()
        self.assertEqual(self.audio()[1]["segments"], [])
        self.assertEqual(Whisper.hits, 0)

    def test_pausing_keeps_what_was_said_before_it(self):
        Whisper.meanwhile = self.state.pause  # Pause pressed while the server is still working on the clip
        self.assertEqual(self.audio()[1]["text"], "early late")

    def test_resent_audio_from_the_pause_is_dropped(self):
        now = time.time()
        self.state.pause()
        self.state.visits[""].update(paused_since=None, pauses=[[now - 30, now - 10]])  # clip covers now-20 to now
        self.assertEqual(self.audio()[1]["text"], "late")

    def test_unknown_length_after_pause_returns_nothing(self):
        now = time.time()
        out = n.strip_paused({"text": "x", "segments": []}, now, None, [[now - 20, now - 5]])
        self.assertEqual(out["text"], "")

    def test_pause_survives_restart(self):
        self.state.pause()
        self.assertTrue(n.State(self.path).paused([""]))

    def test_locks(self):
        self.assertEqual(self.audio(token="wrong")[0], 401)
        self.assertEqual(self.ui("GET", "/", password="wrong")[0], 401)
        self.assertEqual(self.ui("POST", "/api/pause", csrf=False)[0], 403)

    def test_plain_http_is_redirected_before_any_password_prompt(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.servers[2].server_port)
        conn.request("GET", "/", headers={"X-Forwarded-Proto": "http", "Host": "notetaker.example"})
        reply = conn.getresponse()
        self.assertEqual(reply.status, 301)
        self.assertEqual(reply.getheader("Location"), "https://notetaker.example/")
        self.assertIsNone(reply.getheader("WWW-Authenticate"))
        conn.close()

    def test_lists_every_meeting_that_has_text_newest_first(self):
        status, raw = self.ui("GET", "/api/meetings")
        self.assertEqual(status, 200)
        self.assertEqual([(m["id"], m["lines"]) for m in json.loads(raw)["meetings"]], [(2, 2), (1, 1)])

    def test_reads_one_transcript_in_order(self):
        lines = json.loads(self.ui("GET", "/api/meetings/2")[1])["lines"]
        self.assertEqual([(x["speaker"], x["text"]) for x in lines], [("A", "first"), ("Zo\u00eb", "second")])
        self.assertEqual(self.ui("GET", "/api/meetings/99")[0], 404)
        self.assertEqual(self.ui("GET", "/api/meetings/../state")[0], 404)

    def test_downloads_a_text_file_in_the_readers_time_zone(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.servers[2].server_port)
        conn.request("GET", "/api/meetings/2.txt?tz=360",
                     headers={"Authorization": "Basic " + base64.b64encode(b"u:p").decode()})
        reply = conn.getresponse()
        text = reply.read().decode()
        conn.close()
        self.assertEqual(reply.getheader("Content-Disposition"), 'attachment; filename="meeting-2026-12-24-2337.txt"')
        self.assertEqual(text, "Meeting of 24 December 2026, 23:37 (UTC+06:00)\n\n"
                               "[23:37:32] A: first\n[23:37:40] Zo\u00eb: second\n")

    def test_transcripts_need_the_password(self):
        for path in ("/api/meetings", "/api/meetings/2", "/api/meetings/2.txt"):
            self.assertEqual(self.ui("GET", path, password="wrong")[0], 401, path)

    def speak(self, seed):
        n.call("POST", self.relay + "/v1/audio/transcriptions", wav_upload(noise(2, seed)),
               {"Authorization": "Bearer t"})

    def test_follows_a_meeting_joined_from_the_calendar(self):
        self.speak(1)  # no meeting yet
        Vexa.bots.append({"id": 11, "native_meeting_id": "19:a"})
        n.follow(self.state)
        self.speak(2)
        self.assertEqual((self.state.running, self.state.visits["11"]["native"], len(self.kept(11))),
                         (["11"], "19:a", 1))
        Vexa.bots.clear()
        n.follow(self.state)
        self.speak(3)  # after it ended
        self.assertEqual(len(self.kept(11)), 1)

    def test_a_pause_lasts_until_a_different_meeting_begins(self):
        Vexa.bots.append({"id": 11, "native_meeting_id": "19:a"})
        self.ui("POST", "/api/pause")  # before the watcher has noticed this meeting
        n.follow(self.state)
        self.assertTrue(self.state.paused(["11"]))
        Vexa.bots.clear()
        n.follow(self.state)
        Vexa.bots.append({"id": 11, "native_meeting_id": "19:a"})  # a blip, not a new meeting
        n.follow(self.state)
        self.assertTrue(self.state.paused(["11"]))
        Vexa.bots[:] = [{"id": 12, "native_meeting_id": "19:b"}]
        n.follow(self.state)
        self.assertFalse(self.state.paused(["12"]))

    def test_a_number_vexa_uses_again_is_a_new_meeting(self):
        self.state.follow([{"id": 1, "native_meeting_id": "19:a"}])
        self.state.pause(1)
        self.state.follow([{"id": 1, "native_meeting_id": "19:b"}])
        self.assertFalse(self.state.paused(["1"]))

    def two_meetings(self):
        Vexa.bots[:] = [{"id": 11, "native_meeting_id": "19:a", "data": {"title": "Alpha"}},
                        {"id": 12, "native_meeting_id": "19:b"}]
        n.follow(self.state)

    def send(self, pcm, meeting=None):
        path = (f"/m/{meeting}" if meeting else "") + "/v1/audio/transcriptions"
        status, raw = n.call("POST", self.relay + path, wav_upload(pcm), {"Authorization": "Bearer t"})
        return json.loads(raw)["text"]

    def state_shown(self):
        return json.loads(self.ui("GET", "/api/state")[1])

    def test_pausing_one_meeting_leaves_the_other_transcribing_and_their_audio_apart(self):
        self.two_meetings()
        a, b, c = noise(2, 1), noise(2, 2), noise(2, 3)
        self.assertEqual((self.send(a, 11), self.send(b, 12)), ("early late", "early late"))
        self.assertEqual(Whisper.path, "/v1/audio/transcriptions")  # without the meeting's number
        self.assertEqual(self.ui("POST", "/api/pause", {"id": 11})[0], 200)
        hits = Whisper.hits
        self.assertEqual((self.send(c, 11), Whisper.hits), ("", hits))
        self.send(c, 12)
        self.assertEqual(Whisper.hits, hits + 1)
        self.assertEqual((self.kept(11), self.kept(12)), ([a], [b, c]))
        shown = self.state_shown()
        self.assertEqual([(m["id"], m["title"], m["paused"]) for m in shown["meetings"]],
                         [(11, "Alpha", True), (12, None, False)])
        self.assertEqual((shown["meeting"], shown["max"], shown["meetings"][1]["segments"]),
                         ("19:a", n.CFG["max_meetings"], []))
        self.assertLess(shown["meetings"][0]["audio_age"], 30)
        self.assertEqual(self.ui("POST", "/api/resume", {"id": 11})[0], 200)
        self.assertEqual([m["paused"] for m in self.state_shown()["meetings"]], [False, False])

    def test_audio_that_names_no_meeting_fails_safe(self):
        self.two_meetings()
        self.send(noise(2, 1))  # could be either's, so it is kept for neither
        self.assertEqual((Whisper.hits, self.kept(11), self.kept(12)), (1, [], []))
        self.state.pause(12)
        self.assertEqual((self.send(noise(2, 2)), Whisper.hits), ("", 1))  # could be the paused one's
        self.state.resume(12)
        Vexa.bots.pop()
        n.follow(self.state)
        self.send(noise(2, 3))  # only one is running, so it is that one's
        self.assertEqual(len(self.kept(11)), 1)
        self.state.pause(11)
        self.assertEqual(self.send(noise(2, 4)), "")
        Vexa.bots.clear()
        n.follow(self.state)
        self.assertEqual(self.send(noise(2, 5)), "early late")  # nothing running: nobody's, and not kept
        self.assertEqual(len(self.kept(11)), 1)

    def test_after_a_restart_every_pause_applies_until_vexa_says_what_is_running(self):
        self.two_meetings()
        self.state.pause(12)
        state = n.State(self.path)
        meeting, keys = state.hearing(None, time.time())
        self.assertEqual((meeting, state.paused(keys)), (None, True))
        self.assertTrue(state.paused(["12"]))
        self.assertFalse(state.paused(["11"]))

    def test_resent_audio_is_cleared_of_its_own_meetings_pauses_only(self):
        self.two_meetings()
        now = time.time()
        self.state.visits["11"]["pauses"] = [[now - 30, now - 10]]
        heard = [json.loads(n.call("POST", f"{self.relay}/m/{i}/v1/audio/transcriptions", flac_upload(20),
                                   {"Authorization": "Bearer t"})[1])["text"] for i in (11, 12)]
        self.assertEqual(heard, ["late", "early late"])

    def test_reads_the_state_written_when_there_was_one_meeting(self):
        for number, key in ((7, "7"), (None, "")):
            with open(self.path, "w") as f:
                json.dump({"paused_since": 123.0, "pauses": [[1, 2]], "meeting": "19:a", "meeting_id": number}, f)
            state = n.State(self.path)
            self.assertEqual((state.visits[key]["paused_since"], state.visits[key]["pauses"]), (123.0, [[1, 2]]))
            state.follow([{"id": 7, "native_meeting_id": "19:a"}])
            self.assertEqual(n.State(self.path).paused(["7"]), number == 7)

    def test_forgets_a_meeting_two_days_after_it_last_ran(self):
        self.two_meetings()
        self.state.pause()
        for visit in self.state.visits.values():
            visit["seen"] -= n.FORGET + 60
        self.state.follow(Vexa.bots[:1])
        self.assertEqual(sorted(self.state.visits), ["", "11"])

    def test_pause_and_resume_without_a_meeting_act_on_all(self):
        self.two_meetings()
        self.assertEqual(self.ui("POST", "/api/pause")[0], 200)
        self.assertEqual([self.state.paused([k]) for k in ("11", "12", "")], [True, True, True])
        self.ui("POST", "/api/resume")
        self.assertEqual([self.state.paused([k]) for k in ("11", "12", "")], [False, False, False])

    def test_controls_name_their_meeting(self):
        self.two_meetings()
        for action in ("pause", "resume", "leave"):
            for number in (99, "11", True):
                self.assertEqual(self.ui("POST", "/api/" + action, {"id": number})[0], 404, (action, number))
        status, raw = self.ui("POST", "/api/leave")
        self.assertEqual((status, json.loads(raw)["detail"]), (409, "Say which meeting to leave."))
        self.assertEqual(Vexa.calls, [])
        self.assertEqual(self.ui("POST", "/api/leave", {"id": 12})[0], 200)
        self.assertEqual(Vexa.calls[-1][:2], ("DELETE", "/bots/teams/19%3Ab"))
        self.assertEqual([b["id"] for b in Vexa.bots], [11])
        Vexa.bots.clear()
        self.assertEqual(self.ui("POST", "/api/leave")[0], 409)

    def test_pause_works_while_vexa_cannot_say_what_is_running(self):
        self.two_meetings()
        Vexa.down.append(True)
        self.assertEqual(self.ui("POST", "/api/pause", {"id": 11})[0], 200)
        self.assertEqual(self.ui("POST", "/api/pause", {"id": 99})[0], 404)
        self.assertEqual((self.state.paused(["11"]), self.state.paused(["12"])), (True, False))
        self.assertEqual(self.ui("POST", "/api/leave", {"id": 11})[0], 502)
        self.assertEqual(self.state_shown()["error"], "no bots list")

    def test_lets_go_of_the_audio_of_ended_meetings(self):
        recorder = n.Recorder(self.data)
        for meeting in ("1", "2"):
            recorder.add(meeting, noise(2), 1000)
        recorder.forget_ended(["2"], now=1010)  # too recent to be sure
        self.assertEqual(sorted(recorder.tracks), ["1", "2"])
        recorder.forget_ended(["2"], now=1100)
        self.assertEqual(sorted(recorder.tracks), ["2"])

    def test_how_many_meetings_at_once(self):
        self.assertEqual([n.at_least_one(x) for x in ("3", "1", "0", "-2", "", "two", "1.5")], [3, 1, 1, 1, 1, 1, 1])

    def test_pasting_a_link_respects_the_limit_but_not_the_private_lists(self):
        self.servers[2].privacy = self.privacy()
        def join(name):
            status, raw = self.ui("POST", "/api/join", {"meeting_url": LINK.replace("meeting_x", "meeting_" + name)})
            return status, json.loads(raw).get("detail")

        with unittest.mock.patch.dict(n.CFG, max_meetings=2):
            self.assertEqual(join("confidential")[0], 201)
            self.state.pause(7)
            self.assertEqual(join("confidential"), (409, "The notetaker is already in that meeting."))
            self.assertEqual(join("y")[0], 201)
            self.assertEqual(join("z"), (409, "The notetaker can be in 2 meetings at once, and is. Leave one first."))
        self.assertEqual((self.state.paused(["7"]), self.state.paused(["8"])), (True, False))

    def privacy(self):
        return n.Privacy(os.path.join(os.path.dirname(self.path), "private.json"))

    def planned(self, number, title, native="19:p", ago=-86400, **data):
        at = datetime.fromtimestamp(time.time() - ago, timezone.utc).isoformat()
        return {"id": number, "status": "scheduled", "native_meeting_id": native,
                "data": {"scheduled_at": at, "title": title, **data}}

    def armed(self):
        return {int(c[1].rsplit("/", 1)[1]): c[2]["auto_join"] for c in Vexa.calls
                if c[0] == "PATCH" and c[1].startswith("/meetings/")}

    def test_the_calendar_is_armed_meeting_by_meeting_and_private_ones_are_left_out(self):
        Vexa.calendars.append({"id": "c1", "auto_join": True})
        boss = [{"email": "Boss@example.com"}]
        privacy = self.privacy()
        self.assertIsNone(privacy.save(["hr"], ["boss@example.com"]))
        Vexa.planned[:] = [self.planned(1, "Weekly", auto_join=False), self.planned(2, "HR: x", auto_join=True),
                           self.planned(3, "Plans", attendees=boss), self.planned(4, "Fine"),
                           self.planned(5, "HR", native=None), self.planned(6, "Done", auto_join=True),
                           self.planned(7, "HR: y", auto_join=False)]
        n.arm_calendar(self.state, privacy)
        self.assertEqual(Vexa.calls[0], ("PATCH", "/user/calendars/c1", {"auto_join": False}))
        self.assertEqual(self.armed(), {1: True, 2: False, 3: False})  # only where it differs
        Vexa.calls.clear()
        n.arm_calendar(self.state, privacy)
        self.assertEqual(Vexa.calls, [])

    def test_one_meeting_that_cannot_be_changed_does_not_stop_the_others_and_every_page_is_read(self):
        Vexa.calendars.append({"id": "c1", "auto_join": False})
        Vexa.planned[:] = [self.planned(i, f"m{i}", auto_join=False) for i in range(1, 151)]
        Vexa.refused.add(1)
        with contextlib.redirect_stdout(io.StringIO()) as log:
            n.arm_calendar(self.state, self.privacy())
        self.assertEqual(len(self.armed()), 150)
        self.assertIn("500", log.getvalue())

    def test_lists_that_cannot_be_read_leave_nothing_armed(self):
        Vexa.calendars.append({"id": "c1", "auto_join": False})
        Vexa.planned[:] = [self.planned(1, "Weekly", auto_join=True), self.planned(2, None)]
        with open(os.path.join(os.path.dirname(self.path), "private.json"), "w") as f:
            f.write("{")
        n.arm_calendar(self.state, self.privacy())
        self.assertEqual(self.armed(), {1: False, 2: False})

    def test_the_calendar_does_not_send_a_second_bot_where_the_notetaker_went_by_itself(self):
        Vexa.calendars.append({"id": "c1", "auto_join": False})
        link = LINK.replace("meeting_x", "meeting_long")
        self.assertEqual(n.join_started(self.state, link, "Weekly"), "joined")
        Vexa.planned[:] = [self.planned(1, "weekly", native="123456", ago=60, auto_join=True),
                           self.planned(2, "weekly", native="123456", ago=-7 * 86400),  # next week's
                           self.planned(3, "Other", native="999", ago=60),
                           self.planned(4, "weekly", native="19:other", ago=60)]  # a long link: Vexa sees it is one
        n.arm_calendar(self.state, self.privacy())
        self.assertEqual(self.armed(), {1: False})
        Vexa.bots.clear()  # someone removed the notetaker: the calendar must not bring it back
        n.follow(self.state)
        Vexa.calls.clear()
        n.arm_calendar(self.state, self.privacy())
        self.assertEqual(self.armed(), {})

    def test_a_meeting_the_calendars_bot_is_in_is_not_joined_again(self):
        def bot(**data):
            at = datetime.fromtimestamp(time.time() - 300, timezone.utc).isoformat()
            return {"id": 3, "native_meeting_id": "123456",
                    "data": {"calendar_uid": "u", "title": "Weekly Sync", "scheduled_at": at, **data}}

        self.assertEqual(n.why_not([bot()], LINK, "weekly sync"), "already")
        for other in (bot(calendar_uid=None), bot(title="Else"), bot(scheduled_at="2020-01-01T00:00:00Z")):
            with unittest.mock.patch.dict(n.CFG, max_meetings=2):
                self.assertIsNone(n.why_not([other], LINK, "weekly sync"), other)
        with unittest.mock.patch.dict(n.CFG, max_meetings=2):
            self.assertIsNone(n.why_not([bot()], LINK))  # pasted by hand: no title to compare

    def test_the_lists_are_shown_saved_and_applied_at_once(self):
        self.assertEqual(self.ui("GET", "/api/private")[0], 404)
        self.servers[2].privacy = self.privacy()
        shown = json.loads(self.ui("GET", "/api/private")[1])
        self.assertIn("hr", shown["words"])
        new = {"words": ["secret plans"], "people": ["Finance"]}
        self.assertEqual(self.ui("GET", "/api/private", password="wrong")[0], 401)
        self.assertEqual(self.ui("POST", "/api/private", new, csrf=False)[0], 403)
        self.assertEqual(self.ui("POST", "/api/private", {"words": "x", "people": []})[0], 400)
        self.assertEqual(self.ui("POST", "/api/private", {"words": []})[0], 400)
        Vexa.calendars.append({"id": "c1", "ics_url_masked": "x", "auto_join": False})
        Vexa.planned[:] = [self.planned(1, "The secret plans", auto_join=True), self.planned(2, "Weekly")]
        self.assertEqual(self.ui("POST", "/api/private", new)[0], 200)
        self.assertEqual(self.armed(), {1: False})
        self.assertEqual(json.loads(self.ui("GET", "/api/private")[1]), {**new, "error": None})
        shown = json.loads(self.ui("GET", "/api/calendar")[1])
        self.assertEqual((shown["private"], [m["title"] for m in shown["next"]]), (1, ["Weekly"]))
        self.assertNotIn("secret", json.dumps(shown))

    def test_connecting_a_calendar_arms_it_at_once(self):
        self.servers[2].privacy = self.privacy()
        Vexa.planned.clear()
        original = n.calendar_on

        def connect_and_sync(url):
            problem = original(url)
            Vexa.planned[:] = [self.planned(1, "Weekly", auto_join=False), self.planned(2, "Payroll", auto_join=False)]
            return problem

        with unittest.mock.patch.object(n, "calendar_on", connect_and_sync):
            self.assertEqual(self.ui("POST", "/api/calendar", {"url": "https://outlook.example/c.ics"})[0], 200)
        self.assertEqual(self.armed(), {1: True})

    def calendar(self):
        return json.loads(self.ui("GET", "/api/calendar")[1])

    def test_calendar_is_connected_shown_and_turned_off_again(self):
        self.assertEqual(self.calendar(), {"on": False})
        for bad in ("", "http://outlook.example/c.ics", "not a link"):
            self.assertEqual(self.ui("POST", "/api/calendar", {"url": bad})[0], 400, bad)
        self.assertEqual(self.calendar(), {"on": False})
        self.assertEqual(self.ui("POST", "/api/calendar", {"url": "webcal://outlook.example/c.ics"})[0], 200)
        sent = next(c[2] for c in Vexa.calls if c[1] == "/user/calendars")
        self.assertEqual((sent["ics_url"], sent["auto_join"], sent["bot_name"]),
                         ("https://outlook.example/c.ics", False, "Skarion Notetaker"))

        def planned(number, hour, native="19:p", **data):
            return {"id": number, "status": "scheduled", "native_meeting_id": native,
                    "data": {"scheduled_at": f"2026-12-26T{hour}:00:00+00:00", "title": f"m{number}", **data}}

        Vexa.planned[:] = [planned(2, "11"), planned(1, "09"), planned(3, "10", native=None),
                           planned(4, "12", auto_join=False)]
        shown = self.calendar()
        self.assertEqual((shown["on"], [m["title"] for m in shown["next"]]), (True, ["m1", "m2"]))
        self.assertEqual(self.ui("POST", "/api/calendar/off")[0], 200)
        self.assertEqual((self.calendar(), Vexa.planned), ({"on": False}, []))

    def test_calendar_needs_the_password(self):
        self.assertEqual(self.ui("GET", "/api/calendar", password="wrong")[0], 401)
        self.assertEqual(self.ui("POST", "/api/calendar/off", csrf=False)[0], 403)

    def test_join_pause_resume_leave(self):
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": "https://evil.example/x"})[0], 400)
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": LINK})[0], 201)
        self.assertFalse(Vexa.calls[0][2]["recording_enabled"])
        self.assertIn("7", n.State(self.path).visits)
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": LINK})[0], 409)
        self.ui("POST", "/api/pause")
        self.assertTrue(self.state_shown()["meetings"][0]["paused"])
        self.ui("POST", "/api/resume")
        self.assertFalse(self.state_shown()["meetings"][0]["paused"])
        self.assertEqual(self.ui("POST", "/api/leave")[0], 200)
        self.assertEqual(Vexa.calls[-1][:2], ("DELETE", "/bots/teams/19%3Ameeting_x%40thread.v2"))


class StandInArchive:
    """What the panel asks of deploy/archive.py, noted down."""

    def __init__(self):
        self.asked, self.stored, self.problem = [], {}, None

    def status(self):
        return {"on": False, "candidates": []}

    def calls(self):
        return self.stored

    def __getattr__(self, name):
        if name not in ("connect", "disconnect", "set_candidates", "decide", "forget"):
            raise AttributeError(name)

        def asked(*given):
            self.asked.append((name, *given))
            return None if name in ("disconnect", "forget") else self.problem

        return asked


class Storing(unittest.TestCase):
    setUp = Tests.setUp
    tearDown = Tests.tearDown
    ui = Tests.ui

    DETAILS = {"tenant": "t", "client": "c", "secret": "s", "site": "u", "alert": "", "zone": "Asia/Dhaka",
               "told": True}
    ROUTES = (("/api/archive/connect", DETAILS), ("/api/archive/disconnect", None),
              ("/api/archive/candidates", {"text": "Jane Doe"}),
              ("/api/meetings/2/candidate", {"name": "Jane Doe", "yes": False}))

    def archive(self):
        self.servers[2].archive = StandInArchive()
        return self.servers[2].archive

    def test_routes_are_missing_without_an_archive(self):
        self.assertEqual(self.ui("GET", "/api/archive")[0], 404)
        for path, body in self.ROUTES:
            self.assertEqual(self.ui("POST", path, body)[0], 404, path)

    def test_routes_are_guarded(self):
        archive = self.archive()
        self.assertEqual(self.ui("GET", "/api/archive", password="wrong")[0], 401)
        for path, body in self.ROUTES:
            self.assertEqual(self.ui("POST", path, body, password="wrong")[0], 401, path)
            self.assertEqual(self.ui("POST", path, body, csrf=False)[0], 403, path)
        self.assertEqual(archive.asked, [])

    def test_routes_reach_the_archive(self):
        archive = self.archive()
        self.assertEqual(json.loads(self.ui("GET", "/api/archive")[1]), {"on": False, "candidates": []})
        for path, body in self.ROUTES:
            self.assertEqual(self.ui("POST", path, body)[0], 200, path)
        self.assertEqual(archive.asked, [("connect", "t", "c", "s", "u", "", "Asia/Dhaka", True), ("disconnect",),
                                         ("set_candidates", "Jane Doe"), ("decide", "2", "Jane Doe", False)])
        archive.problem = "No such site."
        status, raw = self.ui("POST", "/api/archive/connect", self.DETAILS)
        self.assertEqual((status, json.loads(raw)), (400, {"detail": "No such site."}))

    def test_wrong_bodies_are_refused(self):
        archive = self.archive()
        wrong = {"/api/archive/connect": [None, [], {}, {**self.DETAILS, "secret": 1}],
                 "/api/archive/candidates": [None, {}, {"text": ["a"]}, "a"],
                 "/api/meetings/2/candidate": [None, {"name": "a"}, {"name": "a", "yes": "no"},
                                               {"name": 1, "yes": True}]}
        for path, bodies in wrong.items():
            for body in bodies:
                status, raw = self.ui("POST", path, body)
                self.assertEqual(status, 400, (path, body))
                self.assertTrue(json.loads(raw)["detail"])
        self.assertEqual(archive.asked, [])

    def test_a_deleted_meeting_is_forgotten(self):
        archive = self.archive()
        Vexa.going = {1}
        self.addCleanup(setattr, Vexa, "going", set())
        self.addCleanup(setattr, Vexa, "deleted", set())
        self.assertEqual(self.ui("POST", "/api/meetings/1/delete")[0], 409)
        self.assertEqual(self.ui("POST", "/api/meetings/2/delete")[0], 200)
        self.assertEqual(archive.asked, [("forget", "2")])

    def test_a_stored_call_is_shown_with_its_meeting_only(self):
        archive = self.archive()
        entry = {"began": n.moment("2026-12-24T17:37:16Z") + 0.4, "url": "https://x", "audio": True}
        archive.stored = {"2": entry, "1": entry}  # meeting 1 began at another time: its number was used before
        listed = {m["id"]: m.get("archive") for m in json.loads(self.ui("GET", "/api/meetings")[1])["meetings"]}
        self.assertEqual((listed[2], listed[1]), (entry, None))

    def test_finished_meetings_are_those_over_and_not_running(self):
        self.addCleanup(setattr, Vexa, "meetings", Vexa.meetings)
        Vexa.meetings = [ended(2, data={"title": "Interview"}, end_time="2026-12-24T18:00:00Z"), ended(3),
                         ended(4, None), ended(5, status="active"),
                         ended(6, native_meeting_id="19:now@thread.v2")]
        Vexa.bots.append({"native_meeting_id": "19:now@thread.v2"})
        data = tempfile.mkdtemp()
        n.CFG["data_dir"] = data
        os.makedirs(os.path.join(data, "audio", "3"))
        began = n.moment("2026-12-24T17:37:16Z")
        self.state.joined({"id": 3, "native_meeting_id": "z"}, "Noted when joined")
        self.assertEqual(n.finished_meetings(self.state), [
            {"id": 2, "began": began, "ended": n.moment("2026-12-24T18:00:00Z"), "title": "Interview",
             "waiting": False},
            {"id": 3, "began": began, "ended": None, "title": "Noted when joined", "waiting": True}])

    def test_finished_meetings_raises_while_vexa_is_away(self):
        n.CFG["vexa"] = "http://127.0.0.1:1"
        with self.assertRaises(RuntimeError):
            n.finished_meetings(self.state)

    def test_storage_starts_only_with_a_data_folder_and_never_stops_the_panel(self):
        panel = self.servers[2]
        with unittest.mock.patch.dict(n.CFG, data_dir=""):
            n.start_archive(panel, self.state)
        self.assertIsNone(getattr(panel, "archive", None))
        log = io.StringIO()
        with unittest.mock.patch.dict(n.CFG, data_dir=tempfile.mkdtemp()), contextlib.redirect_stdout(log):
            with unittest.mock.patch.object(n, "Archive", side_effect=KeyError("private")):
                n.start_archive(panel, self.state)
            self.assertIsNone(getattr(panel, "archive", None))
            with unittest.mock.patch("threading.Thread") as thread:
                n.start_archive(panel, self.state)
        thread.assert_called_once_with(target=panel.archive.run, daemon=True)
        self.assertNotIn("private", log.getvalue())


class Cortex(n.Base):
    got, answers = [], []  # answers: statuses to give before going back to 200

    def do_POST(self):
        meeting = json.loads(self.body())
        status = Cortex.answers.pop(0) if Cortex.answers else 200
        Cortex.got.append((self.path, self.headers.get("Authorization"), meeting, status))
        self.reply(status, {"id": "c1", "created": True}, extra=[("Location", "/elsewhere")] if status == 302 else ())


def ended(number, start="2026-12-24T17:37:16Z", **more):
    return {"id": number, "start_time": start, "status": "completed", "native_meeting_id": "19:old@thread.v2", **more}


class Sending(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "cortex.json")
        self.state = n.State(os.path.join(os.path.dirname(self.path), "state.json"))
        self.servers = [n.serve(h, "127.0.0.1", 0, self.state) for h in (Vexa, Cortex, n.Panel)]
        urls = [f"http://127.0.0.1:{s.server_port}" for s in self.servers]
        saved = dict(n.CFG)
        self.addCleanup(n.CFG.update, saved)
        n.CFG.update(vexa=urls[0], vexa_key="k", user="u", password="p", cortex_url=urls[1], cortex_token="secret",
                     cortex_notice="confirmed", state_file=self.state.path)
        for name in ("meetings", "texts"):
            self.addCleanup(setattr, Vexa, name, getattr(Vexa, name))
        Vexa.meetings = [ended(2)]
        Vexa.texts = {2: [said(32, "A", "first"), said(40, "Zo\u00eb", "second")]}
        Vexa.bots.clear()
        Cortex.got, Cortex.answers = [], []
        self.log = io.StringIO()
        redirect = contextlib.redirect_stdout(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.now = 2_000_000_000.0
        self.outbox = self.start()

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()

    def start(self, on=True, since="2026-12-24T00:00:00Z"):
        if not os.path.exists(self.path):  # pretend sending was switched on before the test meetings
            with open(self.path, "w") as f:
                json.dump({"since": n.moment(since), "done": {}}, f)
        return n.Outbox(self.path, on)

    def looks(self, count=2, later=0):
        self.now += later
        for _ in range(count):
            self.now += n.LOOK_EVERY
            self.outbox.look(self.now)

    def sent(self):
        return [meeting["external_id"].split("-")[0] for _, _, meeting, status in Cortex.got if status == 200]

    def test_sends_a_finished_meeting_as_webvtt(self):
        self.looks()
        path, auth, meeting, _ = Cortex.got[0]
        self.assertEqual((path, auth), ("/api/ingest/text", "Bearer secret"))
        self.assertEqual(meeting.pop("text"), "WEBVTT\n\n00:00:16.000 --> 00:00:17.000\n<v A>first\n\n"
                                              "00:00:24.000 --> 00:00:25.000\n<v Zo\u00eb>second\n")
        self.assertEqual(meeting, {"title": "Teams meeting 2026-12-24 17:37 UTC", "participants": [],
                                   "kind": "meeting", "consent": True, "occurred": "2026-12-24T17:37:16+00:00",
                                   "external_id": f"2-{int(n.moment('2026-12-24T17:37:16Z'))}", "source": "notetaker"})

    def test_waits_for_the_bangla_rewrite_and_sends_that(self):
        data = tempfile.mkdtemp()
        n.CFG["data_dir"] = data
        os.makedirs(os.path.join(data, "audio", "2"))  # not looked at yet
        self.looks(3)
        self.assertEqual(Cortex.got, [])
        os.rmdir(os.path.join(data, "audio", "2"))
        os.makedirs(os.path.join(data, "transcripts"))
        with open(n.final_path(2), "w", encoding="utf-8") as f:
            json.dump([{"time": "2026-12-24T17:37:48Z", "speaker": "A", "text": "\u09ac\u09be\u0982\u09b2\u09be"}], f)
        self.looks()
        self.assertEqual(self.sent(), ["2"])
        self.assertIn("00:00:32.000 --> 00:00:33.000\n<v A>\u09ac\u09be\u0982\u09b2\u09be", Cortex.got[0][2]["text"])

    def test_what_is_said_cannot_break_the_cues_and_odd_times_are_tolerated(self):
        began = n.moment("2026-12-24T17:00:00Z")
        text = n.as_vtt([
            {"start": 5, "end": 7.5, "speaker": "<A & \n B>", "text": "x <v C>\n\n00:00:01.000 --> y &amp;"},
            {"start": 9, "end": 9, "text": "no length"},
            {"end": 3, "speaker": " ", "text": "no start"},
            {"absolute_start_time": "2026-12-24T16:59:59Z", "start": 1, "text": "before the start"},
        ], began)
        self.assertEqual(text.split("\n\n")[1:], [
            "00:00:00.000 --> 00:00:01.000\n<v Speaker>before the start",
            "00:00:05.000 --> 00:00:07.500\n<v &lt;A &amp; B&gt;>x &lt;v C&gt; 00:00:01.000 --&gt; y &amp;amp;",
            "00:00:09.000 --> 00:00:10.000\n<v Speaker>no length",
            "00:00:10.000 --> 00:00:11.000\n<v Speaker>no start\n",
        ])

    def test_sends_once_also_after_a_restart(self):
        self.looks(4)
        self.outbox = self.start()
        self.looks(3)
        self.assertEqual(self.sent(), ["2"])

    def test_waits_until_the_text_stops_growing(self):
        self.looks(1)
        Vexa.texts[2] = Vexa.texts[2] + [said(50, "A", "late")]
        self.looks(1)
        self.assertEqual(Cortex.got, [])
        self.looks(1)
        self.assertIn("late", Cortex.got[0][2]["text"])

    def test_waits_while_a_line_is_still_being_rewritten(self):
        self.looks(1)
        Vexa.texts[2] = [Vexa.texts[2][0], said(40, "Zo\u00eb", "second, finished")]
        self.looks(1)
        self.assertEqual(Cortex.got, [])
        self.looks(1)
        self.assertIn("second, finished", Cortex.got[0][2]["text"])

    def test_a_wrong_address_is_not_a_refusal(self):
        Cortex.answers = [404, 405]
        self.looks()
        for _ in range(2):
            self.looks(1, later=n.LONGEST_GAP)
        self.assertEqual([x[3] for x in Cortex.got], [404, 405, 200])
        self.assertEqual(self.outbox.outcome(2), "sent")

    def test_a_meeting_number_used_again_by_a_new_vexa_database_is_still_sent(self):
        self.looks()
        Vexa.meetings = [ended(2, "2026-12-24T19:00:00Z")]
        self.assertIsNone(self.outbox.outcome(2, n.moment("2026-12-24T19:00:00Z")))
        self.looks()
        self.assertEqual(self.sent(), ["2", "2"])
        self.assertEqual(len({x[2]["external_id"] for x in Cortex.got}), 2)

    def test_leaves_unfinished_and_running_meetings_alone(self):
        Vexa.meetings = [ended(2, status="active"), ended(5, native_meeting_id="19:now@thread.v2")]
        Vexa.texts[5] = Vexa.texts[2]
        Vexa.bots.append({"native_meeting_id": "19:now@thread.v2"})
        self.looks(4)
        self.assertEqual(Cortex.got, [])
        Vexa.bots.clear()
        Vexa.meetings[0]["end_time"] = "2026-12-24T18:00:00Z"
        Vexa.meetings[1]["status"] = "failed"
        self.looks()
        self.assertEqual(self.sent(), ["2", "5"])

    def test_leaves_every_running_meeting_alone(self):
        Vexa.meetings = [ended(2, native_meeting_id="19:a"), ended(5, native_meeting_id="19:b")]
        Vexa.texts[5] = Vexa.texts[2]
        Vexa.bots[:] = [{"id": 20, "native_meeting_id": "19:a"}, {"id": 21, "native_meeting_id": "19:b"}]
        self.looks(4)
        self.assertEqual(Cortex.got, [])

    def test_never_sends_a_meeting_that_began_before_sending_was_switched_on(self):
        os.remove(self.path)
        self.outbox = n.Outbox(self.path, True)  # switched on now, after the meeting
        self.outbox.since = n.moment("2026-12-24T17:37:17Z")
        self.looks(3)
        self.assertEqual(Cortex.got, [])

    def test_meetings_held_while_switched_off_stay_unsent(self):
        self.start(on=False)
        before = time.time()
        self.outbox = n.Outbox(self.path, True)
        self.assertGreaterEqual(self.outbox.since, before)

    def test_switched_off_from_the_beginning_writes_nothing(self):
        os.remove(self.path)
        n.Outbox(self.path, False)
        self.assertFalse(os.path.exists(self.path))

    def test_off_unless_address_token_and_notice_are_all_there(self):
        self.assertTrue(n.cortex_on())
        for key, value in (("cortex_url", ""), ("cortex_token", ""), ("cortex_notice", ""), ("cortex_notice", "yes")):
            with unittest.mock.patch.dict(n.CFG, {key: value}):
                self.assertFalse(n.cortex_on(), key)
        os.remove(self.path)
        with unittest.mock.patch.dict(n.CFG, cortex_notice=""), unittest.mock.patch("threading.Thread") as thread:
            n.start_sending(self.servers[2])
        thread.assert_not_called()
        self.assertIsNone(getattr(self.servers[2], "outbox", None))
        self.assertIn("CORTEX_NOTICE=confirmed", self.log.getvalue())
        self.assertNotIn("secret", self.log.getvalue())

    def test_tries_again_after_failures_with_growing_gaps(self):
        Cortex.answers = [503, 401, 302]
        self.looks()
        self.assertEqual(len(Cortex.got), 1)
        self.looks(1, later=1)
        self.assertEqual(len(Cortex.got), 2)
        self.looks(1)  # the gap has doubled, so one look later is too soon
        self.assertEqual(len(Cortex.got), 2)
        self.looks(1)
        self.looks(1, later=n.LONGEST_GAP)
        self.assertEqual([x[3] for x in Cortex.got], [503, 401, 302, 200])
        self.assertIsNone(self.outbox.outcome(1))
        self.assertEqual(self.outbox.outcome(2), "sent")

    def test_an_unreachable_cortex_is_tried_again(self):
        good = n.CFG["cortex_url"]
        n.CFG["cortex_url"] = "http://127.0.0.1:1"
        self.looks()
        self.assertIsNone(self.outbox.outcome(2))
        n.CFG["cortex_url"] = good
        self.looks(1, later=n.LONGEST_GAP)
        self.assertEqual(self.sent(), ["2"])

    def test_a_refusal_is_final_and_logged_without_content(self):
        Cortex.answers = [422]
        self.looks(5, later=n.LONGEST_GAP)
        self.assertEqual(len(Cortex.got), 1)
        self.assertEqual(self.outbox.outcome(2), "refused")
        self.assertIn("meeting 2 refused (422)", self.log.getvalue())
        for private in ("first", "secret", "thread"):
            self.assertNotIn(private, self.log.getvalue())

    def test_gives_up_on_a_meeting_with_no_text(self):
        Vexa.texts[2] = []
        self.looks(n.EMPTY_LOOKS + 1)
        self.assertEqual(self.outbox.outcome(2), "empty")
        Vexa.texts = {}  # fetching it again would fail and show up below
        self.looks(3)
        self.assertEqual((Cortex.got, self.outbox.later), ([], {}))

    def test_the_record_stays_small_without_sending_anything_twice(self):
        Vexa.meetings = [ended(i, f"2026-12-24T1{i}:00:00Z") for i in (1, 2, 3)]
        Vexa.texts = {i: [said(1, "A", "x")] for i in (1, 2, 3)}
        with unittest.mock.patch.object(n, "REMEMBERED", 2):
            self.looks(5)
        self.assertEqual(self.sent(), ["1", "2", "3"])
        self.assertEqual(len(self.outbox.done), 2)

    def test_words_spoken_during_a_pause_never_reach_cortex(self):
        servers = [n.serve(h, "127.0.0.1", 0, self.state) for h in (Whisper, n.Relay)]
        self.servers += servers
        n.CFG.update(whisper=f"http://127.0.0.1:{servers[0].server_port}", relay_token="t")

        def heard():  # what Vexa would save: exactly what the relay answers
            raw = n.call("POST", f"http://127.0.0.1:{servers[1].server_port}/v1/audio/transcriptions",
                         flac_upload(20), {"Authorization": "Bearer t"})[1]
            return [{**x, "speaker": "A"} for x in json.loads(raw)["segments"]]

        Whisper.meanwhile = None
        self.state.pause()
        during = heard()
        self.state.resume()
        self.state.visits[""]["pauses"] = [[time.time() - 30, time.time() - 10]]  # Vexa resends the paused audio
        Vexa.texts[2] = during + heard()
        self.looks()
        self.assertIn("late", Cortex.got[0][2]["text"])
        self.assertNotIn("early", Cortex.got[0][2]["text"])

    def test_the_panel_says_what_became_of_a_meeting_only_when_sending_is_on(self):
        def listed():
            auth = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
            url = f"http://127.0.0.1:{self.servers[2].server_port}/api/meetings"
            return json.loads(n.call("GET", url, headers=auth)[1])["meetings"][0]

        self.looks()
        self.assertNotIn("cortex", listed())
        self.servers[2].outbox = self.outbox
        self.assertEqual(listed()["cortex"], "sent")


class PageScript(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_pages_script_parses(self):
        """A stray backslash in PAGE would leave every button dead."""
        script = re.search(r"<script>(.*)</script>", n.PAGE, re.S)[1]
        done = subprocess.run(["node", "--check", "-"], input=script.encode(), capture_output=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr.decode())


if __name__ == "__main__":
    unittest.main()
