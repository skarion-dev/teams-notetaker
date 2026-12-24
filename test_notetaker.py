"""Runs against stand-ins for Vexa and Whisper: python3 -m unittest -v"""
import base64
import contextlib
import http.client
import io
import json
import os
import tempfile
import time
import unittest
import unittest.mock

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
        self.state.pauses = [[time.time() - 30, time.time() - 10]]  # Vexa resends the paused audio afterwards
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


if __name__ == "__main__":
    unittest.main()
