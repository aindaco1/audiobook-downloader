from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Row
import unittest
from unittest.mock import MagicMock, patch

import bay
import chapters
import cli
import engine
import finder
import golden
import shelf
import soulseek
import tui
from net import Client, Problem
from select_books import Book, merge


class ListingFacts(unittest.TestCase):
    def test_completed_size_and_single_file_filter(self):
        joined = Book("Parts", parts=2, size=900_000_000, seconds=3600,
                      soul="peer", files=["A.m4b", "B.m4b"], reported={"Sample rate": "48 kHz"})
        bay_file = Book("Single", files=["A.M4B"], reported={"Size": "≈60 MiB", "Torrent total": "1 GB"})
        unknown = Book("No duration", parts=3, size=100, golden="listing")
        link = Book("Link", reported={"Torrent total": "5 MB"})
        rows = [unknown, bay_file, joined, link]
        self.assertEqual(engine.offer(joined, 2)["completedBytes"], 58_275_000)
        self.assertEqual(cli.facts(joined)["Joined size"], "≈58 MB")
        self.assertEqual(engine.offer(bay_file, 1)["completedBytes"], 60 * 1024**2)
        self.assertFalse(bay_file.size)
        direct = Book("Direct", golden="listing", reported={"Size": "60.0 MB"})
        self.assertEqual(finder.completed_size(direct), 60_000_000)
        self.assertIsNone(finder.completed_size(unknown))
        self.assertIsNone(finder.completed_size(link))
        self.assertEqual(finder.display_books(rows, "size", False), [joined, bay_file, unknown, link])
        self.assertEqual(finder.display_books(rows, "size-desc", False), [bay_file, joined, unknown, link])
        self.assertEqual(finder.display_books(rows, "network", False), [bay_file, link, unknown, joined])
        self.assertEqual(finder.display_books(rows, "network-desc", False), [joined, unknown, bay_file, link])
        self.assertEqual(finder.display_books(rows, "preferred", True), [bay_file])
        self.assertEqual([engine.offer(b, i)["singleM4B"] for i, b in enumerate(rows)], [False, True, False, False])
        self.assertEqual(rows, [unknown, bay_file, joined, link])

    def test_menu_changes_display_without_searching_again(self):
        files = [Book("Large", size=200, files=["Large.m4b"]), Book("Small", size=100, files=["Small.m4b"]),
                 Book("Join", parts=3)]
        with patch.object(tui, "find", return_value=([files], 0, False)) as search, \
                patch.object(tui, "choose", side_effect=[("o", 0), ("m", 0), ("q", 0)]) as choose:
            tui.results(None, "title", "test")
        search.assert_called_once()
        rows = choose.call_args.args[2]
        self.assertEqual(len(rows), 2)
        self.assertIn("Small", rows[0])

    def test_language_in_search_is_never_defaulted(self):
        for label, expected in [("en-GB", "English"), ("es", "Spanish"), ("und", None), ("", None)]:
            b = Book("The English Patient", lang=label)
            b.annotate(b.title)
            self.assertEqual(cli.facts(b).get("Language"), expected)
            self.assertEqual(engine.offer(b, 0)["facts"].get("Language"), expected)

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
        self.assertNotIn("Audio copyright", facts)
        self.assertNotIn("Audio copyright", b.reported)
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

    def test_extra_audio_never_looks_like_a_single_m4b(self):
        audio = "<tr><td>Book.m4b 500 MB</td></tr>"
        for extra in ("sample.mp3", "disc.wav", "part.m4a", "track.opus", "other.m4b"):
            self.assertFalse(self.bay_book(audio + f"<tr><td>{extra} 2 MB</td></tr>").single_m4b)
        self.assertTrue(self.bay_book(audio + "<tr><td>Cover.jpg 20 KB</td></tr>").single_m4b)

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

    def test_header_ranges_cache_each_track_and_separate_output(self):
        with TemporaryDirectory() as directory:
            client = Client(Path(directory))
            urls = [f"{golden.MEDIA}/wp-content/uploads/{i}.mp3" for i in (1,2)]
            b = Book("Orbit", parts=2)
            resp = MagicMock(status_code=206, headers={"Content-Type":"audio/mpeg","Content-Length":"16384",
                                                    "Content-Range":"bytes 0-16383/43200000"})
            resp.__enter__.return_value = resp
            resp.iter_content.side_effect = lambda n: iter([bytes(n)])
            hdr = Row(length=3600, bitrate=96000, sample_rate=44100, channels=2, sketchy=False, layer=3)
            with patch.object(client, "request", side_effect=[resp, Problem("timeout"), resp]) as get, \
                 patch("golden.MPEGInfo", return_value=hdr):
                self.assertRaises(Problem, golden.media_facts, client, b, urls)
                self.assertEqual(b.reported, {})
                golden.media_facts(client, b, urls)
                golden.media_facts(client, b, urls)
                self.assertEqual(get.call_count, 3)
                self.assertTrue(all(call.kwargs["prefix"] == 16384 for call in get.call_args_list))
                facts = cli.facts(b)
                self.assertEqual(facts["Source size"], "86.4 MB")
                self.assertEqual(facts["Duration"], "≈2h 00m")
                self.assertEqual(facts["Joined size"], "≈116 MB")
                self.assertEqual(b.size, 0)
                self.assertEqual(facts["Audio"], "MP3 96 kb/s")

    def test_bad_range_or_missing_track_cannot_publish_an_estimate(self):
        r = MagicMock(status_code=206, headers={"Content-Type":"audio/mpeg","Content-Length":"16384",
                                              "Content-Range":"bytes 1-16384/3000000"})
        r.__enter__.return_value = r
        client = Client()
        url = golden.MEDIA + "/wp-content/uploads/a.mp3"
        with patch.object(client, "request", return_value=r):
            self.assertRaises(Problem, golden.track_info, client, url)
        with TemporaryDirectory() as directory, patch("golden.track_info",return_value={"size":15200000}):
            b = Book("Example", parts=2)
            golden.media_facts(Client(Path(directory)), b, [url,url+"?_=2"])
            self.assertNotIn("Joined size",cli.facts(b))
            self.assertEqual(cli.facts(b)["Source size"],"30.4 MB")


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

    def test_fragments_keep_their_numbers_without_removing_real_names(self):
        for names in (["Fragment 1", "Fragment 02"], ["Orbit - Fragment 1", "Orbit - Fragment 2"]):
            self.assertEqual(self.labels(names), ["Chapter 1", "Chapter 2"])
        self.assertEqual(self.labels(["Fragment 13"]), ["Chapter 13"])
        self.assertEqual(self.labels(["Opening", "Fragment 1", "Credits"]), ["Opening", "Chapter 1", "Credits"])
        named = ["Dawn - Fragment 1", "Dusk - Fragment 2", "Fragment 3: The Return"]
        self.assertEqual(self.labels(named), named)
