import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mutagen.mp4 import MP4

import audio
import chapters
import covers
import engine
import repair
from select_books import Book


class PostProcessing(unittest.TestCase):
    def test_tags_are_consistent_and_idempotent(self):
        original = {"©nam": ["Orbit (read by Robin Day)"], "©alb": ["Orbit Vol. 1"],
                    "©ART": ["Ann Li, Robin Day"], "aART": ["Ann Li"], "©wrt": ["Robin Day"],
                    "©gen": ["Fiction"], "stik": [1], "soal": ["Orbit Vol. 1"], "©pub": ["Books"]}
        tags = repair.normalize(original)
        self.assertEqual(tags["©nam"], tags["©alb"])
        self.assertEqual(tags["soal"], ["Orbit"])
        self.assertEqual(tags["©nrt"], ["Robin Day"])
        self.assertEqual(tags["©ART"], tags["aART"])
        self.assertEqual(tags["aART"], ["Ann Li"])
        self.assertEqual(tags["stik"], [2])
        self.assertEqual(tags["©gen"], ["Audiobook"])
        self.assertEqual(tags["----:com.apple.iTunes:ORIGINAL GENRE"], [b"Fiction"])
        self.assertEqual(tags, repair.normalize(tags))
        self.assertEqual(original["©gen"], ["Fiction"])
        self.assertEqual(repair.normalize({"©nam": ["1984"], "©alb": ["Disc 1"]})["©alb"], ["1984"])

    def test_structured_provider_facts(self):
        b = Book("Example", "A Writer", lang="English", chapters="38", named=True,
                 files=["a.m4b"], codec="AAC", channels=2, kbps=86, size=288000000, cover=True)
        facts = engine.offer(b, 0)["facts"]
        self.assertEqual(facts["Audio"], "AAC 86 kb/s")
        self.assertEqual(facts["Chapters"], "38 named chapters")
        self.assertEqual(facts["Channels"], "Stereo")
        self.assertNotIn("Edition", facts)

    def test_retagged_recording_requires_exact_audio_and_runtime(self):
        candidates = list(repair.RECIPES.values())
        rule = next(r for r in candidates if r.get("title") == "Children of Dune" and r.get("duration"))
        report = dict(chapters=[], duration=rule["duration"])
        key = lambda: rule["packet_sha256"]
        self.assertEqual(chapters.unmarked(report, candidates, key), rule)
        self.assertIsNone(chapters.unmarked(report, candidates, lambda: "other"))
        self.assertIsNone(chapters.unmarked(dict(report, duration=rule["duration"]+1), candidates, key))
        self.assertIsNone(chapters.unmarked(dict(report, chapters=[{}]), candidates, key))

    def setUp(self):
        self.asin = "B123456789"
        self.data = dict(asin=self.asin, isAccurate=True, runtimeLengthMs=4000, chapters=[
            dict(title="Opening", startOffsetMs=0, lengthMs=2000),
            dict(title="Story", startOffsetMs=2000, lengthMs=2000)])

    def test_ambiguous_or_mismatched_catalog_is_skipped(self):
        tags = {"asin": [self.asin]}
        lookup = Mock()
        report = {"duration": 4, "chapters": []}
        with patch("chapters.quiet_boundary", return_value=True) as gap:
            for changes in [dict(asin="B000000000"), dict(isAccurate=False), dict(runtimeLengthMs=4600),
                            dict(chapters=[]), dict(chapters=[{}, {}]),
                            dict(chapters=[self.data["chapters"][0], dict(self.data["chapters"][1], startOffsetMs=2100)])]:
                with patch("chapters.table", return_value={**self.data, **changes}):
                    self.assertIsNone(chapters.recover("x", tags, report, lookup))
            self.assertIsNone(chapters.recover("x", dict(tags, CDEK=["B000000000"]), report, lookup))
            gap.assert_not_called()
        lookup.assert_not_called()
        row = dict(asin=self.asin, title="Orbit", authors=[dict(name="Ann Li")], runtime_length_min=100)
        with patch("covers.lookup", return_value={"products": [row, row]}):
            self.assertIsNone(covers.catalog_asin("Orbit", "Ann Li", 6000))

    def test_no_chapters_without_local_alignment_then_lossless_repair(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Orbit.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=4",
                            "-af", "volume=enable='between(t,1.3,2.7)':volume=0",
                            "-metadata", "title=Orbit", "-metadata", "artist=Ann Li",
                            "-f", "ipod", str(p)], check=True)
            orig = p.read_bytes()
            self.assertFalse(chapters.quiet_boundary(p, 1))
            self.assertTrue(chapters.quiet_boundary(p, 2))
            with patch("covers.catalog_asin", return_value=self.asin), patch("chapters.table", return_value=self.data):
                self.assertIsNone(repair.run(p, dry_run=True, names=False)["chapters"])
                with patch("chapters.quiet_boundary", return_value=False):
                    self.assertIsNone(repair.run(p, dry_run=True, names=True)["chapters"])
                result = repair.run(p, names=True)
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), orig)
            self.assertEqual(repair.packet_hash(p), repair.packet_hash(backup))
            self.assertEqual(MP4(p)["©gen"], ["Audiobook"])
            marks = audio.inspect(p)["chapters"]
            self.assertEqual([c["start"] for c in marks], [0, 2])
            self.assertEqual(repair.nero_titles(p, marks), ["Opening", "Story"])
            self.assertEqual(repair.run(p, names=True)["status"], "unchanged")
