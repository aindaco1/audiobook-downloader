import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import book_metadata as meta
import chapters
import covers
import preferences


LINE = "Two stranded pilots have one orbit to find their way home."


class Metadata(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.object(preferences, "HOME", self.home))
        self.tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"], "©cmt": ["Old notes", "More notes"],
                     "©day": ["2020-01-02"], meta.FREE + "Comments": [b"More old notes"]}

    def test_private_catalog_preserves_dates_and_separates_damage_notice(self):
        (self.home/"book-metadata.json").write_text(json.dumps([
            dict(title="Orbit", author="Ann Li", year=1981, logline=LINE, series="Space", position=1)]))
        warning = "Source MP3s contain damaged frames. Some speech may be missing."
        original = {**self.tags, "©cmt": [warning], meta.FREE+"Original Year": [b"2019"]}
        with patch("covers.lookup") as lookup:
            tags = meta.apply(original, 3600, online=True)
            lookup.assert_not_called()
        self.assertEqual(tags["©cmt"], [LINE])
        self.assertNotIn(meta.FREE+"Comments", tags)
        self.assertEqual(tags[meta.WARNING], [warning.encode()])
        self.assertEqual(tags["©day"], ["1981"])
        self.assertEqual(tags[meta.YEAR], [b"1981"])
        self.assertEqual(tags[meta.PREVIOUS], [b"2020-01-02", b"2019"])
        self.assertEqual(tags[meta.FREE+"SERIES-PART"], [b"1"])
        self.assertEqual(original["©cmt"], [warning])
        self.assertEqual(tags, meta.apply(tags, 3600))
        self.assertIsNone(meta.work("Orbit", "Other Writer"))

    def test_online_work_and_exact_recording_have_separate_sources(self):
        work = dict(title="Orbit", key="/works/OL123W", author_name=["Ann Li"], first_publish_year=1981)
        record = dict(work, description={"value": "<p>Orbit is a 1981 novel by Ann Li.</p><p>"+LINE+"</p>"})
        edition = dict(asin="B123456789", title="Orbit", authors=[dict(name="Ann Li")],
                       narrators=[dict(name="Robin Day")], runtime_length_min=60, publisher_name="Audio Press")
        with patch("book_metadata.time.sleep"), patch("covers.lookup", side_effect=[
                {"docs": [work]}, record, {"products": [edition]}]):
            tags = meta.apply(self.tags, 3600, online=True)
        self.assertEqual(tags["©cmt"], [LINE])
        self.assertEqual(tags["©day"], ["1981"])
        self.assertEqual(tags["©nrt"], ["Robin Day"])
        self.assertEqual(tags["©pub"], ["Audio Press"])
        self.assertEqual(meta.apply(tags, 3600), tags)
        with patch("covers.lookup", return_value={"products": [edition]}):
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 7200))
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, "Other Reader"))
            other = meta.apply({**self.tags, "asin": ["B000000000"]}, 3600, online=True)
            self.assertNotIn("©pub", other)

    def test_conflicts_unavailable_service_and_unsafe_descriptions(self):
        work = dict(title="Orbit", author_name=["Ann Li"], first_publish_year=1981)
        for value in ({}, {"docs": "bad data"}, {"docs": [dict(work, title="Orbit Two")]},
                      {"docs": [work, dict(work, first_publish_year=1964)]}):
            with patch("covers.lookup", return_value=value):
                tags = meta.apply(self.tags, 3600, online=True)
            self.assertEqual(tags["©day"], self.tags["©day"])
            self.assertNotIn(meta.YEAR, tags)
            self.assertNotIn("©cmt", tags)
            self.assertNotIn(meta.FREE+"Comments", tags)
        self.assertFalse(meta.synopsis("Visit https://example.com for a free book."))
        self.assertFalse(meta.synopsis("A"*260+"."))
        self.assertFalse(meta.synopsis("Copyright and other notices for this audiobook."))
        self.assertEqual(meta.apply({**self.tags, "desc": [LINE]}, 3600)["©cmt"], [LINE])

    def test_matched_names_need_whole_recording_and_preserve_existing_labels(self):
        local = [dict(start=i, end=i+1, title=s) for i,s in enumerate(
            ["Opening Credits", "Chapter 1", "Chapter 2", "Chapter 3: Home"])]
        rows = [dict(title=s, startOffsetMs=i*1000, lengthMs=1000) for i,s in enumerate(
            ["Intro", "Liftoff", "Chapter Two: The Moon", "Other"])]
        data = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=4000, chapters=rows)
        with patch("covers.catalog_asin", return_value=data["asin"]), patch("chapters.table", return_value=data):
            rows[1]["startOffsetMs"] += 600
            self.assertIsNone(chapters.enrich(self.tags, local, 4))
            rows[1]["startOffsetMs"] -= 600
            chapters.enrich(self.tags, local, 4)
        self.assertEqual([m["title"] for m in local],
                         ["Opening Credits", "Chapter 1: Liftoff", "Chapter 2: The Moon", "Chapter 3: Home"])
        for label in ("Chapter One", "Chapter 3: Wrong", "é"*124):
            self.assertEqual(chapters.subtitle("Chapter 1", label), "Chapter 1")
        self.assertEqual(chapters.subtitle("Chapter 8", "Epilogue"), "Epilogue")
        self.assertEqual(chapters.subtitle("Chapter 2", "Chapter 02 – Dawn"), "Chapter 2: Dawn")
