import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from select_books import CATALOG
import chapters
import peer
import progress
import tui
from finder import find
from net import BAY, Client, Problem
from select_books import Book, author_spelling, grouped, matches


class Availability(unittest.TestCase):
    def test_unreachable_is_not_zero_seeds(self):
        no_reply = peer.Availability(0, None, None, False).lines()
        reported = peer.Availability(0, 6, 2, False).lines()
        empty = peer.Availability(0, 0, 0, False).lines()
        self.assertIn("unknown", no_reply[1])
        self.assertIn("No peers connected", reported[0])
        self.assertIn("6 seeds", reported[1])
        self.assertIn("No peers reported", empty[1])

    def test_no_download_when_unreachable(self):
        book = Book("Orbit", release="a"*40, magnet="magnet", files=["Orbit.m4b"])
        win = Mock()
        win.get_wch.return_value = "\n"
        with patch("tui.shortlist", return_value=[book]), patch("tui.route", return_value="P2P"), \
             patch("tui.choose", side_effect=[("\n", 0), ("q", 0)]), patch("tui.message"), \
             patch("peer.probe", return_value=peer.Availability(0, 6, 2, False)) as check, \
             patch("audio.download") as save:
            tui.results(win, "saved", "Shortlist")
        check.assert_called_once()
        save.assert_not_called()

    def test_preview_never_saves_and_retry_is_explicit(self):
        book = Book("Orbit", release="a"*40)
        win = Mock()
        win.get_wch.side_effect = ["d", "r", "D"]
        ready, idle = peer.Availability(1, 1, 0, True), peer.Availability(0, 0, 0, False)
        with patch("tui.message"), patch("peer.probe", side_effect=[ready, idle, idle, ready]):
            self.assertFalse(tui.check_peers(win, book, True))
            self.assertTrue(tui.check_peers(win, book, False))
            self.assertTrue(tui.check_peers(win, book, False))

    def test_progress(self):
        item = progress.Transfer(25, 100, 3100, 2, 65)
        self.assertEqual(progress.bar(item.fraction, 4), "[█···]")
        self.assertIn("3.1 kB/s", str(item))
        self.assertIn("1:05", str(item))
        self.assertIsNone(progress.Transfer(0, 0, 0).fraction)
        self.assertNotEqual(progress.bar(None, 8, 0), progress.bar(None, 8, 1))


class Search(unittest.TestCase):
    def test_partial_results_and_correction(self):
        rows = [{"author": "Carl Hiaasen", "title": "Orbit", "hash": "a"*40,
                 "files": [{"name": "Orbit.mp3", "kind": "audio"}]},
                {"author": "Carl Hiaasen", "title": "Other", "hash": "b"*40,
                 "files": [], "audioCount": 31}]
        with tempfile.TemporaryDirectory() as dst:
            client = Client(dst)
            with patch.object(client, "read", return_value={"books": rows}), \
                 patch("bay.search", return_value=([], False)) as search:
                results, _, _ = find(client, author="hiassen")
            self.assertFalse(results)
            self.assertEqual(search.call_args.args[1], "Hiaasen")
            self.assertIn("Orbit (MP3)", str(client.warnings))
            self.assertIn("31 files", str(client.warnings))
            self.assertIn("entered hiassen", str(client.warnings))
        self.assertEqual(author_spelling("Hiassen", ["Carl Hiassen", "Carl Hiaasen"]), "Hiassen")
        self.assertTrue(matches(Book("A", "H. P. Lovecraft"), "HP Lovecraft", ""))
        self.assertTrue(matches(Book("A", "Iain M. Banks"), "Iain Banks", ""))

    def test_timeout_reuses_prior_metadata_only(self):
        with tempfile.TemporaryDirectory() as dst:
            client = Client(dst)
            key = "search-v1-test"
            client.cached(key, lambda: ["existing"])
            path = next(Path(dst).glob("*.json"))
            os.utime(path, (0, time.time() - 1800))
            with patch.object(client.session, "request", side_effect=requests.ConnectTimeout) as http:
                self.assertEqual(client.cached(key, client.robots), ["existing"])
                http.assert_called_once()
            self.assertIn("cached listings", str(client.warnings))
            second = Client(dst)
            with patch.object(second.session, "request") as http:
                with self.assertRaisesRegex(Problem, "timed out"):
                    second.robots()
                http.assert_not_called()
            os.utime(path, (0, 0))
            self.assertRaises(Problem, second.cached, key, second.robots)

    def test_rate_limit_is_persistent_and_honored(self):
        with tempfile.TemporaryDirectory() as dst:
            client = Client(dst)
            resp = Mock(status_code=429, headers={"Retry-After": "45"})
            with patch("net.time.time", return_value=100), patch.object(client.session, "request", return_value=resp):
                with self.assertRaisesRegex(Problem, "429"):
                    client.robots()
            with patch("net.time.time", return_value=110):
                self.assertIn("429", Client(dst).cooldown("bay"))
            with patch("net.time.time", return_value=146):
                self.assertIsNone(Client(dst).cooldown("bay"))

    def test_other_source_survives(self):
        one = Book("Novel", "Writer", files=["novel.m4b"])
        coll = Book("Collection", "Writer", files=["one.m4b"])
        self.assertEqual(grouped([coll, one])[0], [one])
        with patch("shelf.library", return_value=[one, coll]), patch("net.Client.cached", side_effect=Problem("offline")):
            groups, hidden, _ = find(Client(), author="Writer")
            self.assertEqual(groups, [[one]])
            self.assertEqual(hidden, 1)

    def test_explicit_collection_title(self):
        b = Book("The State of the Art", "Iain M. Banks", release=next(iter(CATALOG["collections"])))
        self.assertFalse(b.visible(""))
        self.assertTrue(b.visible("The State of the Art"))


class Chapters(unittest.TestCase):
    def test_edition_and_every_boundary_required(self):
        local = {"duration": 100, "chapters": [dict(start=0, end=50, title="1"),
                                               dict(start=50, end=100, title="Capítulo 2")]}
        data = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=100000, chapters=[
            dict(title="Dawn", startOffsetMs=0, lengthMs=50000),
            dict(title="Dusk", startOffsetMs=50000, lengthMs=50000)])
        def match(**override):
            return chapters.match(data["asin"], local, {**data, **override})
        self.assertEqual(match()["titles"], ["Dawn", "Capítulo 2: Dusk"])
        numbered = [dict(row, title=title) for row, title in zip(data["chapters"], ["Prologue", "Capítulo 1"])]
        self.assertEqual(match(chapters=numbered)["titles"], ["Prologue", "Capítulo 1"])
        numbered[0]["title"] = "Chapter 0"
        self.assertIsNone(match(chapters=numbered))
        self.assertIsNone(match(isAccurate=False))
        self.assertIsNone(match(runtimeLengthMs=103000))
        self.assertIsNone(match(asin="B987654321"))
        self.assertIsNone(match(chapters=data["chapters"][:1]))
        data["chapters"][1].update(startOffsetMs=51000, lengthMs=49000)
        self.assertIsNone(match())

    def test_ambiguous_id_or_network_failure(self):
        tags = {"asin": ["B123456789"], "CDEK": [b"B987654321"]}
        report = {"chapters": [{"title":"Track 1"}]}
        with patch("chapters.requests.get", side_effect=requests.Timeout) as get:
            self.assertIsNone(chapters.suggest(tags, report))
            get.assert_not_called()
            del tags["CDEK"]
            self.assertIsNone(chapters.suggest(tags, report))
            get.assert_called_once()
