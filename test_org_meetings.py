import contextlib
import io
import json
import os
import stat
import tempfile
import time
import unittest
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote

import notetaker as n
import org_meetings as o
import test_notetaker as t

TENANT, CLIENT = "11111111-2222-3333-4444-555555555555", "66666666-7777-8888-9999-000000000000"
LINK = "https://teams.microsoft.com/l/meetup-join/19%3ameeting_{}%40thread.v2/0?context=x"
STARTED, ENDED = "#microsoft.graph.callStartedEventMessageDetail", "#microsoft.graph.callEndedEventMessageDetail"


def stamp(ago):
    return datetime.fromtimestamp(time.time() - ago, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.1234567Z")


def event(kind=STARTED, who="ana", ago=20, call="call-1"):
    return {"id": f"{call}-{kind[-20:]}", "createdDateTime": stamp(ago), "messageType": "systemEventMessage",
            "eventDetail": {"@odata.type": kind, "callId": call, "initiator": {"user": {"id": who}}}}


def said(ago=5, number="m1"):
    return {"id": number, "createdDateTime": stamp(ago), "messageType": "message", "eventDetail": None}


def chat(name="one", updated=20, written=None, organizer="ana", kind="meeting", link=True):
    return {"id": f"19:meeting_{name}@thread.v2", "chatType": kind, "topic": name,
            "createdDateTime": stamp(max(updated, 20)), "lastUpdatedDateTime": stamp(updated),
            "lastMessagePreview": None if written is None else said(written),  # system lines never show here
            "onlineMeetingInfo": {"joinWebUrl": LINK.format(name), "organizer": {"id": organizer}} if link else None}


def thread(name, *messages):
    """A chat's messages, newest first."""
    return {f"19:meeting_{name}@thread.v2": list(messages)}


class Microsoft(n.Base):
    chats, messages, asked, refuse = {}, {}, [], {}

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.body().decode()).items()}
        self.asked.append(("token", form))
        if form.get("client_secret") != "good-secret":
            return self.reply(401, {"error": "invalid_client", "error_description": "AADSTS7000215: Invalid secret.\r\nmore"})
        self.reply(200, {"access_token": "t", "expires_in": 3600})

    def do_GET(self):
        self.asked.append(("get", self.path))
        if self.path.startswith("/users?"):
            if "page2" in self.path:
                return self.reply(200, {"value": [{"id": "ben"}]})
            host = f"http://127.0.0.1:{self.server.server_port}"
            return self.reply(200, {"value": [{"id": "room"}, {"id": "ana"}, {"id": "guest", "userType": "Guest"},
                                              {"id": "gone", "accountEnabled": False}],
                                    "@odata.nextLink": host + "/users?page2"})
        parts = self.path.split("?")[0].split("/")
        if parts[1] == "users":
            person = parts[2]
            if person in self.refuse:
                return self.reply(self.refuse[person], {"error": {"message": "Missing role permissions."}})
            return self.reply(200, {"value": self.chats.get(person, [])})
        if unquote(parts[2]) in self.refuse:
            return self.reply(self.refuse[unquote(parts[2])], {"error": {"message": "No reading that chat."}})
        return self.reply(200, {"value": self.messages.get(unquote(parts[2]), [])})


class Meetings(unittest.TestCase):
    def setUp(self):
        server = n.serve(Microsoft, "127.0.0.1", 0, None)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}"
        for name, value in (("LOGIN", url), ("GRAPH", url)):
            self.addCleanup(setattr, o, name, getattr(o, name))
            setattr(o, name, value)
        Microsoft.chats, Microsoft.messages, Microsoft.asked, Microsoft.refuse = {}, {}, [], {"room": 404}
        self.joins, self.titles, self.answer = [], [], "joined"
        self.path = os.path.join(tempfile.mkdtemp(), "microsoft.json")
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.org = self.start()

    def join(self, link, title):
        self.joins.append(link)
        self.titles.append(title)
        return self.answer

    def start(self):
        return o.OrgMeetings(self.path, self.join, pace=0)

    def connect(self):
        self.assertIsNone(self.org.connect(TENANT, CLIENT, "good-secret"))

    def look(self, times=1):
        for _ in range(times):
            self.org.tick()
        return self.joins

    def test_connecting_keeps_the_secret_private(self):
        self.connect()
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(self.org.status()["people"], 3)  # no guests, no disabled accounts; both pages
        self.assertNotIn("good-secret", json.dumps(self.org.status()))
        self.assertTrue(self.start().on())  # and after a restart

    def test_wrong_details_are_refused_and_nothing_is_kept(self):
        for tenant, client, secret in (("x", CLIENT, "s"), (TENANT, "y", "s"), (TENANT, CLIENT, " "),
                                       (TENANT, CLIENT, TENANT)):
            self.assertTrue(self.org.connect(tenant, client, secret))
        self.assertEqual(Microsoft.asked, [])
        self.assertEqual(self.org.connect(TENANT, CLIENT, "bad"), "AADSTS7000215: Invalid secret.")
        Microsoft.refuse = {"room": 403, "ana": 403, "ben": 403}  # admin consent not granted
        self.assertEqual(self.org.connect(TENANT, CLIENT, "good-secret"), "Missing role permissions.")
        self.assertEqual((self.org.on(), os.path.exists(self.path)), (False, False))

    def test_joins_a_meeting_anyone_starts_once(self):
        self.connect()
        meet_now = chat("now")
        Microsoft.chats = {"ana": [meet_now], "ben": [meet_now]}  # the chat is in both people's lists
        Microsoft.messages = thread("now", event())
        self.assertEqual(self.look(3), [LINK.format("now")])
        self.assertEqual(self.org.status()["last"]["result"], "joined")
        self.assertEqual(self.titles, ["now"])
        self.org = self.start()
        self.assertEqual(self.look(), [LINK.format("now")])  # nor again after a restart

    def test_finds_the_start_behind_later_lines_and_waits_while_busy(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("now")]}
        Microsoft.messages = thread("now", said(), said(8, "m0"), event())
        self.answer = "busy"
        self.look(3)
        self.answer = "joined"
        self.look(2)
        self.assertEqual(len(self.joins), 4)  # three times busy, then in

    def test_a_meeting_whose_chat_is_old_is_noticed_once_something_is_written_in_it(self):
        self.connect()
        Microsoft.chats = {"ana": [{**chat("weekly", updated=90000, written=10), "topic": ""}]}
        Microsoft.messages = thread("weekly", said(), event())
        self.assertEqual(self.look(), [LINK.format("weekly")])
        self.assertEqual(self.titles, [None])

    def test_leaves_other_chats_and_meetings_alone(self):
        self.connect()
        Microsoft.chats = {"ana": [
            chat("quiet", updated=90000),
            chat("longago"),
            chat("over"),
            chat("private", kind="oneOnOne", link=False),
            chat("outsiders", organizer="other"),
            chat("chatter"),  # nobody started a call in it
        ]}
        Microsoft.messages = {**thread("quiet", event(call="q")), **thread("longago", event(ago=900, call="a")),
                              **thread("over", event(ENDED, call="b"), event(call="b")),
                              **thread("private", event(call="c")), **thread("outsiders", event(who="stranger", call="d")),
                              **thread("chatter", said())}
        self.assertEqual(self.look(2), [])
        self.assertIsNone(self.org.error)

    def test_a_chat_that_may_not_be_read_does_not_hide_the_others(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("theirs"), chat("now")]}
        Microsoft.messages = thread("now", event())
        Microsoft.refuse = {"room": 404, "19:meeting_theirs@thread.v2": 403}
        self.assertEqual(self.look(), [LINK.format("now")])
        self.assertIsNone(self.org.error)
        Microsoft.chats = {"ana": [chat("theirs")]}
        self.look()
        self.assertEqual(self.org.error, "No reading that chat.")

    def test_gives_up_on_a_meeting_it_cannot_get_into(self):
        self.connect()
        Microsoft.chats = {"ben": [chat("x", organizer="other")]}
        Microsoft.messages = thread("x", event(who="ben"))
        self.answer = "Vexa answered 500"
        self.assertEqual(len(self.look(5)), o.TRIES)

    def test_says_what_is_wrong_and_recovers(self):
        self.connect()
        Microsoft.refuse = {"room": 403, "ana": 403, "ben": 403}
        self.look()
        self.assertEqual(self.org.status()["error"], "Missing role permissions.")
        Microsoft.refuse = {"room": 404}
        self.look()
        self.assertIsNone(self.org.status()["error"])

    def test_turning_off_forgets_everything(self):
        self.connect()
        self.org.disconnect()
        Microsoft.chats, Microsoft.messages = {"ana": [chat("now")]}, thread("now", event())
        self.assertEqual((self.look(), self.org.status(), os.path.exists(self.path)), ([], {"on": False}, False))


class PanelAndJoining(unittest.TestCase):
    setUp = t.Tests.setUp
    tearDown = t.Tests.tearDown
    ui = t.Tests.ui

    def test_the_page_turns_it_on_and_off(self):
        self.assertEqual(self.ui("GET", "/api/microsoft")[0], 404)  # not started
        calls = []

        class Org:
            def status(self):
                return {"on": False}

            def connect(self, *given):
                calls.append(given)
                return None if given[2] == "s" else "no"

            def disconnect(self):
                calls.append("off")

        self.servers[2].org = Org()
        self.assertEqual(self.ui("GET", "/api/microsoft", password="wrong")[0], 401)
        self.assertEqual(self.ui("POST", "/api/microsoft/disconnect", csrf=False)[0], 403)
        self.assertEqual(calls, [])
        self.assertEqual(self.ui("POST", "/api/microsoft/connect", {"tenant": "a"})[0], 400)
        for secret, status in (("s", 200), ("wrong", 400)):
            body = {"tenant": "a", "client": "b", "secret": secret}
            self.assertEqual(self.ui("POST", "/api/microsoft/connect", body)[0], status)
        self.assertEqual(self.ui("POST", "/api/microsoft/disconnect")[0], 200)
        self.assertEqual(calls, [("a", "b", "s"), ("a", "b", "wrong"), "off"])

    def test_joining_a_started_meeting(self):
        link = LINK.format("x")
        self.assertEqual(n.join_started(self.state, "https://teams.example.com/x"), "not a Teams link")
        self.assertEqual(n.join_started(self.state, link), "joined")
        sent = next(c[2] for c in t.Vexa.calls if c[1] == "/bots")
        self.assertEqual((sent["meeting_url"], sent["recording_enabled"], self.state.meeting_id), (link, False, 7))
        t.Vexa.bots[:] = [{"id": 7, "native_meeting_id": "19:meeting_x@thread.v2"}]
        self.assertEqual(n.join_started(self.state, link), "already")
        self.assertEqual(n.join_started(self.state, LINK.format("y")), "busy")

    def test_the_title_of_a_joined_meeting_is_passed_on(self):
        noted = []
        for title in (None, "Interview Jane Doe"):
            t.Vexa.bots.clear()
            self.assertEqual(n.join_started(self.state, LINK, title, lambda *x: noted.append(x)), "joined")
        self.assertEqual(noted, [(7, "Interview Jane Doe")])

        def full_disk(*given):
            raise OSError

        t.Vexa.bots.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(n.join_started(self.state, LINK, "x", full_disk), "joined")


if __name__ == "__main__":
    unittest.main()
