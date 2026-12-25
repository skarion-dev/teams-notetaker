"""deploy/privacy.py: the lists of meetings the notetaker never joins by itself."""
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import unittest

sys.path.append(str(pathlib.Path(__file__).parent / "deploy"))
import privacy as p  # noqa: E402


class Lists(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "private.json")

    def saved(self, words=(), people=()):
        lists = p.Privacy(self.path)
        self.assertIsNone(lists.save(list(words), list(people)))
        return lists

    def test_without_a_file_the_default_words_apply_and_nobody_is_private(self):
        lists = p.Privacy(self.path)
        self.assertEqual(lists.status(), {"words": p.DEFAULT_WORDS, "people": [], "error": None})
        self.assertEqual(p.DEFAULT_WORDS, ["hr", "human resources", "legal", "private", "confidential",
                                           "disciplinary", "grievance", "performance review", "termination",
                                           "payroll"])
        self.assertTrue(lists.title("Payroll run"))
        self.assertFalse(lists.person("ana@example.com", "Sales"))
        self.assertFalse(os.path.exists(self.path))

    def test_words_match_whole_words_and_phrases_in_any_case_and_spacing(self):
        lists = p.Privacy(self.path)
        for title in ("HR: x", "weekly hr", "(Legal)", "Performance  \t Review", "performance\nreview",
                      "Human\u00a0Resources sync", "hr_sync", "Q3/payroll"):
            self.assertTrue(lists.title(title), title)
        for title in ("three", "chrome", "hrs", "paralegal", "performance of the review", "privately", "", None):
            self.assertFalse(lists.title(title), title)

    def test_words_are_plain_text_and_any_case(self):
        lists = self.saved(words=["C++", "  Board   Meeting ", "straße"])
        self.assertTrue(lists.title("c++ hiring"))
        self.assertTrue(lists.title("BOARD MEETING"))
        self.assertTrue(lists.title("STRASSE"))
        self.assertFalse(lists.title("cc"))
        self.assertFalse(lists.title("payroll"))  # the saved list replaces the default one

    def test_an_entry_with_an_at_sign_is_an_email_and_any_other_a_department(self):
        lists = self.saved(people=["Ana@Example.com", "People  Operations"])
        self.assertTrue(lists.person("ana@example.COM"))
        self.assertTrue(lists.person(department="people operations"))
        self.assertTrue(lists.person("ben@example.com", "People Operations"))
        for email, department in (("ben@example.com", "Sales"), (None, None), ("", ""),
                                  ("people operations", None), (None, "ana@example.com")):
            self.assertFalse(lists.person(email, department), (email, department))

    def test_saving_is_private_to_the_server_and_outlasts_a_restart(self):
        with open(self.path + ".tmp", "w") as f:
            f.write("left behind")
        os.chmod(self.path + ".tmp", 0o644)
        self.saved(words=["a", "A", " ", "b"], people=["x@example.com"])
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertFalse(os.path.exists(self.path + ".tmp"))
        again = p.Privacy(self.path)
        self.assertEqual((again.words, again.people, again.error), (["A", "b"], ["x@example.com"], None))

    def test_emptied_lists_stay_empty(self):
        self.saved()
        lists = p.Privacy(self.path)
        self.assertEqual((lists.words, lists.people, lists.title("HR payroll")), ([], [], False))

    def test_what_is_not_two_lists_of_text_is_not_saved(self):
        lists = self.saved(words=["x"])
        for words, people in (("x", []), ([1], []), ([], None), (["y" * 201], []), (["y"], [{}]),
                              ([str(i) for i in range(501)], [])):
            self.assertTrue(lists.save(words, people), (words, people))
        self.assertEqual(p.Privacy(self.path).words, ["x"])

    def test_a_save_that_cannot_be_written_changes_nothing(self):
        lists = p.Privacy(os.path.join(self.path, "no", "folder.json"))
        self.assertIn("Could not save", lists.save([], []))
        self.assertEqual(lists.words, p.DEFAULT_WORDS)

    def test_a_file_that_cannot_be_used_makes_everything_private_until_saved_again(self):
        for text in ("{", "[]", '{"words": []}', '{"words": "hr", "people": []}', '{"words": [], "people": [1]}',
                     "\udcff", None):
            with self.subTest(text):
                if os.path.isdir(self.path):
                    os.rmdir(self.path)
                if text is None:  # there, but it cannot be opened
                    os.remove(self.path)
                    os.mkdir(self.path)
                else:
                    with open(self.path, "wb") as f:
                        f.write(text.encode("utf-8", "surrogateescape"))
                lists = p.Privacy(self.path)
                self.assertEqual(lists.status()["error"], p.UNREADABLE)
                self.assertTrue(lists.title("Lunch"))
                self.assertTrue(lists.title(None))
                self.assertTrue(lists.person())
                self.assertTrue(lists.person("a@example.com", "Sales"))
        os.rmdir(self.path)
        with open(self.path, "w") as f:
            f.write("{")
        lists = p.Privacy(self.path)
        self.assertIsNone(lists.save(["hr"], []))
        self.assertEqual((lists.error, lists.title("Lunch"), lists.person()), (None, False, False))
        with open(self.path) as f:
            self.assertEqual(json.load(f), {"words": ["hr"], "people": []})

    def test_threads_saving_and_asking_at_once_see_whole_lists(self):
        lists, wrong = self.saved(words=["one"], people=["a@example.com"]), []

        def save():
            for i in range(100):
                lists.save(["one", f"two{i}"], ["a@example.com"])

        def ask():
            for _ in range(500):
                if not (lists.title("one") and lists.person("a@example.com")):
                    wrong.append(1)

        threads = [threading.Thread(target=f) for f in (save, save, ask, ask)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
