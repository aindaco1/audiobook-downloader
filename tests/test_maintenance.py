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
from select_books import Book
import speech_check as speech


class Checks(unittest.TestCase):
    def test_visible_genres_unicode_and_private_logline_survive_another_pass(self):
        line = "Two stranded pilots have one orbit to find their way home."
        tags = {"©nam": ["Orbit"], "©gen": ["Fantasy; Fiction"], "aART": ["Renée"],
                "©ART": ["Rene\u0301e"], meta.ORIGINAL_GENRE: [b"Spoken Word", b"Ficcion"],
                "desc": [line + " Their ship is losing oxygen."]}
        def fix(tags):
            tags = meta.apply(repair.normalize(tags, author="Rene\u0301e"), 600)
            meta.audiobookshelf(tags)
            return tags
        with patch("book_metadata.work", return_value={"logline": line}):
            updated = fix(tags)
            self.assertEqual(updated["©ART"], updated["aART"])
            self.assertEqual(updated["©ART"], ["Renée"])
            self.assertEqual(updated["©gen"], tags["©gen"])
            self.assertEqual(updated[meta.ORIGINAL_GENRE], [b"Fantasy", b"Fiction"])
            self.assertEqual(updated[meta.LOGLINE], [line.encode()])
            self.assertEqual(updated["©cmt"], [line])
            self.assertEqual(updated["desc"], tags["desc"])
            self.assertEqual(fix(updated), updated)
            self.assertEqual(fix({"©gen": ["Spoken Word"], meta.ORIGINAL_GENRE: [b"History"]})["©gen"],
                             ["History"])

    def test_lettered_chapters_named_parts_and_isolated_numbers(self):
        cues = [(10, "Chapter one"), (110, "Chapter 2"), (165, "Chapter 2A"),
                (230, "Chapter 3"), (340, "Chapter 4")]
        self.assertEqual(speech.spoken_plan(cues, 420, "en")["titles"][3], "Chapter 2A")
        for wrong in ("Chapter 1A", "Chapter 2B", "Chapter 3A"):
            self.assertIsNone(speech.spoken_plan(cues[:2]+[(165, wrong)]+cues[3:], 420, "en"))
        cues = [(12, "Part 1. The House. Chapter One"), (105, "Chapter two"),
                (214, "Part 2. The River. Chapter one."), (317, "Chapter two")]
        self.assertEqual(speech.spoken_plan(cues, 400, "en")["titles"][-1], "Part 2 · Chapter 2")
        cues = {12: "One", 105: "2", 217: "Three", 330: "Four"}
        def discover():
            return speech.discover_plan(list(cues), 400, "en",
                                        lambda t, length: cues[t]+("." if length == 2 else ". Another day."))
        self.assertEqual(discover()["starts"], [0, *cues])
        for wrong in ("There. 3", "Three people", "4"):
            cues[217] = wrong
            self.assertIsNone(discover())

    def test_catalog_preserves_local_anchors_and_checks_new_starts(self):
        asin = "B123456789"
        report = dict(duration=10800, chapters=repair.timed_chapters(
            [(0, "Chapter 1"), (3600.06, "Chapter 2"), (7199.96, "Chapter 3")], 10800))
        data = dict(asin=asin, isAccurate=True, runtimeLengthMs=10800000, chapters=[
            dict(startOffsetMs=t*1000, lengthMs=n*1000, title=title)
            for t, n, title in [(0, 40, "Opening"), (40, 3560, "Chapter 1"),
                                (3600, 3600, "Chapter 2"), (7200, 3600, "Afterword ")]])
        with patch("chapters.table", return_value=data), patch("chapters.quiet_boundary", return_value=True) as gap:
            def recover():
                return chapters.recover("x", {"asin": [asin]}, report, self.fail)
            plan = recover()
            self.assertEqual(plan["starts"], [0, 40, 3600.06, 7199.96])
            self.assertEqual(plan["titles"][-1], "Afterword")
            gap.assert_called_once_with("x", 40)
            gap.return_value = False
            self.assertIsNone(recover())
            gap.return_value = True
            report["chapters"][1]["title"] = "Parting Ways"
            self.assertIsNone(recover())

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
            updated, report = join_audio.review_join(self.path, audio.inspect(self.path), dict(MP4(self.path).tags), Mock())
        self.assertEqual([c["title"] for c in report["chapters"]], ["One", "Two"])
        self.assertEqual(repair.packet_hash(updated), old)

    def shelf_item(self, **metadata):
        server = shelf.Server("https://example.invalid", "lib", "fixture")
        item = dict(id="abc", libraryId="lib", relPath="Ann Li/Orbit.m4b", mediaType="book",
                    media=dict(duration=2, audioFiles=[dict(metadata=dict(filename="Orbit.m4b", size=self.path.stat().st_size))],
                               metadata=dict(authors=[dict(name="Ann Li")], title="Orbit", **metadata), chapters=[]))
        return server, item

    def test_audiobookshelf_read_then_explicit_sync_and_readback(self):
        server, item = self.shelf_item(subtitle="null", series=[dict(name="Ann Li")])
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

    def test_author_folder_source_needs_full_path_on_index_and_readback(self):
        server, item = self.shelf_item()
        item.update(relPath="Orbit.m4b", isFile=True, path="/books/Ann Li/Orbit.m4b")
        other = dict(item, id="other", path="/books/Jo Ann Li/Orbit.m4b")
        report = audio.inspect(self.path)
        with patch.object(server, "call", return_value=item) as get:
            server.index = [other]
            self.assertEqual(shelf.check(server, self.path, report), (shelf.NOT_INDEXED, None))
            get.assert_not_called()
            server.index.append(item)
            _, token = shelf.check(server, self.path, report)
            self.assertTrue(token)
            get.return_value = dict(item, path=other["path"])
            self.assertEqual(shelf.check(server, self.path, report, token), (shelf.STALE, None))
            self.assertEqual(get.call_count, 2)
            server.index.append(dict(item, id="copy"))
            self.assertEqual(shelf.check(server, self.path, report), (shelf.NOT_INDEXED, None))

    def test_automatic_sync_waits_for_index_and_rechecks_local_and_remote_state(self):
        server, item = self.shelf_item()
        size = self.path.stat().st_size
        writes = []
        def api(route, method="GET", body=None):
            if method == "GET":
                return deepcopy(item)
            writes.append((route, method))
            item["media"]["metadata"].update(body["metadata"])

        (self.home/"audiobookshelf.on").touch()
        report = audio.inspect(self.path)
        self.assertIsNone(shelf.enqueue(self.path, report))
        self.assertTrue(self.call("automatic", automatic=True)["shelfAutomatic"])
        server.index = []
        with patch.object(server, "call", api), patch.object(shelf, "account", return_value=server), \
             patch("wishlist.fulfill") as fulfill:
            engine.report(self.path, report)
            self.call()
            self.assertFalse(shelf.pending().exists())
            result = engine.report(self.path, report, "Repaired and verified", saved_digest=repair.file_hash(self.path))
            self.assertEqual(result["facts"]["Audiobookshelf"], shelf.QUEUED)
            self.assertIn("1 waiting", engine.run({"action": "shelf-sync"})["shelfSummary"])
            server.index = [item]
            item["media"]["audioFiles"][0]["metadata"]["size"] += 1
            self.assertIn("1 waiting", shelf.flush()["shelfSummary"])
            self.assertFalse(writes)
            item["media"]["audioFiles"][0]["metadata"]["size"] = size
            self.assertIn("1 in sync", shelf.flush()["shelfSummary"])
            self.assertEqual(writes, [("items/abc/media", "PATCH")])
            self.assertFalse(list(shelf.pending().glob("*.json")))
            item["media"]["metadata"].pop("description")
            shelf.enqueue(self.path, report)
            self.path.touch()
            self.assertIn("1 to review", shelf.flush()["shelfSummary"])
            shelf.enqueue(self.path, report)
            item["media"]["metadata"]["subtitle"] = "A Real Subtitle"
            self.assertIn("1 to review", shelf.flush()["shelfSummary"])
            self.assertEqual(len(writes), 1)
            fulfill.assert_not_called()
            shelf.enqueue(self.path, report)
            self.call("automatic", automatic=False)
            self.assertFalse(list(shelf.pending().glob("*.json")))
            self.assertEqual(shelf.flush(), {})

    def test_server_genres_only_replace_empty_or_format_labels(self):
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"], "©gen": ["Fiction; Fantasy"]}
        metadata = dict(authors=[dict(name="Ann Li")], title="Orbit")
        for genres in ([], ["Spoken Word"], ["Audiobook"], ["History"], ["Drama", "Fiction"]):
            metadata["genres"] = genres
            changes = shelf.differences(tags, dict(chapters=[]), dict(metadata=metadata))
            if genres in (["History"], ["Drama", "Fiction"]):
                self.assertEqual(changes, {})
            else:
                self.assertEqual(changes, {"metadata": {"genres": ["Fiction", "Fantasy"]}})

    def test_only_verified_saves_queue_and_reconnecting_cancels_pending_sync(self):
        server = shelf.Server("https://example.invalid", "lib", "fixture")
        server.index = []
        with patch("keyring.backends.macOS.Keyring"), patch.object(shelf.Server, "items", return_value=[]):
            args = dict(url="https://example.invalid", libraryID="lib", password="fixture", automatic=True)
            self.call("connect", **args)
            with patch.object(shelf, "account", return_value=server), patch("wishlist.fulfill", return_value=[]) as fulfill:
                client = Mock(transfer_book=None, workspace=None)
                book = Book("Orbit", "Ann Li")
                report = audio.inspect(self.path)
                with patch("book_actions.fix", side_effect=Problem("repair failed")):
                    engine.finish_download(client, book, self.path, report, self.fail, True)
                self.assertFalse(shelf.pending().exists())
                row, = self.call()["audit"]
                self.call("repair", selected={row["id"]: ""})
                entry, = shelf.pending().glob("*.json")
                self.assertEqual(preferences.read(entry, {})["digest"], repair.file_hash(self.path))
                fulfill.assert_not_called()
                engine.finish_download(client, book, self.path, audio.inspect(self.path), self.fail, False)
                fulfill.assert_called_once()
                self.assertEqual(list(shelf.pending().glob("*.json")), [entry])
            previous = shelf.automatic()
            self.call("connect", **dict(args, libraryID="different"))
            self.assertNotEqual(previous, shelf.automatic())
            self.assertFalse(entry.exists())

    def test_automatic_sync_verifies_chapter_readback_and_stops_on_changed_server(self):
        markers = repair.timed_chapters([(0, "Opening"), (1, "Main text")], 2)
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"]}
        copy = self.home/"review.m4b"
        repair.write_copy(self.path, copy, tags, markers, "eng", True)
        copy.replace(self.path)
        server, item = self.shelf_item()
        item["relPath"] = "Ann Li"
        item["media"]["chapters"] = [dict(start=0, end=2, title="Chapter 1")]
        server.index = [item]
        (self.home/"audiobookshelf.on").touch()
        shelf.configure(True)
        report = audio.inspect(self.path)
        with patch.object(shelf, "account", return_value=server), patch.object(server, "call") as api:
            shelf.enqueue(self.path, report)
            api.side_effect = [item, dict(item, updatedAt=10)]
            self.assertIn("1 to review", shelf.flush()["shelfSummary"])
            self.assertEqual(api.call_count, 2)
            shelf.enqueue(self.path, report)
            api.side_effect = [item, item, None, item]
            self.assertIn("1 to review", shelf.flush()["shelfSummary"])
            expected = [dict(c, id=i) for i, c in enumerate(markers)]
            api.assert_any_call("items/abc/chapters", "POST", {"chapters": expected})
            shelf.enqueue(self.path, report)
            api.side_effect = [item, item, None, dict(item, media=dict(item["media"], chapters=expected))]
            self.assertIn("1 in sync", shelf.flush()["shelfSummary"])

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
