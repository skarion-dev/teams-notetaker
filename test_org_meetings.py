import base64
import contextlib
import io
import json
import os
import stat
import tempfile
import time
import unittest
import unittest.mock
from datetime import datetime, timezone
from urllib.parse import parse_qs, quote, unquote

import notetaker as n
import org_meetings as o
import privacy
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
    members, unlisted, records, token = {}, {}, {}, "t"

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.body().decode()).items()}
        self.asked.append(("token", form))
        if form.get("client_secret") != "good-secret":
            return self.reply(401, {"error": "invalid_client", "error_description": "AADSTS7000215: Invalid secret.\r\nmore"})
        self.reply(200, {"access_token": self.token, "expires_in": 3600})

    def do_GET(self):
        self.asked.append(("get", self.path))
        if self.path.startswith("/users?"):
            if "page2" in self.path:
                return self.reply(200, {"value": [{"id": "ben", **self.records.get("ben", {})}]})
            host = f"http://127.0.0.1:{self.server.server_port}"
            return self.reply(200, {"value": [{"id": "room"}, {"id": "ana", **self.records.get("ana", {})},
                                              {"id": "guest", "userType": "Guest", **self.records.get("guest", {})},
                                              {"id": "gone", "accountEnabled": False}],
                                    "@odata.nextLink": host + "/users?page2"})
        parts = self.path.split("?")[0].split("/")
        if parts[-1] == "members":
            name = unquote(parts[2])
            if name in self.unlisted:
                return self.reply(self.unlisted[name], {"error": {"message": "No list of members."}})
            found = self.members.get(name, [{"userId": "ana"}])
            if "page2" not in self.path and len(found) > 1:
                host = f"http://127.0.0.1:{self.server.server_port}"
                return self.reply(200, {"value": found[:1], "@odata.nextLink": host + self.path + "?page2"})
            return self.reply(200, {"value": found[1:] if "page2" in self.path else found})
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
        Microsoft.members, Microsoft.unlisted, Microsoft.records, Microsoft.token = {}, {}, {}, "t"
        self.joins, self.titles, self.answer = [], [], "joined"
        folder = tempfile.mkdtemp()
        self.path = os.path.join(folder, "microsoft.json")
        self.privacy = privacy.Privacy(os.path.join(folder, "private.json"))
        self.log = io.StringIO()
        quiet = contextlib.redirect_stdout(self.log)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.org = self.start()

    def join(self, link, title):
        self.joins.append(link)
        self.titles.append(title)
        return self.answer

    def start(self):
        return o.OrgMeetings(self.path, self.join, pace=0, privacy=self.privacy)

    def lists(self, words=(), people=()):
        self.assertIsNone(self.privacy.save(list(words), list(people)))

    def asked_for(self, part):
        return [path for kind, path in Microsoft.asked if kind == "get" and part in path]

    def assert_left_alone(self, *titles):
        """Nothing was joined, and nothing on the page or in the log names the meeting."""
        self.assertEqual(self.joins, [])
        shown = json.dumps(self.org.status()) + self.log.getvalue()
        for title in titles:
            self.assertNotIn(title, shown)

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
        self.assertEqual(self.titles, [""])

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

    def test_tells_the_title_to_the_one_who_joins(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("standup")]}
        Microsoft.messages = thread("standup", event())
        self.look()
        self.assertEqual(self.titles, ["standup"])

    def test_a_private_title_is_left_alone_before_any_message_is_read(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("HR: salaries")]}
        Microsoft.messages = thread("HR: salaries", event())
        self.look(3)
        self.assert_left_alone("salaries")
        self.assertEqual(self.asked_for("/messages"), [])
        self.assertEqual(self.org.status()["skipped"], 1)  # one meeting, however often it is seen
        self.assertIsNone(self.org.error)

    def test_a_private_organiser_is_left_alone_before_any_message_is_read(self):
        Microsoft.records = {"ben": {"department": "People Operations"}}
        self.connect()
        self.lists(people=["people operations"])
        Microsoft.chats = {"ana": [chat("catchup", organizer="ben")]}
        Microsoft.messages = thread("catchup", event())
        self.look()
        self.assert_left_alone("catchup")
        self.assertEqual((self.asked_for("/messages"), self.org.status()["skipped"]), ([], 1))

    def test_a_meeting_a_private_person_starts_is_left_alone(self):
        for record, entry in (({"mail": "Ben@Example.com"}, "ben@example.com"),
                              ({"userPrincipalName": "ben@example.com"}, "BEN@example.com"),
                              ({"department": "Legal team"}, "legal TEAM")):
            with self.subTest(entry):
                Microsoft.records, self.joins = {"ben": record}, []
                self.org = self.start()
                self.connect()
                self.lists(people=[entry])
                Microsoft.chats = {"ana": [chat("catchup")]}
                Microsoft.messages = thread("catchup", event(who="ben"))
                self.look(2)
                self.assert_left_alone("catchup")
                self.assertEqual(self.org.status()["skipped"], 1)

    def test_a_meeting_with_a_private_person_in_its_chat_is_left_alone(self):
        Microsoft.records = {"ben": {"department": "Board"}, "guest": {"mail": "lawyer@firm.example"}}
        self.connect()
        Microsoft.chats = {"ana": [chat("catchup")]}
        Microsoft.messages = thread("catchup", event())
        for entry, member in (("board", {"userId": "ben"}), ("lawyer@firm.example", {"userId": "guest"}),
                              ("out@other.example", {"userId": "x", "email": "Out@Other.example"})):
            with self.subTest(entry):
                self.joins = []
                self.lists(people=[entry])
                Microsoft.members = {"19:meeting_catchup@thread.v2": [{"userId": "ana"}, member]}  # on the second page
                self.look()
                self.assert_left_alone("catchup")

    def test_with_no_people_listed_the_members_are_not_asked_for(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("standup")]}
        Microsoft.messages = thread("standup", event())
        self.assertEqual(len(self.look()), 1)
        self.assertEqual(self.asked_for("/members"), [])

    def test_members_that_cannot_be_read_join_nothing(self):
        for how in (403, 500, "empty"):
            with self.subTest(how):
                Microsoft.asked, Microsoft.unlisted, Microsoft.members, self.joins = [], {}, {}, []
                if how == "empty":
                    Microsoft.members = {"19:meeting_catchup@thread.v2": []}
                else:
                    Microsoft.unlisted = {"19:meeting_catchup@thread.v2": how}
                self.org = self.start()
                self.connect()
                self.lists(people=["someone@example.com"])
                Microsoft.chats = {"ana": [chat("catchup")]}
                Microsoft.messages = thread("catchup", event())
                self.look(o.TRIES + 2)
                self.assert_left_alone("catchup")
                self.assertEqual(len(self.asked_for("/members")), o.TRIES)
                self.assertEqual(self.org.status()["last"]["result"], "could not check who is in it")

    def test_being_told_to_wait_while_reading_members_is_not_a_try(self):
        self.connect()
        self.lists(people=["someone@example.com"])
        Microsoft.chats = {"ana": [chat("catchup")]}
        Microsoft.messages = thread("catchup", event())
        Microsoft.unlisted = {"19:meeting_catchup@thread.v2": 429}
        self.look(o.TRIES + 1)
        self.assertEqual((self.joins, self.org.error), ([], "No list of members."))
        Microsoft.unlisted = {}
        self.assertEqual(len(self.look()), 1)

    def test_private_people_are_not_asked_for_their_chats(self):
        Microsoft.records = {"ben": {"mail": "ben@example.com"}}
        self.lists(people=["ben@example.com"])
        self.connect()
        self.look()
        self.assertEqual(self.asked_for("/users/ben/chats"), [])
        self.assertTrue(self.asked_for("/users/ana/chats"))
        self.lists()  # and the change counts at the next look, with the list of people still the same
        self.look()
        self.assertTrue(self.asked_for("/users/ben/chats"))

    def test_a_changed_list_takes_effect_without_a_restart(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("roadmap")]}
        Microsoft.messages = thread("roadmap", event())
        self.lists(words=["roadmap"])
        self.look()
        self.assert_left_alone("roadmap")
        self.lists(words=["salary"])
        self.assertEqual(self.look(), [LINK.format("roadmap")])

    def test_a_title_listed_later_is_no_longer_shown(self):
        self.connect()
        Microsoft.chats = {"ana": [chat("roadmap")]}
        Microsoft.messages = thread("roadmap", event())
        self.answer = "busy"
        self.look()
        self.assertEqual(self.org.status()["last"]["title"], "roadmap")
        self.lists(words=["roadmap"])
        self.assertIsNone(self.org.status()["last"])
        self.look()
        self.assertNotIn("roadmap", json.dumps(self.org.status()) + self.log.getvalue())

    def test_lists_that_cannot_be_read_join_nothing_until_saved_again(self):
        self.connect()
        with open(self.privacy.path, "w") as f:
            f.write("{")
        self.privacy = privacy.Privacy(self.privacy.path)
        self.org = self.start()
        Microsoft.chats = {"ana": [chat("standup")]}
        Microsoft.messages = thread("standup", event())
        Microsoft.asked = []
        self.look(2)
        self.assert_left_alone("standup")
        self.assertEqual((self.org.status()["error"], Microsoft.asked), (privacy.UNREADABLE, []))
        self.assertEqual(self.org.connect(TENANT, CLIENT, "good-secret"), privacy.UNREADABLE)
        self.lists(words=privacy.DEFAULT_WORDS)
        self.assertEqual(len(self.look()), 1)
        self.assertIsNone(self.org.status()["error"])

    def test_without_lists_given_the_ones_beside_the_state_apply(self):
        self.org = o.OrgMeetings(self.path, self.join, pace=0)
        self.connect()
        Microsoft.chats = {"ana": [chat("payroll")]}
        Microsoft.messages = thread("payroll", event())
        self.look()
        self.assert_left_alone("payroll")

    def test_an_app_that_may_do_more_is_turned_away(self):
        def token(*roles):
            claims = base64.urlsafe_b64encode(json.dumps({"roles": roles}).encode()).decode().rstrip("=")
            return f"header.{claims}.signature"

        Microsoft.token = token("User.Read.All", "Mail.Read", "Chat.Read.All", "Files.ReadWrite.All")
        problem = self.org.connect(TENANT, CLIENT, "good-secret")
        self.assertIn("Files.ReadWrite.All, Mail.Read. Remove them from the app", problem)
        self.assertEqual((self.org.on(), os.path.exists(self.path), self.asked_for("/")), (False, False, []))
        Microsoft.token = token("User.Read.All", "Chat.Read.All")
        self.connect()
        self.assertNotIn("extra", self.org.status())

    def test_an_app_connected_before_is_only_told_about_what_it_may_do(self):
        self.connect()
        claims = base64.urlsafe_b64encode(b'{"roles": ["Mail.Read", "Chat.Read.All"]}').decode().rstrip("=")
        Microsoft.token = f"h.{claims}.s"
        self.org = self.start()
        Microsoft.chats = {"ana": [chat("standup")]}
        Microsoft.messages = thread("standup", event())
        self.assertEqual(len(self.look()), 1)
        self.assertEqual(self.org.status()["extra"], ["Mail.Read"])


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
        self.assertEqual(n.join_started(self.state, link, "Weekly"), "joined")
        sent = next(c[2] for c in t.Vexa.calls if c[1] == "/bots")
        self.assertEqual((sent["meeting_url"], sent["recording_enabled"]), (link, False))
        self.assertEqual((self.state.running, self.state.title(7)), (["7"], "Weekly"))
        self.assertEqual(n.join_started(self.state, link), "already")
        self.assertEqual(n.join_started(self.state, LINK.format("y")), "busy")

    def test_a_second_meeting_is_joined_without_touching_the_first_ones_pause(self):
        with unittest.mock.patch.dict(n.CFG, max_meetings=2):
            self.assertEqual(n.join_started(self.state, LINK.format("x"), "One"), "joined")
            self.state.pause(7)
            self.assertEqual(n.join_started(self.state, LINK.format("y"), "Two"), "joined")
            self.assertEqual(n.join_started(self.state, LINK.format("y"), "Two"), "already")
            self.assertEqual(n.join_started(self.state, LINK.format("z"), "Three"), "busy")
        self.assertEqual((self.state.paused(["7"]), self.state.paused(["8"])), (True, False))
        self.assertEqual((self.state.title(7), self.state.title(8)), ("One", "Two"))


if __name__ == "__main__":
    unittest.main()
