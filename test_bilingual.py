"""deploy/bilingual.py with the models and Vexa stood in for."""
import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
import wave
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).parent / "deploy"))
import bilingual as b  # noqa: E402

NUMPY = importlib.util.find_spec("numpy") is not None
AV = importlib.util.find_spec("av") is not None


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


class Storing(unittest.TestCase):
    """look() with storage on."""
    setUp = Finished.setUp

    def turn_on(self):
        os.makedirs(os.path.join(b.DATA, "archive"))
        with open(os.path.join(b.DATA, "archive", "settings.json"), "w") as f:
            f.write("{}")

    def look(self, later, works=True, saves=True):
        b.look(self.written + later, lambda name: self.ran.append("rewrite") or works,
               lambda name: self.ran.append("record") or saves)

    def test_nothing_is_recorded_while_storage_is_off(self):
        self.look(600)
        self.assertEqual(self.ran, ["rewrite"])
        self.assertFalse(os.path.exists(self.folder))

    def test_records_after_the_rewrite_then_deletes_the_audio(self):
        self.turn_on()
        self.look(600)
        self.assertEqual(self.ran, ["rewrite", "record"])
        self.assertFalse(os.path.exists(self.folder))

    def test_records_only_once_the_rewrite_is_given_up(self):
        self.turn_on()
        for _ in range(3):
            self.look(600, works=False)
        self.assertEqual(self.ran, ["rewrite"] * 3 + ["record"])
        self.assertFalse(os.path.exists(self.folder))

    def test_a_failed_recording_is_tried_again_without_another_rewrite(self):
        self.turn_on()
        self.look(600, saves=False)
        self.look(700, saves=False)
        self.assertTrue(os.path.exists(self.folder))
        self.look(800)
        self.assertEqual(self.ran, ["rewrite", "record", "record", "record"])
        self.assertFalse(os.path.exists(self.folder))

    def test_old_audio_is_recorded_without_a_rewrite_and_kept_at_most_a_week(self):
        self.turn_on()
        self.look(25 * 3600, saves=False)
        self.assertTrue(os.path.exists(self.folder))
        self.look(8 * 24 * 3600, saves=False)
        self.assertEqual(self.ran, ["record", "record"])
        self.assertFalse(os.path.exists(self.folder))

    def test_a_folder_without_audio_needs_no_recording(self):
        self.turn_on()
        os.remove(os.path.join(self.folder, "1000.pcm"))
        self.look(600)
        self.assertEqual(self.ran, ["rewrite"])
        self.assertFalse(os.path.exists(self.folder))


@unittest.skipUnless(NUMPY, "needs numpy")
class Record(unittest.TestCase):
    """The recording itself."""

    def setUp(self):
        Finished.setUp(self)
        Storing.turn_on(self)
        os.remove(os.path.join(self.folder, "1000.pcm"))
        self.track(10_000, [1000] * 16000)
        self.track(10_500, [32000] * 16000)  # overlaps the first by half a second
        self.track(13_000, [-5] * 8000)      # after a second and a half of nothing
        self.target = os.path.join(b.DATA, "archive", "audio", "7")

    def track(self, began, samples):
        import numpy

        numpy.asarray(samples, numpy.int16).tofile(os.path.join(self.folder, f"{began}.pcm"))

    def test_tracks_share_one_timeline_and_are_clipped(self):
        import numpy

        with mock.patch.object(b, "BLOCK", 7000):  # blocks that cut through the tracks
            sound = numpy.concatenate(list(b.mixed(b.tracks(self.folder))))
        self.assertEqual(len(sound), 56000)
        for low, high, value in [(0, 8000, 1000), (8000, 16000, 32767), (16000, 24000, 32000),
                                 (24000, 48000, 0), (48000, 56000, -5)]:
            self.assertTrue((sound[low:high] == value).all(), (low, high))

    def test_writes_wav_when_m4a_cannot_be_made(self):
        def broken(path, blocks):
            with open(path, "wb") as f:
                f.write(b"half")
            raise RuntimeError

        with mock.patch.object(b, "write_m4a", broken):
            b.record("7")
        with wave.open(self.target + ".wav") as w:
            self.assertEqual((w.getnchannels(), w.getframerate(), w.getnframes()), (1, 16000, 56000))
        self.assertEqual(os.listdir(os.path.dirname(self.target)), ["7.wav"])

    @unittest.skipUnless(AV, "needs av")
    def test_writes_a_mono_m4a_of_the_right_length(self):
        import av

        b.record("7")
        self.assertEqual(os.listdir(os.path.dirname(self.target)), ["7.m4a"])
        with av.open(self.target + ".m4a") as f:
            self.assertEqual(f.streams.audio[0].codec_context.name, "aac")
            self.assertEqual(f.streams.audio[0].codec_context.layout.name, "mono")
            self.assertAlmostEqual(f.duration / 1e6, 3.5, delta=0.2)

    def test_a_meeting_deleted_while_being_recorded_is_not_kept(self):
        def write(path, blocks):
            with open(path, "wb") as f:
                f.write(b"x")
            shutil.rmtree(self.folder)

        with mock.patch.object(b, "write_m4a", write):
            b.record("7")
        self.assertEqual(os.listdir(os.path.dirname(self.target)), [])


if __name__ == "__main__":
    unittest.main()
