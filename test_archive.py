import contextlib
import io
import json
import os
import re
import stat
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, unquote

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy"))
import archive as a  # noqa: E402

TENANT, CLIENT = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
SITE = "https://contoso.sharepoint.com/sites/Recruiting/SitePages/Home.aspx"
HOOK = "https://hooks.example.com/alert"


class Fake(BaseHTTPRequestHandler):
    """SharePoint as far as the archive uses it. server.fail holds [method, pattern, status, times, after, headers]."""

    def log_message(self, *args):
        pass

    def reply(self, status, body=None, headers=()):
        raw = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("Content-Length", str(len(raw))), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def handle_one(self):
        s, body = self.server, self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = unquote(self.path)
        with s.lock:
            s.asked.append((self.command, path, self.headers.get("Authorization"), dict(self.headers)))
            rule = next((r for r in s.fail if r[0] == self.command and re.search(r[1], path) and r[3]), None)
            if rule:
                rule[3] -= 1
                if not rule[4]:
                    return self.reply(rule[2], {"error": {"message": "injected"}}, rule[5])
            status, answer = self.route(s, path, body)
            if rule:  # the work was done but the answer got lost
                return self.reply(rule[2], {}, rule[5])
        self.reply(status, answer)

    do_GET = do_POST = do_PUT = do_DELETE = handle_one

    def route(self, s, path, body):
        if path.endswith("/oauth2/v2.0/token"):
            if parse_qs(body.decode())["client_secret"][0] not in s.secrets:
                return 401, {"error": "invalid_client", "error_description": "Invalid secret.\r\nmore"}
            s.tokens += 1
            return 200, {"access_token": f"t{s.tokens}", "expires_in": 3600}
        if path == "/hook":
            s.alerts.append(json.loads(body)["attachments"][0]["content"]["body"][0]["text"])
            return 200, None
        if path.startswith("/upload/"):
            upload = s.uploads[path]
            first, last, size = map(int, re.match(r"bytes (\d+)-(\d+)/(\d+)", self.headers["Content-Range"]).groups())
            upload["data"][first:last + 1] = body
            if last + 1 < size:
                return 202, {"nextExpectedRanges": [f"{last + 1}-"]}
            item = s.put(upload["parent"], upload["name"], bytes(upload["data"]))
            return 201, {"id": item, "size": len(upload["data"]) - s.short}
        if (self.headers.get("Authorization") or "")[7:] in s.expired:
            return 401, {"error": {"message": "expired"}}
        if path.startswith("/sites/contoso"):
            return 200, {"id": "site1", "displayName": "Recruiting"}
        if path == "/sites/site1/drive":
            return 200, {"id": "d1"}
        found = re.fullmatch(r"/drives/d1/root(?::/(.*?))?(:?/children)?", path)
        if found:
            parts = found[1].split("/") if found[1] else []
            at = s.find(parts)
            if at is None:
                return 404, {"error": {"message": "no such item"}}
            if not found[2]:
                return 200, s.describe(at)
            name = json.loads(body)["name"]
            if s.child(at, name):
                return 409, {"error": {"message": "exists"}}
            return 201, s.describe(s.make(at, name, None))
        found = re.fullmatch(r"/drives/d1/items/(\w+):/(.+):/(content|createUploadSession)", path)
        if found:
            parent, name = found[1], found[2]
            if found[3] == "content":
                return 201, s.describe(s.put(parent, name, body))
            url = f"/upload/{len(s.uploads)}"
            s.uploads[url] = {"parent": parent, "name": name, "data": bytearray()}
            return 200, {"uploadUrl": s.url + url}
        item = path.rsplit("/", 1)[1]
        if item not in s.items:
            return 404, {"error": {"message": "gone"}}
        del s.items[item]
        return 204, None


class Server(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Fake)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.lock = threading.Lock()
        self.items, self.count = {"root": (None, "", None)}, 0  # id -> (parent, name, bytes or None for a folder)
        self.asked, self.fail, self.alerts, self.uploads = [], [], [], {}
        self.secrets, self.expired, self.tokens, self.short = {"good-secret"}, set(), 0, 0

    def child(self, parent, name):
        return next((k for k, v in self.items.items() if v[0] == parent and v[1] == name), None)

    def find(self, parts):
        at = "root"
        for part in parts:
            at = at and self.child(at, part)
        return at

    def make(self, parent, name, data):
        self.count += 1
        self.items[f"i{self.count}"] = (parent, name, data)
        return f"i{self.count}"

    def put(self, parent, name, data):
        old = self.child(parent, name)
        if old:
            self.items[old] = (parent, name, data)
        return old or self.make(parent, name, data)

    def describe(self, item):
        return {"id": item, "webUrl": f"https://contoso.sharepoint.com/item/{item}"}

    def paths(self):
        def path(k):
            parent, name, _ = self.items[k]
            return name if parent == "root" else f"{path(parent)}/{name}"

        return {path(k): v[2] for k, v in self.items.items() if k != "root"}


def talk(*pairs):
    return [{"time": "2026-12-24T14:30:00Z", "speaker": who, "text": text} for who, text in pairs]


class Saving(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        real = a.http_json

        def local(method, url, *args, **kwargs):  # the alert link must be https, so it is redirected here
            return real(method, url.replace(HOOK, self.server.url + "/hook"), *args, **kwargs)

        for name, value in (("LOGIN", self.server.url), ("GRAPH", self.server.url), ("http_json", local)):
            patch = mock.patch.object(a, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        quiet = contextlib.redirect_stdout(io.StringIO())
        self.log = quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.folder = os.path.join(tempfile.mkdtemp(), "archive")
        self.meetings, self.text = [], {}
        self.archive = self.start()
        self.now = time.time() + 100

    def start(self):
        return a.Archive(self.folder, lambda: [dict(m) for m in self.meetings], self.text.get,
                         lambda lines, minutes: ("x.txt", "".join(f"{x['speaker']}: {x['text']}\n" for x in lines)))

    def connect(self, secret="good-secret", site=SITE, alert=HOOK, zone="UTC", told=True):
        return self.archive.connect(TENANT, CLIENT, secret, site, alert, zone, told)

    def meet(self, number=17, title="Interview Jane Doe", lines=(("Ana", "Hello"),), audio=b"sound", **more):
        began = self.now - 50 + number / 1000
        self.meetings.append({"id": number, "began": began, "ended": began + 1, "title": title, "waiting": False,
                              **more})
        self.text[number] = talk(*lines)
        if audio:
            os.makedirs(os.path.join(self.folder, "audio"), exist_ok=True)
            with open(self.recording(number), "wb") as f:
                f.write(audio)
        return f"{number}-{int(began)}"

    def recording(self, number=17):
        return os.path.join(self.folder, "audio", f"{number}.m4a")

    def rounds(self, count=2, step=4000):
        for _ in range(count):
            self.now += step
            self.archive.tick(self.now)

    def stored(self, ending):
        return [p for p in self.server.paths() if p.endswith(ending)]

    def test_connect(self):
        self.assertIn("told", self.connect(told=False))
        self.assertIn("Secret ID", self.connect(secret=CLIENT))
        self.assertEqual(self.connect(secret="bad"), "Invalid secret.")
        self.assertIn("sharepoint.com", self.connect(site="https://example.com/sites/x"))
        self.assertIn("sharepoint.com", self.connect(site="https://contoso.sharepoint.com/"))
        self.assertIn("https://", self.connect(alert="http://example.com"))
        self.server.fail.append(["POST", "children", 403, 1, False, ()])
        self.assertIn("write access", self.connect())
        self.server.fail.append(["POST", "hook", 500, 1, False, ()])
        self.assertIn("test alert", self.connect())
        self.assertFalse(self.archive.status()["on"])
        self.assertFalse(os.path.exists(os.path.join(self.folder, "settings.json")))
        self.assertIsNone(self.connect(zone="Nowhere/Town"))
        path = os.path.join(self.folder, "settings.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(self.archive.settings["zone"], "UTC")
        self.assertEqual((self.archive.status()["site"], self.archive.status()["alerts"]), ("Recruiting", True))
        self.assertEqual(sorted(self.server.paths()), ["Calls", "Candidates"])
        self.assertNotIn("good-secret", json.dumps(self.archive.status()))

    def test_one_call_end_to_end(self):
        self.connect(zone="Asia/Dhaka")
        self.archive.note_title(17, 'Interview: "Jane" / Doe?. ')
        self.meet()
        self.rounds(1)
        self.assertEqual(self.stored("transcript.txt"), [])  # the text may still grow
        self.rounds(1)
        [audio] = self.stored("audio.m4a")
        self.assertRegex(audio, r"^Calls/\d{4}/\d{4}-\d\d-\d\d \d{4} Interview Jane Doe \(17\)/audio.m4a$")
        self.assertEqual(self.server.paths()[audio], b"sound")
        self.assertTrue(self.server.paths()[self.stored("transcript.txt")[0]].startswith(b"\xef\xbb\xbfAna: Hello"))
        self.assertFalse(os.path.exists(self.recording()))
        seen = self.archive.calls()["17"]
        self.assertEqual((seen["audio"], seen["saving"]), (True, False))
        self.assertTrue(seen["url"].startswith("https://contoso"))
        self.assertEqual(self.archive.status()["waiting"], 0)

    def test_big_recording_in_pieces_without_token(self):
        self.connect()
        data = bytes(range(256)) * 10
        self.meet(audio=data)
        with mock.patch.object(a, "CHUNK", 1000):
            self.rounds()
        self.assertEqual(self.server.paths()[self.stored("audio.m4a")[0]], data)
        pieces = [x for x in self.server.asked if x[1].startswith("/upload/")]
        self.assertEqual([x[3]["Content-Range"] for x in pieces],
                         ["bytes 0-999/2560", "bytes 1000-1999/2560", "bytes 2000-2559/2560"])
        self.assertEqual({x[2] for x in pieces}, {None})

    def test_failure_at_each_step(self):
        steps = [("GET", "root:/Calls"), ("POST", "children"), ("PUT", "transcript"), ("POST", "createUploadSession"),
                 ("PUT", "upload"), ("PUT", r"\.url"), ("POST", "token")]
        self.connect()
        self.archive.set_candidates("Jane Doe")
        for number, (method, pattern) in enumerate(steps, 1):
            for after in (False, True):
                number += 100 * after
                self.archive.graph.access = None
                self.server.fail.append([method, pattern, 500, 1, after, ()])
                self.meet(number)
                self.rounds(2)
                self.rounds(3)
                folders = [p for p in self.server.paths() if p.endswith(f"({number})")]
                self.assertEqual(len(folders), 1, (method, pattern, after))
                self.assertEqual(self.server.paths()[folders[0] + "/audio.m4a"], b"sound")
                self.assertEqual(len(self.stored(f"({number}).url")), 1, (method, pattern, after))
                self.assertFalse(os.path.exists(self.recording(number)))
                self.server.fail.clear()

    def test_local_file_stays_until_sizes_agree(self):
        self.connect()
        self.meet()
        self.server.short = 1
        self.rounds(4)
        self.assertTrue(os.path.exists(self.recording()))
        self.assertTrue(self.archive.calls()["17"]["saving"])
        self.server.short = 0
        self.rounds(2)
        self.assertFalse(os.path.exists(self.recording()))
        self.assertEqual(len(self.stored("audio.m4a")), 1)

    def test_throttling_and_expired_token(self):
        self.connect()
        self.server.fail.append(["PUT", "transcript", 429, 1, False, (("Retry-After", "600"),)])
        self.meet()
        self.meet(18)
        self.rounds(2)
        self.assertEqual(self.stored("audio.m4a"), [])  # the whole round stops
        asked = len(self.server.asked)
        self.rounds(1, step=300)
        self.assertEqual(len(self.server.asked), asked)
        self.rounds(2)
        self.assertEqual(len(self.stored("audio.m4a")), 2)
        self.server.expired.add(f"t{self.server.tokens}")
        self.meet(19)
        self.rounds(4)
        self.assertEqual(len(self.stored("audio.m4a")), 3)

    def test_matching(self):
        def of(names, title="", speakers=(), said=""):
            people = [{"name": n.split(",")[0], "others": n.split(",")[1:]} for n in names]
            return a.match(people, title, list(speakers), talk(("Ana", said)))

        jane = ["Jane Doe"]
        self.assertEqual(of(jane, "Interview JANE  DOE today"), (jane, []))
        self.assertEqual(of(jane, speakers=["Jane Doe (Guest)"]), (jane, []))
        self.assertEqual(of(jane, speakers=["Jane Doe - Acme"]), ([], jane))
        self.assertEqual(of(jane, said="then jane doe said"), ([], jane))
        self.assertEqual(of(jane, "Chat with Jane"), ([], jane))
        self.assertEqual(of(jane, said="Jane said"), ([], []))
        self.assertEqual(of(jane, "Janet Doel"), ([], []))
        self.assertEqual(of(jane, "Doe, Jane"), ([], jane))
        self.assertEqual(of(["Cher"], "Cher interview"), ([], ["Cher"]))
        self.assertEqual(of(["Jane Doe,Janie D"], "Janie D"), (jane, []))
        self.assertEqual(of(["Jane Doe,JD Smith", "John Roe,JD Smith"], "JD Smith"), ([], ["Jane Doe", "John Roe"]))
        both = ["Ann Lee", "Mary Ann Lee"]
        self.assertEqual(of(both, "Mary Ann Lee"), (["Mary Ann Lee"], ["Ann Lee"]))
        self.assertEqual(of(both, "Mary Ann Lee and Ann Lee"), (both, []))
        bangla = ["রহিম উদ্দিন"]
        self.assertEqual(of(bangla, "সাক্ষাৎকার: রহিম উদ্দিন"), (bangla, []))
        self.assertEqual(of(bangla, said="রহিম উদ্দিন এসেছেন"), ([], bangla))
        self.assertEqual(of(bangla, "রহম উদদন"), ([], []))

    def test_several_candidates_share_one_original(self):
        self.connect()
        self.archive.set_candidates("Jane Doe\nJohn Roe")
        self.meet(title="Panel Jane Doe and John Roe")
        self.rounds()
        self.assertEqual(len(self.stored("audio.m4a")), 1)
        links = sorted(self.stored(".url"))
        self.assertEqual([p.split("/")[1] for p in links], ["Jane Doe", "John Roe"])
        url = self.archive.calls()["17"]["url"]
        self.assertEqual(self.server.paths()[links[0]], f"[InternetShortcut]\r\nURL={url}\r\n".encode())
        self.assertEqual(self.archive.calls()["17"]["filed"], ["Jane Doe", "John Roe"])

    def test_review(self):
        self.connect()
        self.archive.set_candidates("Jane Doe\nJohn Roe")
        self.meet(title="Sync", lines=[("Ana", "about Jane Doe")])
        self.rounds()
        self.assertEqual(self.archive.calls()["17"]["maybe"], ["Jane Doe"])
        self.assertIsNone(self.archive.decide("17", "Jane Doe", True))
        self.assertIsNone(self.archive.decide(17, "New: Person", True))
        self.assertTrue(self.archive.calls()["17"]["saving"])  # until the links are there
        self.rounds(1)
        self.assertFalse(self.archive.calls()["17"]["saving"])
        self.assertEqual(self.archive.calls()["17"]["filed"], ["Jane Doe", "New Person"])
        self.assertIn("New Person", self.archive.status()["candidates"])
        self.assertIsNone(self.archive.decide(17, "jane doe", False))
        self.archive.set_candidates("Jane Doe\nAna")  # a reviewed call is left alone
        self.rounds(1)
        seen = self.archive.calls()["17"]
        self.assertEqual((seen["filed"], seen["maybe"]), (["New Person"], []))
        self.assertEqual(len(self.stored(".url")), 1)
        self.assertNotIn("not saved", self.log.getvalue())
        self.assertIn("not stored", self.archive.decide(99, "Jane Doe", True))

    def test_list_pasted_later(self):
        self.connect()
        self.meet()
        self.rounds()
        self.assertIn("Line 2", self.archive.set_candidates("A B\n..\n"))
        self.assertIsNone(self.archive.set_candidates("Jane Doe, JD\n\njane doe\n"))
        self.assertEqual(self.archive.status()["candidates"], ["Jane Doe, JD"])
        self.assertTrue(self.archive.wake.is_set())
        self.rounds(1)
        self.assertEqual(self.archive.calls()["17"]["filed"], ["Jane Doe"])

    def test_deleted_midway(self):
        self.connect()
        self.meet(audio=b"x" * 2500)
        real = a.http_json

        def deleting(method, url, *args, **kwargs):
            if "/upload/" in url:
                self.archive.forget("17")
            return real(method, url, *args, **kwargs)

        with mock.patch.object(a, "CHUNK", 1000), mock.patch.object(a, "http_json", deleting):
            self.rounds(5)
        self.assertEqual(len([x for x in self.server.asked if x[1].startswith("/upload/")]), 1)
        self.assertFalse(os.path.exists(self.recording()))
        self.assertEqual(self.archive.calls(), {})
        self.assertEqual(self.stored("audio.m4a"), [])

    def test_secret_replaced_and_disconnect(self):
        self.connect()
        since = self.archive.settings["since"]
        self.meet()
        self.server.secrets = {"new-secret"}
        self.assertEqual(self.connect(), "Invalid secret.")
        self.assertIsNone(self.connect(secret="new-secret"))
        self.assertEqual(self.archive.settings["since"], since)
        self.assertTrue(os.path.exists(self.recording()))
        self.archive.disconnect()
        self.assertFalse(os.path.exists(self.recording()))
        self.assertFalse(self.archive.status()["on"])
        self.assertTrue(os.path.exists(os.path.join(self.folder, "calls.json")))

    def test_older_and_empty_calls(self):
        self.connect()
        self.meet(1)
        self.meetings[0]["began"] = self.archive.settings["since"] - 5
        self.meet(2, lines=[], audio=None)
        self.rounds(a.EMPTY_LOOKS + 2)
        self.assertEqual(self.server.paths().keys(), {"Calls", "Candidates"})
        self.assertFalse(os.path.exists(self.recording(1)))
        self.assertEqual((self.archive.calls(), self.archive.status()["waiting"]), ({}, 0))

    def test_alerts(self):
        self.connect()
        del self.server.alerts[:]
        self.meet(audio=None)
        self.rounds()
        self.rounds()
        self.assertEqual(len(self.server.alerts), 1)  # saved without audio, told once
        self.assertIn("without audio", self.archive.status()["problem"])
        self.server.secrets = set()
        self.archive.graph.access = None
        self.meet(18)
        self.rounds(3, step=4000)  # over 3 h: late as well
        self.rounds(3, step=100)
        self.assertEqual(sorted(t.split()[0] for t in self.server.alerts[1:]), ["Finished", "Microsoft"])
        self.server.secrets = {"good-secret"}
        self.rounds(2)
        self.assertNotIn("sign-in", self.archive.status()["problem"])
        del self.server.alerts[:]
        self.meetings.append({"id": 20, "began": self.now, "ended": None, "title": "", "waiting": True})
        self.rounds(1, step=a.LATE_AFTER + 1)
        self.assertEqual(self.server.alerts, [])
        self.rounds(1, step=a.LATE_WAITING)
        self.assertEqual(len(self.server.alerts), 1)
        self.archive.finished = mock.Mock(side_effect=RuntimeError("Jane Doe"))
        self.rounds(3, step=2000)
        self.assertEqual(len(self.server.alerts), 2)
        said = " ".join(self.server.alerts) + self.log.getvalue() + self.archive.status()["problem"]
        self.assertNotRegex(said, "Jane|Interview|http|secret-")

    def test_restart(self):
        self.connect()
        self.archive.set_candidates("Jane Doe")
        self.meet()
        self.server.fail.append(["PUT", "upload", 500, 1, False, ()])
        self.rounds()
        self.archive = self.start()
        self.meetings[0]["title"] = "Renamed"  # the folder begun before keeps its name
        self.rounds()
        self.assertEqual(len([p for p in self.server.paths() if p.endswith("(17)")]), 1)
        self.assertEqual(len(self.stored(".url")), 1)
        self.archive = self.start()
        asked = len(self.server.asked)
        self.rounds()
        self.assertEqual(len(self.server.asked), asked)


if __name__ == "__main__":
    unittest.main()
