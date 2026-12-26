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
from select_books import Book, edition_title
import speech_check as speech


class Checks(unittest.TestCase):
    def test_decomposed_author_from_folder_uses_one_spelling_in_player_tags(self):
        folder = "Jose\u0301 Luna"
        tags = {"©nam": ["Orbit"], "©ART": [folder], "aART": [folder], "soar": [folder], "soaa": [folder]}
        normalized = repair.normalize(tags, author=folder)
        for field in ("©ART", "aART", "soar", "soaa"):
            self.assertEqual(normalized[field], ["José Luna"])
        self.assertEqual(repair.normalize(normalized, author=folder), normalized)

    def test_edition_label_removed_from_filename_tags_and_matching_server_title(self):
        for tail in (" Definitive Edition", ": The Definitive Edition", " (Definitive Edition)",
                     " the Definitive Edition - The Definitive Edition"):
            self.assertEqual(edition_title(Book("Orbit"+tail, "Ann Li")), "Orbit")
        for name in ("The Definitive Edition", "Orbit: Making the Definitive Edition", "Orbit (Illustrated)"):
            self.assertEqual(edition_title(Book(name, "Ann Li")), name)
        tags = repair.normalize({"©nam": ["Orbit the Definitive Edition"], "©ART": ["Ann Li"],
                                 "@sti": ["Orbit: The Definitive Edition (Unabridged)"],
                                 meta.FREE+"SUBTITLE": [b"The Definitive Edition"]})
        for field in ("©nam", "©alb", "@sti"):
            self.assertEqual(tags[field], ["Orbit"])
        self.assertNotIn(meta.FREE+"SUBTITLE", tags)
        current = dict(authors=[dict(name="Ann Li")], title="Orbit: The Definitive Edition",
                       subtitle="The Definitive Edition")
        changes = shelf.differences(tags, dict(chapters=[]), dict(metadata=current))
        self.assertEqual(changes["metadata"], dict(title="Orbit", subtitle=None))
        server = dict(metadata=dict(current, title="Orbit (Unabridged)", subtitle=None))
        self.assertEqual(shelf.differences(tags, dict(chapters=[]), server)["metadata"], dict(title="Orbit"))
        with self.assertRaises(Problem):
            shelf.differences(tags, dict(chapters=[]), dict(metadata=dict(current, subtitle="The Return")))

    def test_join_uses_ordered_id3_scenes_without_moving_track_starts(self):
        tracks = [dict(TIT2=t) for t in ("01 - Act I Scene i", "02 - Act 1 Scene 2a", "03 - Act 1 Scene 2b")]
        plan = join_audio.chapter_plan(10, [0, 230, 880, 1100], {}, tracks=tracks)
        self.assertEqual([c["start"] for c in plan], [0, 23, 88])
        self.assertEqual([c["title"] for c in plan], ["Act 1, Scene 1", "Act 1, Scene 2a", "Act 1, Scene 2b"])
        epilogue = dict(TIT2="04 - Epilogue")
        ending = join_audio.chapter_plan(10, [0, 230, 880, 1100, 1200], {}, tracks=tracks + [epilogue])
        self.assertEqual(ending, plan + [dict(start=110, end=120, title="Epilogue")])
        self.assertIsNone(join_audio.scene_titles([dict(TIT2="Epilogue")]))
        self.assertIsNone(join_audio.scene_titles(tracks + [epilogue, dict(TIT2="Act II Scene i")]))
        for other in ("A Scene", "04 - Act II Scene i", "Act I Scene i", "Act 1 Scene 2", "04 - Epilogue"):
            self.assertIsNone(join_audio.scene_titles(tracks[:2]+[dict(TIT2=other)]))

    def test_recalled_labels_do_not_move_an_aac_padded_endpoint(self):
        with TemporaryDirectory() as root, patch.object(preferences, "HOME", Path(root)):
            tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"]}
            before = dict(duration=60, chapters=[dict(start=0, end=30, title="Track 1"),
                                                  dict(start=30, end=59.983, title="Track 2")])
            after = repair.chapter_plan(before, dict(titles=["Act 1", "Act 2"]))
            repair_history.remember("a"*64, before, dict(before, chapters=after), tags, tags, recovered=True)
            plan = repair_history.recall(tags, before, lambda: "a"*64)
            self.assertEqual(repair.chapter_plan(before, plan), after)
            before["chapters"][1]["start"] = 29
            self.assertIsNone(repair_history.recall(tags, before, lambda: "a"*64))

    def test_recalling_publication_year_keeps_the_source_date(self):
        with TemporaryDirectory() as root, patch.object(preferences, "HOME", Path(root)):
            tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"], "©day": ["2012"]}
            updated = tags.copy()
            meta.set_publication(updated, "1980")
            report = dict(duration=60, chapters=[])
            repair_history.remember("a"*64, report, report, tags, updated, recovered=False)
            repair_history.recall(tags, report, lambda: "a"*64)
            self.assertEqual(tags, updated)

    def test_timed_placeholder_requires_two_matching_act_announcements(self):
        self.assertTrue(chapters.missing(dict(chapters=[dict(title="Chapter 1 - 02:15:02")])))
        self.assertFalse(chapters.missing(dict(chapters=[dict(title="Chapter 1 - A Long Night")])))
        clips = [(100*i, f"Act {i} of Orbit by Ann Li.") for i in range(1, 6)]
        def confirm(start, length, limit):
            return dict(clips)[start]
        plan = speech.act_plan(clips, 600, "Orbit", "Ann Li", confirm)
        self.assertEqual(plan["starts"], [0, 100, 200, 300, 400, 500])
        self.assertEqual(plan["titles"][-1], "Act 5")
        self.assertIsNone(speech.act_plan(clips, 600, "Orbit", "Peter Li", confirm))
        self.assertIsNone(speech.act_plan(clips, 600, "Orbit", "Ann Li", lambda *_: clips[0][1]))
        self.assertIsNone(speech.act_plan(clips[1:], 600, "Orbit", "Ann Li", confirm))

    def test_short_heading_can_share_a_track_only_when_all_boundaries_match(self):
        report = dict(duration=100, chapters=[dict(title="Track 1", start=0, end=50),
                                              dict(title="My Story", start=50, end=100)])
        rows = [dict(startOffsetMs=start, lengthMs=length, title=name) for start, length, name in
                [(0, 4000, "First Book"), (4000, 46000, "The Moon"), (50000, 50000, "The Stars")]]
        data = dict(asin="A", runtimeLengthMs=100000, isAccurate=True, chapters=rows)
        self.assertEqual(chapters.match("A", report, data)["titles"], ["First Book · The Moon", "My Story"])
        self.assertIsNone(chapters.match("B", report, data))
        rows[1]["lengthMs"] -= 1000
        self.assertIsNone(chapters.match("A", report, data))
        rows[0]["lengthMs"] = rows[1]["startOffsetMs"] = 6000
        rows[1]["lengthMs"] = 44000
        self.assertIsNone(chapters.match("A", report, data))

    def test_unmarked_end_needs_matching_spoken_credits_and_keeps_named_chapters(self):
        intro = "Recorded Books presents an unabridged recording of Orbit by Ann Li, narrated by Tom West."
        end = "The end. You have been listening to Orbit by Ann Li, narrated by Tom West."
        labels = [dict(title="Foreword", start=0, end=10), dict(title="Flight", start=10, end=600)]
        def analyze(opening, closing):
            with patch("speech_check.BUNDLED", True), patch("speech_check.native_recognizer") as native, \
                    patch("speech_check.subprocess.run"), patch("speech_check.pauses", return_value=[(568, 570)]) as gaps:
                native.return_value = Mock(side_effect=["en"]*3 + [opening, closing])
                result = speech.analyze("sample", 600, labels, False, "Orbit", author="Ann Li", check_credits=True)
                if opening == intro:
                    gaps.assert_called_once_with("sample", -39, 1.5, 600, offset=420)
                else:
                    gaps.assert_not_called()
                return result
        self.assertEqual(analyze(intro, end), dict(language="eng", credits=dict(
            narrator="Tom West", publisher="Recorded Books")))
        for opening, closing in [("Foreword", end), (intro, ""), (intro, end.replace("West", "East")),
                                 (intro, end.replace("Orbit", "The Planet"))]:
            self.assertEqual(analyze(opening, closing), dict(language="eng"))

    def test_server_named_chapters_require_exact_aac_padding_and_every_label(self):
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"],
                meta.FREE+"iTunSMPB": [b"00000000 00000400 000003BC 000000000000AC44"]}
        report = dict(duration=1, warnings=[], chapters=repair.timed_chapters([(0, "Intro"), (.5, "Flight")], 1))
        offset = 1024/44100
        raw = [dict(title="Intro", start=offset, end=.5+offset),
               dict(title="Flight", start=.5+offset, end=47104/44100)]
        def diff(index, rate=44100):
            media = dict(metadata=dict(title="Orbit", authors=[dict(name="Ann Li")]), chapters=index)
            return shelf.differences(tags, report, media, rate)
        self.assertEqual(diff(raw)["chapters"], [dict(m, id=i) for i, m in enumerate(report["chapters"])])
        self.assertEqual(diff(report["chapters"]), {})
        for i, change in [(1, dict(title="Story")), (0, dict(start=0)), (1, dict(end=1)),
                          (0, dict(end=.5)), (1, dict(start=.5))]:
            invalid = deepcopy(raw)
            invalid[i].update(change)
            self.assertRaises(Problem, diff, invalid)
        self.assertRaises(Problem, diff, raw, 0)
        self.assertRaises(Problem, diff, raw, 48000)
        del tags[meta.FREE+"iTunSMPB"]
        self.assertRaises(Problem, diff, raw)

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
            credit = "Orbit by Ann Li. Read by Robin Day. Performance copyright 1998 by Audio Press."
            clips = {(0, 24): credit, (1525, 30): credit, (50, 14): "One. Chapter one",
                     (440, 14): "", (440, 8): "", (800, 9): ""}
            recognizer.return_value = lambda p, *a: clips.get(p, recognize(p, *a))
            result = speech.analyze("", 1600, labels, True, title="Orbit", author="Ann Li", check_credits=True)
            self.assertEqual(result["chapters"]["starts"], list(statements))
            self.assertEqual(result["performance"], dict(reader="robin day", year="1998"))
            recognizer.return_value = lambda p, *a: "Chapter Six" if p == (440, 9) else recognize(p, *a)
            self.assertNotIn("chapters", speech.analyze("", 1600, labels, True))

    def test_spoken_parts_after_a_long_intro_and_a_split_track_heading(self):
        gaps = [(700, 701.5), (702, 702.7), (704, 705.5)]
        with patch.object(speech, "pauses", return_value=gaps):
            self.assertIn(701.2, speech.candidates("sample", 9000, tapes=True))
        clips = [(701.2, "Part 1. Sector X-2. Chapter 1."), (2700, "Chapter two"),
                 (5400, "Chapter three"), (7500, "Chapter four")]
        self.assertEqual(speech.spoken_plan(clips, 9000, "en")["starts"], [0, 701.2, 2700, 5400, 7500])
        self.assertIsNone(speech.spoken_plan([(701.2, "Chapter 1"), *clips[1:]], 9000, "en"))
        self.assertIsNone(speech.spoken_plan([(1200, clips[0][1]), *clips[1:]], 9000, "en"))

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

    def test_organize_after_verified_save_uses_title_and_subtitle_before_sync(self):
        report = audio.inspect(self.path)
        report["metadata"].update(title="Orbit", subtitle="A Return")
        target = self.path.with_name("Orbit - A Return.m4b")
        stamp = library.media_stamp(self.path)
        with patch.object(shelf, "enabled", return_value=True), patch.object(shelf, "enqueue", return_value=shelf.QUEUED) as sync:
            result = engine.report(self.path, report, downloaded=Book("Orbit", "Ann Li"))
            self.assertEqual(sync.call_args.args[0], target)
        self.assertEqual(result["previousPath"], str(self.path))
        self.assertEqual(result["path"], str(target))
        self.assertEqual(library.media_stamp(target), stamp)
        self.assertFalse(self.path.exists())
        self.assertEqual(library.file_plan(target, report), (target, False))

    def test_organize_never_overwrites_an_edition_or_changes_unmanaged_files(self):
        report = audio.inspect(self.path)
        source = self.path.with_name("001 Orbit.m4b")
        source.write_bytes(b"other recording")
        original = self.path.read_bytes()
        self.assertEqual(library.organize(source, report), source)
        self.assertEqual(source.read_bytes(), b"other recording")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertIn("already in use", report["warnings"][-1])
        self.assertEqual(library.file_plan(self.home/"Other.m4b", report), (self.home/"Other.m4b", False))
        report["metadata"]["subtitle"] = "null"
        self.assertEqual(library.file_plan(source, report)[0], self.path)
        report["metadata"]["author"] = "Someone Else"
        self.assertEqual(library.file_plan(source, report)[0], source)

    @unittest.skipUnless(library.sys.platform == "darwin", "Finder flag")
    def test_extension_only_repair_honors_setting_and_keeps_file_contents(self):
        report = audio.inspect(self.path)
        stamp = library.media_stamp(self.path)
        self.assertEqual(library.file_plan(self.path, report), (self.path, True))
        with patch.object(preferences, "settings", return_value=dict(download=str(self.root), hide=False)):
            self.assertEqual(library.file_plan(self.path, report), (self.path, False))
            library.organize(self.path, report)
        self.assertFalse(library._extension_flag(self.path))
        self.assertEqual(library.organize(self.path, report), self.path)
        self.assertTrue(library._extension_flag(self.path))
        self.assertEqual(library.media_stamp(self.path), stamp)

    def test_placeholder_repair_uses_credited_book_and_subtitle_from_the_file(self):
        old = self.path.rename(self.path.with_name("Source 1.m4b"))
        tags = MP4(old)
        tags["©nam"] = ["Orbit: A Return"]
        tags.save()
        packet = repair.packet_hash(old)
        target = old.with_name("Orbit - A Return.m4b")
        row, = self.call()["audit"]
        self.assertIn("Rename to " + target.name, row["issues"])
        result = self.call("repair", selected={row["id"]: ""})
        refreshed, = result["refreshed"]
        self.assertEqual(refreshed["path"], str(target))
        self.assertEqual(refreshed["previousPath"], str(old))
        self.assertEqual(repair.packet_hash(target), packet)
        self.assertEqual(audio.recording_title(audio.inspect(target)["metadata"]), "Orbit: A Return")
        self.assertFalse(old.exists())

    def test_numbered_files_require_a_matching_author_and_a_book_title(self):
        for stem, artist, title, expected in [
            ("File_01", "Li, Ann", "1984", "1984"),
            ("Track 02", "Ann Li", "Chapter 7", "Track 02"),
            ("Source 3", "Jo Day", "Orbit", "Source 3"),
            ("1984", "Ann Li", "Orbit", "1984"),
        ]:
            with self.subTest(stem=stem):
                path = self.path.with_stem(stem)
                path.write_bytes(self.path.read_bytes())
                tags = MP4(path)
                tags["©ART"], tags["©nam"] = [artist], [title]
                tags.save()
                repair.run(path)
                self.assertEqual(MP4(path)["©nam"], [expected])

    def test_scan_is_read_only_and_filename_only_repair_refreshes_the_correct_path(self):
        old = self.path.with_name("1981 - Orbit (reader) 64kbps.m4b")
        self.path.rename(old)
        before = library.media_stamp(old)
        report = audio.inspect(old)
        row, = self.call()["audit"]
        self.assertIn("Rename to Orbit.m4b", row["issues"])
        self.assertEqual(library.media_stamp(old), before)
        self.assertFalse(self.path.exists())
        with patch("book_actions.fix", return_value=dict(status="unchanged", report=report)):
            result = self.call("repair", selected={row["id"]: ""})
        self.assertIn("1 repaired", result["auditSummary"])
        refreshed, = result["refreshed"]
        self.assertEqual(refreshed["previousPath"], str(old))
        self.assertEqual(refreshed["path"], str(self.path))
        self.assertEqual(refreshed["verifiedBytes"], 0)
        self.assertEqual(library.media_stamp(self.path), before)
        self.assertEqual(list(preferences.read(self.home/"library-scan.json", {})), [str(self.path)])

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

    def test_full_author_alias_normalizes_tags_and_only_the_matching_server_byline(self):
        preferred, alias = "Fyodor Dostoevsky", "Fyodor Dostoyevsky"
        tags = repair.normalize({"©nam": ["Orbit"], "©ART": [alias], "aART": [alias], "soar": [alias]})
        for field in ("©ART", "aART", "soar"):
            self.assertEqual(tags[field], [preferred])
        _, item = self.shelf_item()
        media = item["media"]
        media["metadata"]["authors"] = [dict(name=alias)]
        changes = shelf.differences(tags, {"chapters": []}, media)
        self.assertEqual(changes["metadata"]["authors"], [dict(name=preferred)])
        for other in ([dict(name="Alex Dostoyevsky")], [dict(name=alias), dict(name="Another Writer")]):
            media["metadata"]["authors"] = other
            with self.assertRaises(Problem):
                shelf.differences(tags, {"chapters": []}, media)

    def test_sync_recomposes_a_single_credit_and_protects_populated_profiles(self):
        split, composed = "Jose\u0301 Garci\u0301a", "José García"
        self.assertEqual(library.author_name(split), composed)
        book = MP4(self.path)
        book["©ART"] = book["aART"] = [composed]
        book.save()
        server, item = self.shelf_item()
        server.index = [item]
        credit = dict(name=split, id="old")
        current = item["media"]["metadata"]
        current["authors"] = [credit]
        profile = dict(credit, libraryId="lib", imagePath=None, description=None, asin=None)
        report = audio.inspect(self.path)
        writes = []
        def api(route, method="GET", body=None):
            if route == "authors/old":
                return profile
            if method == "PATCH":
                writes.append(body["metadata"]["authors"])
                current.update(body["metadata"])
            return item
        with patch.object(server, "call", api):
            status, token = shelf.check(server, self.path, report)
            self.assertIn("authors", status)
            for field in ("description", "imagePath", "asin"):
                with patch.dict(profile, {field: "keep"}):
                    self.assertIn("author profile", shelf.check(server, self.path, report, token)[0])
            self.assertFalse(writes)
            self.assertEqual(shelf.check(server, self.path, report, token), (shelf.MATCH, None))
            self.assertEqual(writes, [[dict(name=composed)]])
            self.assertEqual(shelf.check(server, self.path, report), (shelf.MATCH, None))
        for local, remote in [(split, [composed]), (composed, ["Jose Garcia"]), (composed, ["Jose\u0301", "Garci\u0301a"])]:
            current["authors"] = [dict(name=name) for name in remote]
            diff = shelf.differences({"©ART": [local], "©nam": ["Orbit"]}, report, item["media"])
            self.assertNotIn("authors", diff.get("metadata", {}))

    def test_dropped_suffix_requires_one_identified_edition_and_an_empty_profile(self):
        tags = MP4(self.path)
        tags["©ART"] = ["Ann Li Jr."]
        tags["©nrt"] = ["Tom West"]
        tags[meta.FREE+"ASIN"] = [b"B012345678"]
        tags.save()
        server, item = self.shelf_item(asin="B012345678", narrators=["Tom West"])
        author, = item["media"]["metadata"]["authors"]
        author["id"] = "old"
        profile = dict(author, libraryId="lib", imagePath=None, description=None, asin=None)
        server.index = [item]
        report = audio.inspect(self.path)
        def api(route, method="GET", body=None):
            if route == "authors/old":
                return profile
            if method == "PATCH":
                item["media"]["metadata"].update(body["metadata"])
            return item
        with patch.object(server, "call", api):
            for change in (dict(asin=None), dict(asin="B098765432"), dict(narrators=["Someone Else"]),
                           dict(authors=[author, dict(name="Jo Doe")]), dict(authors=[dict(name="Ann Li Sr.")])):
                with patch.dict(item["media"]["metadata"], change):
                    self.assertIn("Check the author", shelf.check(server, self.path, report)[0])
            status, token = shelf.check(server, self.path, report)
            self.assertIn("authors", status)
            with patch.dict(profile, imagePath="portrait.jpg"):
                self.assertIn("author profile", shelf.check(server, self.path, report, token)[0])
            self.assertEqual(shelf.check(server, self.path, report, token), (shelf.MATCH, None))
            self.assertEqual(item["media"]["metadata"]["authors"], [dict(name="Ann Li Jr.")])

    def test_automatic_sync_waits_for_index_and_rechecks_local_and_remote_state(self):
        server, item = self.shelf_item(series=[dict(name="Ann Li")])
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
            self.assertEqual(item["media"]["metadata"]["series"], [])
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
