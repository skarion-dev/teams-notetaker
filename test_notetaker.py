"""Runs against stand-ins for Vexa and Whisper: python3 -m unittest -v"""
import base64
import http.client
import json
import os
import random
import struct
import tempfile
import time
import unittest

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
    meetings = [{"id": 1, "start_time": "2026-12-23T10:00:00Z"},
                {"id": 2, "start_time": "2026-12-24T17:37:16Z"},
                {"id": 3, "start_time": "2026-12-24T18:00:00Z"},  # got in, nobody spoke
                {"id": 4, "start_time": None}]                    # never got in
    texts = {1: [said(1, "B", "older")], 2: [said(40, "Zo\u00eb", " second "), said(32, "A", "first")],
             3: [said(1, "A", "  ")], 4: [said(1, "A", "never")]}

    def do_GET(self):
        if self.path == "/bots/status":
            return self.reply(200, {"running_bots": self.bots})
        if self.path == "/user/calendars":
            return self.reply(200, {"calendars": self.calendars})
        if self.path == "/user/calendar/sync":
            return self.reply(200, {"last_sync": "2026-12-25T01:00:00+00:00", "last_error": None})
        if self.path.startswith("/meetings?status=scheduled"):
            return self.reply(200, {"meetings": self.planned})
        if self.path.startswith("/meetings?"):
            return self.reply(200, {"meetings": self.meetings})
        if self.path.startswith("/transcripts/by-id/"):
            number = int(self.path.rsplit("/", 1)[1])
            if number not in self.texts:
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
        self.bots.append({"id": 7, "native_meeting_id": "19:meeting_x@thread.v2"})
        self.reply(201, {"id": 7, "native_meeting_id": "19:meeting_x@thread.v2"})

    def do_DELETE(self):
        self.calls.append(("DELETE", self.path, None))
        if self.path.startswith("/user/calendars/"):
            self.calendars.clear()
        elif self.path.startswith("/meetings/"):
            self.planned[:] = [m for m in self.planned if m["id"] != int(self.path.rsplit("/", 1)[1])]
        else:
            self.bots.clear()
        self.reply(200, {"status": "stopping"})


class Whisper(n.Base):
    hits, meanwhile, got = 0, None, b""

    def do_POST(self):
        Whisper.got = self.body()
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
        for kept in (Vexa.bots, Vexa.calls, Vexa.calendars, Vexa.planned):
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

        self.state.reset("19:x", 7)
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

    def test_meeting_still_to_be_checked_is_listed_even_with_no_lines(self):
        os.makedirs(os.path.join(self.data, "audio", "3"))  # all Bangla: the English model may hear nothing
        listed = {m["id"]: m for m in json.loads(self.ui("GET", "/api/meetings")[1])["meetings"]}
        self.assertTrue(listed[3]["pending"])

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
        self.state.pauses = [[now - 30, now - 10]]  # clip covers now-20 to now
        self.assertEqual(self.audio()[1]["text"], "late")

    def test_unknown_length_after_pause_returns_nothing(self):
        now = time.time()
        out = n.strip_paused({"text": "x", "segments": []}, now, None, [[now - 20, now - 5]])
        self.assertEqual(out["text"], "")

    def test_pause_survives_restart(self):
        self.state.pause()
        self.assertTrue(n.State(self.path).paused_since)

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
        self.assertEqual((self.state.meeting, self.state.meeting_id, len(self.kept(11))), ("19:a", 11, 1))
        Vexa.bots.clear()
        n.follow(self.state)
        self.speak(3)  # after it ended
        self.assertEqual(len(self.kept(11)), 1)

    def test_a_pause_lasts_until_a_different_meeting_begins(self):
        Vexa.bots.append({"id": 11, "native_meeting_id": "19:a"})
        self.ui("POST", "/api/pause")  # before the watcher has noticed this meeting
        n.follow(self.state)
        self.assertTrue(self.state.paused_since)
        Vexa.bots.clear()
        n.follow(self.state)
        Vexa.bots.append({"id": 11, "native_meeting_id": "19:a"})  # a blip, not a new meeting
        n.follow(self.state)
        self.assertTrue(self.state.paused_since)
        Vexa.bots[:] = [{"id": 12, "native_meeting_id": "19:b"}]
        n.follow(self.state)
        self.assertFalse(self.state.paused_since)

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
                         ("https://outlook.example/c.ics", True, "Skarion Notetaker"))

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
        self.assertEqual(n.State(self.path).meeting_id, 7)
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": LINK})[0], 409)
        self.ui("POST", "/api/pause")
        self.assertTrue(json.loads(self.ui("GET", "/api/state")[1])["paused"])
        self.ui("POST", "/api/resume")
        self.assertFalse(json.loads(self.ui("GET", "/api/state")[1])["paused"])
        self.assertEqual(self.ui("POST", "/api/leave")[0], 200)
        self.assertEqual(Vexa.calls[-1][:2], ("DELETE", "/bots/teams/19%3Ameeting_x%40thread.v2"))


if __name__ == "__main__":
    unittest.main()
