from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import audio
from select_books import CATALOG
import chapters
import cli
import fallback
import finder
import net
import peer
import tui
import wishlist
from select_books import Book


def offer(ref, title="Orbit", author="Jane Hale", **kwargs):
    return Book(title, author, release=ref, files=["book.m4b"], **kwargs)


def report(title="Orbit", author="Jane Hale"):
    return dict(duration=60, metadata=dict(author=author, title=title, language="eng"), warnings=[],
                chapters=[dict(title=f"Story {n+1}", start=n*20, end=n*20+20) for n in range(3)])


class Fallback(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.client = net.Client(self.root)
        self.book = offer("a"*40, magnet="magnet:a")

    def test_only_same_work_single_file(self):
        best = offer("named", soul="peer", lang="English", named=True, chapters="named")
        direct = offer("direct", shelf="direct", direct="direct", lang="English", chapters="present")
        unknown = offer("unknown", soul="peer")
        others = [offer("wrong", "Orbit 2", soul="p"), offer("other", author="Janet Hale", soul="p"),
                  offer("short", soul="p", edition="abridged"), offer("pack", bundle=True, soul="p"),
                  offer("split", parts=3, soul="p"), offer("lang", lang="French", soul="p"),
                  offer("bad", chapters="none", soul="p"), offer("page", golden="link"),
                  offer("same", soul="p"), self.book]
        others[-2].files.append("2.m4b")
        self.assertEqual(fallback.candidates(self.book, [*others, unknown, direct, best, direct]),
                         [best, direct, unknown])

    def test_keep_distinct_transport_once(self):
        self.book.shelf = self.book.release
        self.book.direct = "fresh"
        choices = fallback.candidates(self.book, [self.book, self.book])
        self.assertEqual([fallback.source(b) for b in choices], ["BitTorrent"])

    def test_separate_subtitles_still_require_an_exact_edition(self):
        info = report()
        info["metadata"]["subtitle"] = "The Return"
        book = offer("peer", "Orbit: The Return")
        fallback.verify(book, None, info)
        wishlist.check_recording(book, info)
        for wrong in (self.book, offer("peer", "Orbit: Another Story")):
            with self.assertRaises(fallback.Mismatch):
                fallback.verify(wrong, None, info)
            with self.assertRaises(net.Problem):
                wishlist.check_recording(wrong, info)

    def test_known_translation_and_published_collection(self):
        novel = Book("Harsh Times", "Mario Vargas Llosa")
        other = offer("peer", "Tiempos recios", "Mario Vargas Llosa", lang="Spanish", soul="p")
        self.assertEqual(fallback.candidates(novel, [other]), [other])
        coll = Book("The State of the Art", "Iain M. Banks", release=next(iter(CATALOG["collections"])))
        peer_book = offer("peer", "Culture, Book 4 - The State of the Art", "Iain M. Banks", soul="p")
        self.assertEqual(fallback.candidates(coll, [peer_book]), [peer_book])
        fallback.verify(coll, None, report("The State of the Art: Culture Series, Book 4 (Unabridged)", coll.author))

    def test_stall_then_mismatch_then_success(self):
        offers = [offer(str(n), soul="test") for n in range(6)]
        seen = []
        def attempt(client, b, directory, progress, validate=None):
            seen.append(b.release)
            if not validate:
                raise peer.Stalled("Idle")
            if b.release == "0":
                validate(None, report("Another book"))
            return "saved", report()
        with patch("audio.download", side_effect=attempt), patch("finder.find", return_value=([offers],0,False)):
            self.assertEqual(fallback.download(self.client, self.book)[0], "saved")
        self.assertEqual(seen, [self.book.release, "0", "1"])

    def test_retry_skips_rejected_alternatives_but_keeps_interrupted_peers(self):
        self.client.workspace = self.root / "job"
        offers = [offer("invalid", soul="a"), offer("mismatch", soul="b"), offer("idle", soul="c")]
        seen = []

        def attempt(client, book, directory, progress, validate=None):
            seen.append(book.release)
            if book.release == "mismatch":
                validate(None, report("Wrong title"))
            if book.release == "invalid":
                raise audio.InvalidAudio("Bad container")
            raise net.Stalled("Interrupted")

        with patch("audio.download", side_effect=attempt), patch("finder.find", return_value=([offers], 0, False)):
            with self.assertRaisesRegex(net.Stalled, "Bad container"):
                fallback.download(self.client, self.book)
            self.assertCountEqual(seen, [self.book.release, "invalid", "mismatch", "idle"])
            seen.clear()
            with self.assertRaisesRegex(net.Stalled, "previously rejected"):
                fallback.download(self.client, self.book)
            self.assertEqual(seen, [self.book.release, "idle"])
            self.client.workspace = self.root / "new-job"
            self.assertRaises(net.Stalled, fallback.download, self.client, self.book)
            self.assertIn("invalid", seen)

    def test_no_recursion_or_unbounded_attempts(self):
        offers = [offer(str(n), soul="test") for n in range(10)]
        with patch("audio.download", side_effect=net.Stalled("Idle")) as save, \
                patch("finder.find", return_value=([offers],0,False)) as find:
            self.assertRaises(net.Stalled, fallback.download, self.client, self.book)
            self.assertEqual(save.call_count, 5)
            find.assert_called_once()

    def test_cancel_conflict_and_opt_out_never_switch(self):
        for exc, auto in ((net.Problem("Already exists"), True), (KeyboardInterrupt(), True),
                          (net.Stalled("No progress"), False)):
            with patch("audio.download", side_effect=exc), patch("finder.find") as find:
                self.assertRaises(type(exc), fallback.download, self.client, self.book, auto=auto)
                find.assert_not_called()

    def test_reject_bad_download_before_publication(self):
        def receive(client, book, tmp, progress):
            tmp.write_bytes(b"test")
        b = offer("alt", shelf="alt", direct="url")
        for bad in (report("Orbit 2"), report(author="Other"), dict(report(),chapters=[]),
                    dict(report(),warnings=["Gap before chapter 2"]), report()):
            if bad == report():
                bad["metadata"]["language"] = "deu"
            with patch("audio.receive", receive), patch("audio.inspect", return_value=bad), \
                    patch("audio.require_probe"):
                with self.assertRaises(fallback.Mismatch):
                    audio.download(self.client, b, self.root,
                                   validate=lambda p, r: fallback.verify(self.book, p, r))
            self.assertFalse(list(self.root.iterdir()))

    def test_no_peer_tui_automatically_tries_others(self):
        win = Mock()
        with patch("tui.shortlist",return_value=[self.book]), patch("tui.route",return_value="P2P"), \
                patch("tui.choose", side_effect=[("\n",0),("q",0)]), patch("tui.indicator"), \
                patch("peer.probe",return_value=peer.Availability(0,None,None,False)), \
                patch("fallback.alternatives",return_value=("file",{})) as alt, patch("tui.process") as process:
            tui.results(win,"saved","Shortlist")
        alt.assert_called_once()
        process.assert_called_once_with(win,"file",True, downloaded=self.book, source=self.book)

    def test_cli_repair_and_names_default(self):
        with patch("sys.argv", ["m4b","get","id"]), patch("cli.save") as save:
            cli.main()
        self.assertEqual(save.call_args.args[3:], (True,False,True,True))
        finder.remember(self.client, self.book)
        self.assertEqual(finder.lookup(self.client, "bay-"+self.book.release),self.book)


class Stories(unittest.TestCase):
    def test_retagged_matches_audio_and_timing(self):
        a = report()
        a["chapters"][1]["title"] = "My own note"
        rule = dict(timeline_sha256=chapters.timeline(a), packet_sha256="audio",
                    chapters=dict(titles=["Start","The Night","Ending"]))
        self.assertIsNone(chapters.recorded(a, [rule], lambda:"different"))
        plan = chapters.recorded(a, [rule], lambda:"audio")
        self.assertEqual(plan["titles"], ["Start","My own note","Ending"])
        a["chapters"][0]["start"] = 1
        self.assertIsNone(chapters.recorded(a, [rule], lambda:"audio"))

    def test_timed_story_can_span_multiple_listening_points(self):
        a = report()
        ref = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=60000, chapters=[
            dict(title="North", startOffsetMs=0, lengthMs=40000),
            dict(title="South", startOffsetMs=40000, lengthMs=20000)])
        plan = chapters.match(ref["asin"],a,ref)
        self.assertEqual(plan["titles"],["North · 1","North · 2","South"])
        self.assertEqual(a, report())
        ref["chapters"][1]["startOffsetMs"] -= 2000
        self.assertIsNone(chapters.match(ref["asin"],a,ref))

    def test_no_inferred_names_across_gaps_or_over_unverified_numbers(self):
        a = report()
        ref = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=60000, chapters=[
            dict(title="Chapter 1", startOffsetMs=0, lengthMs=40000),
            dict(title="End", startOffsetMs=40000, lengthMs=20000)])
        self.assertIsNone(chapters.match(ref["asin"],a,ref))
        ref["chapters"][0]["title"]="North"
        a["chapters"][1]["start"] += .25
        self.assertIsNone(chapters.match(ref["asin"],a,ref))

    def test_embedded_id_overrides_catalog_and_ambiguity_stops(self):
        r = report("Grimoire", "Mitchell Luthi, C. L. Werner")
        self.assertEqual(chapters.edition({}, r), "B0B6RPBXWV")
        self.assertEqual(chapters.edition({"asin":["B123456789"]}, r), "B123456789")
        self.assertIsNone(chapters.edition({"asin":["B123456789","B987654321"]}, r))
        self.assertIsNone(chapters.edition({}, report("Grimoire", "Different Author")))

    def test_secondary_index_requires_all_starts_to_match(self):
        import repair
        r = report()
        rows = bytearray(8) + bytes([3])
        titles = ["North", "East", "South"]
        for i,title in enumerate(titles):
            rows.extend((i*200000000).to_bytes(8, "big") + bytes([len(title)]) + title.encode())
        with patch("repair.Atoms") as atoms:
            atoms.return_value.__getitem__.return_value.read.return_value = (True, rows)
            path = Path(__file__)
            self.assertEqual(repair.nero_titles(path, r["chapters"]), titles)
            r["chapters"][1]["start"] += .1
            self.assertIsNone(repair.nero_titles(path,r["chapters"]))

    def test_named_chapters_are_unchanged_even_if_other_names_are_available(self):
        r = report()
        for i,c in enumerate(r["chapters"]):
            c["title"] = ["Introduction","Dark Forest","Credits"][i]
        self.assertIsNone(chapters.fill(r["chapters"],["A","B","C"]))
