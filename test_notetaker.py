"""Runs against stand-ins for Vexa and Whisper: python3 -m unittest -v"""
import base64
import http.client
import json
import os
import tempfile
import time
import unittest

import notetaker as n

LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x%40thread.v2/0"


def flac_upload(seconds, rate=16000):
    v = (rate << 44) | (15 << 36) | int(seconds * rate)
    return b"--x\r\n\r\nfLaC" + bytes(14) + v.to_bytes(8, "big") + bytes(16) + b"\r\n--x--"


def said(second, speaker, text):
    return {"start": second, "absolute_start_time": f"2026-12-24T17:37:{second:02d}.000000Z",
            "speaker": speaker, "text": text}


class Vexa(n.Base):
    bots, calls = [], []
    meetings = [{"id": 1, "start_time": "2026-12-23T10:00:00Z"},
                {"id": 2, "start_time": "2026-12-24T17:37:16Z"},
                {"id": 3, "start_time": "2026-12-24T18:00:00Z"},  # got in, nobody spoke
                {"id": 4, "start_time": None}]                    # never got in
    texts = {1: [said(1, "B", "older")], 2: [said(40, "Zo\u00eb", " second "), said(32, "A", "first")],
             3: [said(1, "A", "  ")], 4: [said(1, "A", "never")]}

    def do_GET(self):
        if self.path == "/bots/status":
            return self.reply(200, {"running_bots": self.bots})
        if self.path.startswith("/meetings?"):
            return self.reply(200, {"meetings": self.meetings})
        if self.path.startswith("/transcripts/by-id/"):
            number = int(self.path.rsplit("/", 1)[1])
            if number not in self.texts:
                return self.reply(404, {"detail": "not found"})
            return self.reply(200, {"segments": self.texts[number]})
        self.reply(200, {"segments": [{"speaker": "A", "text": "hello", "completed": True}]})

    def do_POST(self):
        self.calls.append(("POST", self.path, json.loads(self.body())))
        self.bots.append({"native_meeting_id": "19:meeting_x@thread.v2"})
        self.reply(201, {"native_meeting_id": "19:meeting_x@thread.v2"})

    def do_DELETE(self):
        self.calls.append(("DELETE", self.path, None))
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
        self.servers = [n.serve(h, "127.0.0.1", 0, self.state) for h in (Vexa, Whisper, n.Panel, n.Relay)]
        urls = [f"http://127.0.0.1:{s.server_port}" for s in self.servers]
        n.CFG.update(vexa=urls[0], whisper=urls[1], vexa_key="k", relay_token="t", user="u", password="p")
        self.panel, self.relay = urls[2], urls[3]
        Vexa.bots.clear()
        Vexa.calls.clear()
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

    def test_join_pause_resume_leave(self):
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": "https://evil.example/x"})[0], 400)
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": LINK})[0], 201)
        self.assertFalse(Vexa.calls[0][2]["recording_enabled"])
        self.assertEqual(self.ui("POST", "/api/join", {"meeting_url": LINK})[0], 409)
        self.ui("POST", "/api/pause")
        self.assertTrue(json.loads(self.ui("GET", "/api/state")[1])["paused"])
        self.ui("POST", "/api/resume")
        self.assertFalse(json.loads(self.ui("GET", "/api/state")[1])["paused"])
        self.assertEqual(self.ui("POST", "/api/leave")[0], 200)
        self.assertEqual(Vexa.calls[-1][:2], ("DELETE", "/bots/teams/19%3Ameeting_x%40thread.v2"))


if __name__ == "__main__":
    unittest.main()
