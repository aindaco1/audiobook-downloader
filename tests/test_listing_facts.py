from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Row
import unittest
from unittest.mock import MagicMock, patch

import bay
import chapters
import cli
import engine
import golden
import shelf
import soulseek
from net import Client, Problem
from select_books import Book, merge


class ListingFacts(unittest.TestCase):
    def bay_book(self, rows, description=""):
        html = f"""<div class="postInfo">Category: <a rel="category tag">History</a></div>
        <div class="postContent">Format: M4B {description}
        <table><tr><td>Creation Date:</td><td>Fri, 19 May 2023 08:09:14 +0200</td></tr>
        {rows}</table></div>"""
        return bay.detail(html, "page", "Diarios de Motocicleta", "Ernesto Che Guevara", "Spanish")

    def test_audio_size_and_torrent_total_are_separate(self):
        b = self.bay_book("""<tr><td colspan="2">Diarios de Motocicleta.m4b 173.55 MBs</td></tr>
          <tr><td>Art.jpg 100 KBs</td></tr><tr><td>Combined File Size:</td><td>173.65 MBs</td></tr>""",
                          "Length: 05:03:15 42 named chapters (P)2021")
        facts = engine.offer(b, 0)["facts"]
        self.assertEqual(facts["Size"], "173.55 MB")
        self.assertEqual(facts["Torrent total"], "173.65 MB")
        self.assertEqual(facts["Torrent created"], "2023-05-19")
        self.assertEqual(facts["Category"], "History")
        self.assertEqual(facts["Audio copyright"], "2021")
        self.assertEqual(facts["Chapters"], "42 named chapters")
        self.assertEqual(facts["Duration"], "5h 03m")
        self.assertEqual(b.size, 0)

    def test_missing_and_multiple_sizes(self):
        rows = "<tr><td>01.m4b</td><td>1.2 GB</td></tr><tr><td>02.m4b 0.3 GB</td></tr>"
        self.assertEqual(cli.facts(self.bay_book(rows))["Size"], "1.5 GB")
        self.assertNotIn("Size", cli.facts(self.bay_book(rows.replace("0.3 GB", ""))))
        self.assertNotIn("Size", cli.facts(self.bay_book(rows.replace("0.3 GB", "-2.4 MB"))))
        tiny = self.bay_book(rows.replace("1.2 GB", "1 MB").replace("0.3 GB", "512 KBs"))
        self.assertEqual(tiny.reported["Size"], "≈1.50 MB")

    def test_shelf_merge_prefers_exact_bytes_and_marks_estimates(self):
        key = "b"*40
        listing = dict(hash=key, title="Orbit", author="Jo", rating=4.55, ratingCount=831,
                       files=[dict(kind="audio", name="Orbit.m4b", size=288257627)])
        b = next(shelf.parse_shelf([listing]))
        other = Book("Orbit", "Jo", release=key, reported={"Size": "275 MB"}, kbps=86)
        merged, = merge([other, b])
        meta = cli.facts(merged)
        self.assertEqual(meta["Shelf rating"], "4.55 / 5 (831)")
        self.assertEqual(meta["Size"], "288.3 MB")
        self.assertEqual(meta["Duration"], "≈7h 27m")
        self.assertFalse(shelf.rating({"rating": 8, "ratingCount": 3}))

    def test_peer_reports_are_optional(self):
        peer = Row(username="reader", has_free_slots=True, queue_size=0, avg_speed=1250000)
        item = Row(filename=r"A\Frank Herbert - Dune Messiah.m4b", filesize=250000000,
                   attributes=[Row(key=k, value=v) for k,v in [(0,64),(1,32257),(2,1),(4,44100),(5,16)]])
        b = soulseek.parse(peer, item, "Frank Herbert", "")
        meta = engine.offer(b, 0)["facts"]
        self.assertEqual(meta["Duration"], "8h 58m")
        self.assertEqual(meta["Bitrate mode"], "Variable")
        self.assertEqual(meta["Sample rate"], "44.1 kHz")
        self.assertEqual(meta["Bit depth"], "16 bit")
        self.assertIn("MB/s", meta["Peer average"])
        self.assertNotIn("Chapters", meta)
        self.assertNotIn("reader", str(meta))

    def test_golden_counts_only_complete_header_sets_and_caches_success(self):
        with TemporaryDirectory() as directory:
            client = Client(Path(directory))
            response = MagicMock(status_code=200, headers={"Content-Type":"audio/mpeg","Content-Length":"24678"})
            response.__enter__.return_value = response
            with patch.object(client, "request", side_effect=[response, Problem("unavailable"), response, response]) as head:
                self.assertEqual(golden.media_size(client, ["1", "2"]), 0)
                self.assertEqual(golden.media_size(client, ["1", "2"]), 49356)
                self.assertEqual(golden.media_size(client, ["1", "2"]), 49356)
                self.assertEqual(golden.media_size(client, ["1"] * 17), 0)
                self.assertEqual(head.call_count, 4)
                self.assertTrue(all(call.args[1] == "HEAD" for call in head.call_args_list))


class ChapterLabels(unittest.TestCase):
    def labels(self, names):
        return chapters.standardize([dict(title=n) for n in names])

    def test_generic_and_numbered_chapters(self):
        for labels in (["001", "002"], ["Dune Messiah - Track 001", "Dune Messiah - Track 002"],
                       ["Part 1", "Part 2"], ["Chapter 01", "CHAPTER 002"]):
            self.assertEqual(self.labels(labels), ["Chapter 1", "Chapter 2"])
        labels = ["Opening Credits", "Chapter 01 - Sorpen", "Interlude", "Capítulo 02: Un día", "End Credits"]
        clean = self.labels(labels)
        self.assertEqual(clean, ["Opening Credits", "Chapter 1 - Sorpen", "Interlude", "Capítulo 2: Un día", "End Credits"])
        self.assertEqual(self.labels(clean), clean)
        self.assertEqual(self.labels(["Part 1", "1984", "Story 3"]), ["Part 1", "1984", "Story 3"])

    def test_replacement_needs_plain_tracks_and_matching_audio(self):
        rule = dict(packet_sha256="audio",duration=10,chapters=dict(titles=["A","B"],starts=[0,4]))
        def match(labels, key="audio"):
            report = dict(chapters=[dict(title=n) for n in labels], duration=10)
            return chapters.unmarked(report, [rule], lambda: key)
        self.assertEqual(match(["Track 01","Track 02"]), rule)
        self.assertEqual(match(["Chapter 1","Chapter 2"]), rule)
        self.assertIsNone(match(["Track 01","My chapter"]))
        self.assertIsNone(match(["Track 01","Track 02"], "different"))
