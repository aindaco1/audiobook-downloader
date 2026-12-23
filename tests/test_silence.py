import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import audio
import preferences
import repair
import silence


class Silence(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(preferences, "HOME", root))
        self.path = root / "Orbit.m4b"

    def recording(self):
        marks = repair.timed_chapters([(0, "Arrival"), (42, "The Return"), (83, "Afterword")], 85)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=85",
                        "-f", "ffmetadata", "-i", "pipe:0", "-map", "0:a", "-map_chapters", "1",
                        "-af", "volume=0:enable='between(t,4,39)+between(t,45,81)'",
                        "-c:a", "aac", "-movie_timescale", "44100", "-f", "ipod", self.path],
                       input=repair.chapter_metadata(marks), check=True)

    def test_preserve_pauses_speech_and_chapter_boundaries(self):
        def cuts(gaps, markers=()):
            return list(silence.intervals(gaps, markers, 100, 44100))
        self.assertFalse(cuts([(0, 29.99), (31, 50)]))
        self.assertFalse(cuts([(0, 20), (20.2, 40)]))
        self.assertFalse(cuts([(0, 20), (20.01, 40)]))
        self.assertFalse(cuts([(0, 100)]))
        self.assertFalse(cuts([(0, 40)], [dict(start=10, end=50)]))
        self.assertFalse(cuts([(1, 101)]))
        [(first, stop)] = cuts([(2, 10), (10.07, 45), (45.01, 60)])
        self.assertLessEqual(3.5, first / 44100)
        self.assertGreaterEqual(58.5, stop / 44100)
        self.assertGreater((stop - first) / 44100, 54)

    def test_real_cuts_preserve_packet_data_and_named_chapters(self):
        self.recording()
        original = self.path.read_bytes()
        before = audio.inspect(self.path)
        preview = repair.run(self.path, dry_run=True)
        self.assertTrue(64 < preview["trimmed"] < 66)
        self.assertEqual(original, self.path.read_bytes())
        self.assertFalse((self.path.parent / "M4B Originals").exists())
        result = repair.run(self.path)
        self.assertEqual(preview["trimmed"], result["trimmed"])
        self.assertEqual(Path(result["backup"]).read_bytes(), original)
        restored = audio.inspect(self.path, full=True)
        self.assertAlmostEqual(before["duration"] - restored["duration"], result["trimmed"], places=5)
        self.assertEqual([m["title"] for m in restored["chapters"]], ["Arrival", "The Return", "Afterword"])
        self.assertAlmostEqual(restored["chapters"][1]["start"], 10, delta=.1)
        self.assertAlmostEqual(restored["chapters"][2]["start"], 18, delta=.1)
        self.assertEqual(repair.run(self.path)["status"], "unchanged")

    def test_failed_trim_keeps_audio_but_still_tags_and_can_be_disabled(self):
        self.recording()
        original = repair.packet_hash(self.path)
        with patch.object(silence.Trim, "matches", return_value=False) as verify:
            result = repair.run(self.path)
            verify.assert_called_once()
        self.assertNotIn("trimmed", result)
        self.assertIn(repair.TRIM_SKIPPED, result["report"]["warnings"])
        self.assertEqual(repair.packet_hash(self.path), original)
        self.assertEqual(audio.inspect(self.path)["stream_language"], "eng")
        (preferences.HOME / "settings.json").write_text(json.dumps(dict(trimSilence=False)))
        with patch("silence.pauses") as detect:
            self.assertEqual(repair.run(self.path)["status"], "unchanged")
            detect.assert_not_called()

    def test_reject_packet_loss_or_wrong_offset_outside_planned_gap(self):
        plan = silence.Trim(44100, [(1024, 2048)])
        def packets(*items):
            yield b"#tb 0: 1/44100\n"
            for t, value in items:
                yield f"0,{t},{t},1024,32,{value}\n".encode()
        source = [(0, "a"), (1024, "b"), (2048, "c")]
        self.assertTrue(plan.matches(packets(*source), packets(source[0], (1024, "c"))))
        for tail in ([], [(2048, "c")], [(1024, "d")], source[1:]):
            self.assertFalse(plan.matches(packets(*source), packets(source[0], *tail)))
        self.assertFalse(plan.matches(packets(source[0], source[2]), packets(source[0], (1024, "c"))))

    def test_nero_he_aac_requires_exact_core_rate_and_delay(self):
        stream = dict(codec_name="aac", profile="HE-AAC", sample_rate="22050", time_base="1/11025",
                      start_pts=1168, duration_ts=8192)
        tags = {"itunsmpb": " 00000000 00000920 0000024C 0000000000001494"}
        def timing(**changes):
            return audio.playback_timing({**stream, **changes}, tags, 8192/11025, [])[0]
        self.assertEqual(timing(), round((8192 - 1168)/11025, 6))
        for mismatch in (dict(duration_ts=8191), dict(profile="LC"), dict(start_pts=1167), dict(time_base="1/22050")):
            self.assertEqual(timing(**mismatch), 8192/11025)
