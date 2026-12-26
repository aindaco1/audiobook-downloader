"""Generated media only. Catalog speech and remote records are fixtures."""
from copy import deepcopy
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from mutagen.mp4 import MP4
import requests

import audio
import audiobookshelf as shelf
import book_metadata as meta
import chapters
import engine
import join_audio
import library
from net import Problem
import preferences
import repair
import repair_history
import speech_check as speech


class Checks(unittest.TestCase):
    def test_description_aliases_series_and_real_subtitles(self):
        line = r"A pilot returns.\r\n\nHer team has vanished."
        tags = {"©nam": ["Orbit"], "©ART": ["A. Writer"], "©grp": ["A Writer"],
                meta.FREE+"series": [b"A. Writer"], meta.FREE+"SUBTITLE": [b"A New World"],
                "desc": [line], "ldes": [line], meta.FREE+"DESCRIPTION": [line.encode()]}
        meta.standardize(tags)
        self.assertNotIn("©grp", tags)
        self.assertNotIn(meta.FREE+"SERIES", tags)
        self.assertEqual(meta.first(tags, meta.FREE+"SUBTITLE"), "A New World")
        for key in ("desc", "ldes", meta.FREE+"DESCRIPTION"):
            self.assertEqual(meta.first(tags, key), "A pilot returns. Her team has vanished.")
        tags.update({meta.FREE+"SERIES": [b"A. Writer"], meta.FREE+"SERIES-PART": [b"1"],
                     meta.FREE+"SUBTITLE": [b"A. Writer"]})
        self.assertTrue(meta.field_warnings(meta.standardize(tags)))
        self.assertIn(meta.FREE+"SERIES", tags)
        tags.update({"©grp": ["A. Writer"], meta.FREE+"SERIES": [b"Flight"]})
        meta.standardize(tags)
        self.assertNotIn("©grp", tags)
        self.assertEqual(tags[meta.FREE+"SERIES"], [b"Flight"])
        self.assertEqual(tags[meta.FREE+"SERIES-PART"], [b"1"])

    def test_suspicious_timing_does_not_override_a_name(self):
        for count, length in [(3, 3600), (100, 110), (12, 330)]:
            table = [dict(title=f"Chapter {n+1}", start=length*n) for n in range(count)]
            report = dict(chapters=table, duration=count*length)
            self.assertTrue(chapters.quality(report))
            table[1]["title"] = "The Lake"
            self.assertFalse(chapters.quality(report))

    def test_parts_restart_and_preview_need_an_unbroken_sequence(self):
        clips = {0: "introduction", 30: "Part One. Chapter One", 500: "Chapter two",
                 1000: "Part two. Chapter one", 1500: "Chapter two", 1800: "This concludes the recording.",
                 1840: "Enjoy a preview of", 1900: "Chapter one."}
        plan = speech.discover_plan(list(clips), 2150, "en", lambda t, n: clips[t])
        self.assertEqual(plan["titles"], ["Front Matter", "Part 1 · Chapter 1", "Part 1 · Chapter 2",
                         "Part 2 · Chapter 1", "Part 2 · Chapter 2", "Closing Credits", "Publisher Preview"])
        self.assertEqual(plan["starts"], list(clips)[:-1])
        clips[1000] = "Part Three. Chapter One"
        self.assertIsNone(speech.discover_plan(list(clips), 2150, "en", lambda t, n: clips[t]))
        clips[1000] = "Chapter one."
        self.assertIsNone(speech.spoken_plan(clips.items(), 1800, "en"))

    def test_existing_table_needs_second_read_and_agreement(self):
        labels = [dict(title=f"Chapter {i+1}", start=i*300) for i in range(5)]
        statements = {0: "Opening", 50: "Chapter one", 440: "Chapter two",
                      800: "Chapter three", 1200: "Chapter four"}
        def recognize(pair, lang=None, limit=15):
            start, length = pair
            return statements.get(start, "") if lang else "en"
        def ffmpeg(args, **kw):
            return Mock(stdout=(float(args[args.index("-ss")+1]), float(args[args.index("-t")+1])))
        with patch.object(speech, "BUNDLED", True), patch.object(speech.subprocess, "run", ffmpeg), \
             patch.object(speech, "native_recognizer", return_value=recognize) as recognizer, \
             patch.object(speech, "candidates", return_value=list(statements)):
            self.assertEqual(speech.analyze("", 1600, labels, True)["chapters"]["starts"], list(statements))
            recognizer.return_value = lambda p, *a: "Chapter Six" if p == (440, 9) else recognize(p, *a)
            self.assertNotIn("chapters", speech.analyze("", 1600, labels, True))

    def test_credits_cannot_use_another_cast_or_unverified_reader(self):
        tags = {"©nrt": ["Old Name"], "©wrt": ["Old Name"], "©nam": ["Orbit"],
                "©ART": ["Ann Li"], meta.FREE+"ASIN": [b"B012345678"]}
        credits = dict(narrator="Jo Ward", publisher="Sky Press")
        warnings = []
        with patch("covers.catalog_product", return_value=None) as catalog:
            self.assertFalse(repair.confirm_credits(tags, credits, 1234, True, warnings))
            self.assertTrue(warnings)
            catalog.return_value = dict(publisher_name="Sky Press", narrators=[{"name": "Jo Ward"}])
            cast = dict(tags, **{"©nrt": ["A. One, B. Two"]})
            self.assertFalse(repair.confirm_credits(cast, credits, 1234, True, warnings))
            self.assertTrue(repair.confirm_credits(tags, credits, 1234, True, warnings))
            self.assertEqual(tags["©wrt"], ["Jo Ward"])

    def test_history_cannot_transfer_between_recordings_or_replace_names(self):
        with TemporaryDirectory() as root, patch.object(preferences, "HOME", Path(root)):
            report = dict(duration=600, chapters=[dict(start=0, end=600, title="Prologue")])
            digest = "a"*64
            tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"]}
            updated = dict(tags, **{"©pub": ["Sky Press"]})
            repair_history.remember(digest, report, report, tags, updated, recovered=True)
            for bad in ("b"*64, digest):
                other = tags.copy()
                if bad == digest:
                    other["©nam"] = ["Another Book"]
                self.assertIsNone(repair_history.recall(other, report, lambda: bad))
                self.assertNotIn("©pub", other)
            self.assertIsNone(repair_history.recall(tags, report, lambda: digest))
            self.assertEqual(tags["©pub"], ["Sky Press"])
            table = repair_history.recall(tags, dict(report, chapters=[]), lambda: digest)
            self.assertEqual(table, {"starts": [0], "titles": ["Prologue"]})
            # Two generated books may have identical audio. Their fields must never be merged.
            other = dict(tags, **{"©nam": ["Another Book"]})
            repair_history.remember(digest, report, report, other, dict(other, **{"©day": ["1982"]}), recovered=False)
            del other["©pub"]
            self.assertIsNone(repair_history.recall(other, dict(report, chapters=[]), lambda: digest))
            self.assertNotIn("©pub", other)


class LibraryScan(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(preferences, "HOME", self.home))
        self.enterContext(patch.object(preferences, "CACHE", self.home/"Cache"))
        self.enterContext(patch.object(engine, "progress"))
        self.enterContext(patch("requests.Session.request", side_effect=AssertionError("unexpected network")))
        self.enterContext(patch("book_metadata.published_work", return_value={}))
        self.enterContext(patch("covers.catalog_product", return_value=None))
        self.enterContext(patch("speech_check.WEIGHTS", self.home/"absent"))
        self.root = self.home/"Books"
        preferences.save_json(self.home/"settings.json", dict(download=str(self.root), artwork=False, names=False))
        self.path = self.root/"Ann Li"/"Orbit.m4b"
        self.path.parent.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2",
                        "-metadata", "title=Orbit", "-metadata", "artist=Ann Li", "-f", "ipod", self.path], check=True)
        f = MP4(self.path)
        f["desc"] = [r"A pilot returns.\nHer team has vanished and the ship is lost."]
        f["©grp"] = ["Ann Li"]
        f.save()

    def call(self, command="scan", **kwargs):
        return engine.run(dict(action="maintenance", command=command, **kwargs))

    def test_local_scan_cache_selective_repair_and_backup(self):
        data = self.path.read_bytes()
        packet = repair.packet_hash(self.path)
        for folder in (".staging", "M4B Originals"):
            hidden = self.root/folder
            hidden.mkdir()
            (hidden/self.path.name).write_bytes(data)
        (self.root/"link").symlink_to(self.path.parent)
        (self.root/"test.m4b").symlink_to(self.path)
        (self.root/"source.part.m4b").write_bytes(data)
        self.assertEqual(list(library.media_files()), [self.path])
        with patch("wishlist.fulfill") as fulfill, patch("silence.plan") as trim:
            result = self.call()
            row, = result["audit"]
            self.assertIn("Normalize metadata", row["issues"])
            self.assertEqual(self.path.read_bytes(), data)
            with patch("maintenance.inspect", side_effect=AssertionError):
                self.assertEqual(self.call()["audit"], [row])
            updated = self.call("repair", selected={row["id"]: ""})
            self.assertIn("1 repaired", updated["auditSummary"], updated)
            self.assertEqual(updated["refreshed"][0]["verifiedBytes"], 0)
            self.assertEqual(repair.packet_hash(self.path), packet)
            self.assertNotIn("©grp", MP4(self.path))
            self.assertNotIn("\\n", MP4(self.path)["desc"][0])
            self.assertEqual((library.originals(self.path)/self.path.name).read_bytes(), data)
            self.assertNotIn("Normalize metadata", self.call(force=True)["audit"][0]["issues"])
            fulfill.assert_not_called()
            trim.assert_not_called()

    def test_stale_selection_and_pending_transfer_are_protected(self):
        row, = self.call()["audit"]
        self.path.touch()
        with patch("book_actions.fix") as fix:
            stale = self.call("repair", selected={row["id"]: ""})
            self.assertFalse(stale["audit"][0]["repairable"])
            preferences.save_json(self.home/"downloads.json", [dict(path=str(self.path), pendingRepairSHA256="x")])
            pending, = self.call()["audit"]
            self.assertFalse(pending["repairable"])
            self.call("repair", selected={pending["id"]: ""})
            fix.assert_not_called()

    def test_join_review_uses_verified_packets(self):
        old = repair.packet_hash(self.path)
        with patch("repair.spoken_review", return_value=({"chapters": dict(starts=[0, 1], titles=["One", "Two"])}, False)):
            updated, report = join_audio.review_join(self.path, audio.inspect(self.path), dict(MP4(self.path).tags), print)
        self.assertEqual([c["title"] for c in report["chapters"]], ["One", "Two"])
        self.assertEqual(repair.packet_hash(updated), old)

    def test_audiobookshelf_read_then_explicit_sync_and_readback(self):
        server = shelf.Server("https://example.invalid", "lib", "fixture")
        item = dict(id="abc", libraryId="lib", relPath="Ann Li/Orbit.m4b", mediaType="book",
                    media=dict(duration=2, audioFiles=[dict(metadata=dict(filename="Orbit.m4b", size=self.path.stat().st_size))],
                               metadata=dict(authors=[dict(name="Ann Li")], title="Orbit", subtitle="null",
                                             series=[dict(name="Ann Li")]), chapters=[]))
        writes = []
        def api(route, method="GET", body=None):
            if route.startswith("libraries/"):
                return dict(results=[item])
            if method == "GET":
                return deepcopy(item)
            writes.append((method, body))
            item["media"]["metadata"].update(body["metadata"])
        with patch.object(server, "call", api), patch.object(shelf, "account", return_value=server):
            row, = self.call()["audit"]
            self.assertTrue(row.get("syncToken"), row)
            self.assertFalse(writes)
            cmd = dict(selected={row["id"]: row["syncToken"]})
            item["updatedAt"] = 12
            self.assertIn("changed", self.call("sync", **cmd)["audit"][0]["server"])
            self.assertFalse(writes)
            item.pop("updatedAt")
            self.assertIn("1 synced", self.call("sync", **cmd)["auditSummary"])
            self.assertEqual(writes[0][0], "PATCH")
            self.assertEqual(item["media"]["metadata"]["series"], [])
            self.assertIsNone(item["media"]["metadata"]["subtitle"])
            item["media"]["metadata"]["subtitle"] = "A Real Subtitle"
            self.assertIsNone(self.call()["audit"][0].get("syncToken"))
            server.index.append(item)
            self.assertIn("unique", self.call()["audit"][0]["server"])

    def test_server_chapters_need_safe_local_markers_and_generic_server_labels(self):
        report = dict(duration=180, warnings=[], chapters=[dict(start=0, end=180, title="Arrival")])
        metadata = dict(authors=[dict(name="Ann Li")], title="Orbit")
        media = dict(metadata=metadata, chapters=[dict(start=0, end=180, title="Track 1")])
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"]}
        self.assertEqual(shelf.differences(tags, report, media)["chapters"][0]["title"], "Arrival")
        with self.assertRaises(Problem):
            shelf.differences(tags, dict(report, warnings=["Unmarked tail"]), media)
        media["chapters"][0]["title"] = "A Different Name"
        with self.assertRaises(Problem):
            shelf.differences(tags, report, media)

    def test_unchanged_stamp_cannot_hide_a_changed_file(self):
        row, = self.call()["audit"]
        before = library.media_stamp(self.path)
        tags = MP4(self.path)
        tags["©nam"] = ["Other"]
        tags.save()
        with patch("library.media_stamp", return_value=before):
            result = self.call("repair", selected={row["id"]: ""})
        self.assertIn("changed", result["audit"][0]["issues"][0])
        self.assertEqual(MP4(self.path)["©nam"], ["Other"])

    def test_connection_uses_keychain_and_rejects_redirects_and_remote_http(self):
        for url in ("http://example.invalid", "https://u:p@example.invalid", "https://example.invalid?key=t"):
            with self.assertRaises(Problem):
                shelf.Server(url, "lib", "fixture")
        server = shelf.Server("http://localhost:13378", "lib", "private")
        with patch.object(server.session, "request", side_effect=requests.Timeout("private")) as call:
            with self.assertRaises(Problem) as failure:
                server.items()
            self.assertNotIn("private", str(failure.exception))
            self.assertFalse(call.call_args.kwargs["allow_redirects"])
        with patch("keyring.backends.macOS.Keyring") as keyring, patch.object(shelf.Server, "items"):
            self.call("connect", url="https://example.invalid", libraryID="lib", password="private")
            self.assertTrue(shelf.enabled())
            self.assertEqual((self.home/"audiobookshelf.on").read_bytes(), b"")
            self.call("disconnect")
            keyring.return_value.delete_password.assert_called_once()
            self.assertFalse(shelf.enabled())
