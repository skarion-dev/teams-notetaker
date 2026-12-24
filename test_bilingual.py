"""deploy/bilingual.py with the models and Vexa stood in for."""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent / "deploy"))
import bilingual as b  # noqa: E402


class Rewrite(unittest.TestCase):
    def rewrite(self, heard, segments=()):
        """heard: [(start, end, how likely Bangla, how likely English, text)]"""
        self.loaded, self.said = [], []

        def transcriber(language):
            self.loaded.append(language)

            def say(pieces):
                self.said.append(pieces)
                words = " ".join(heard[i][4] for i in pieces if heard[i][4])
                return f"{language}: {words}" if words else " . "

            return say

        utterances = [(start, end, i) for i, (start, end, *_) in enumerate(heard)]
        return b.rewrite(utterances, lambda i: heard[i][2:4], transcriber, list(segments))

    def test_an_english_meeting_is_left_alone(self):
        # Noise the detector leans Bangla on, and a short Bangla-sounding blip, are not someone speaking Bangla.
        self.assertIsNone(self.rewrite([(0, 5, 0.0, 0.99, "hello"), (5, 9, 0.03, 0.01, "uh"), (9, 10, 0.6, 0.1, "x")]))
        self.assertEqual(self.loaded, [])

    def test_each_language_goes_to_its_own_model_in_the_order_spoken(self):
        lines = self.rewrite([(100, 105, 0.01, 0.92, "hello"),
                              (106, 110, 0.13, 0.05, "আমার কাজ"),
                              (111, 114, 0.01, 0.72, "মিটিং টেস্ট করা"),  # not clearly English
                              (115, 116, 0.0, 0.9, "")],
                             [(100, 105, "Rian"), (106, 116, "Zoë")])
        self.assertEqual([(x["speaker"], x["text"]) for x in lines],
                         [("Rian", "en: hello"), ("Zoë", "bn: আমার কাজ মিটিং টেস্ট করা")])
        self.assertEqual(lines[0]["time"], "1970-01-01T00:01:40Z")
        self.assertEqual(self.loaded, ["bn", "en"])

    def test_one_speakers_neighbouring_pieces_are_taken_together(self):
        bangla = (0.9, 0.0)
        lines = self.rewrite([(0, 4, *bangla, "a"), (5, 9, *bangla, "b"),  # together
                              (20, 24, *bangla, "c"),                      # after a long pause
                              (25, 40, *bangla, "d"), (41, 50, *bangla, "e"),  # too long for one go
                              (51, 54, 0.0, 0.99, "f"),                    # another language
                              (55, 58, *bangla, "g")],                     # another speaker
                             [(0, 54, "A"), (55, 58, "B")])
        self.assertEqual([x["text"] for x in lines], ["bn: a b", "bn: c d", "bn: e", "en: f", "bn: g"])
        self.assertEqual(self.said[0], [0, 1])

    def test_speaker_is_whoever_spoke_then_or_just_beside(self):
        names = [(0, 4, "A"), (4, 20, "B")]
        self.assertEqual(b.speaker_at(2, 10, names), "B")
        self.assertEqual(b.speaker_at(28, 30, names), "B")
        self.assertEqual(b.speaker_at(100, 101, names), "Speaker")
        self.assertEqual(b.speaker_at(1, 2, []), "Speaker")


class Finished(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = mock.patch.object(b, "DATA", folder.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.folder = os.path.join(folder.name, "audio", "7")
        os.makedirs(self.folder)
        with open(os.path.join(self.folder, "1000.pcm"), "wb") as f:
            f.write(b"\0\0")
        self.written = os.path.getmtime(os.path.join(self.folder, "1000.pcm"))
        self.ran = []
        self.meeting_on = False
        patcher = mock.patch.object(b, "busy", lambda: self.meeting_on)
        patcher.start()
        self.addCleanup(patcher.stop)

    def look(self, later, works=True):
        b.look(self.written + later, lambda name: self.ran.append(name) or works)

    def test_waits_for_the_audio_to_stop_and_for_no_meeting_to_be_on(self):
        self.look(b.QUIET - 10)
        self.meeting_on = True
        self.look(600)
        self.assertEqual(self.ran, [])
        self.meeting_on = False
        self.look(600)
        self.assertEqual(self.ran, ["7"])
        self.assertFalse(os.path.exists(self.folder))

    def test_gives_up_after_three_failures_and_deletes_the_audio(self):
        for _ in range(2):
            self.look(600, works=False)
            self.assertTrue(os.path.exists(self.folder))
        self.look(600, works=False)
        self.assertEqual(self.ran, ["7"] * 3)
        self.assertFalse(os.path.exists(self.folder))

    def test_a_meeting_deleted_while_being_rewritten_is_not_brought_back(self):
        def rewrite(*_):
            shutil.rmtree(self.folder)
            return [{"time": "2026-12-24T17:37:32Z", "speaker": "A", "text": "x"}]

        with mock.patch.multiple(b, utterances=lambda folder: [(0, 1, None)], rewrite=rewrite,
                                 detector=lambda: None, who_spoke=lambda number: []):
            b.meeting("7")
        self.assertFalse(os.path.exists(os.path.join(b.DATA, "transcripts", "7.json")))

    def test_never_keeps_audio_longer_than_a_day(self):
        self.look(25 * 3600)
        self.assertEqual(self.ran, [])
        self.assertFalse(os.path.exists(self.folder))


if __name__ == "__main__":
    unittest.main()
