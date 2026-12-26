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
import repair_history
from net import Problem
from speech_check import discover_plan, spoken_credits, spoken_plan
from select_books import Book


class PostProcessing(unittest.TestCase):
    def test_bundled_speech_requires_three_matching_samples(self):
        import speech_check
        with patch("speech_check.BUNDLED", True), patch("speech_check.native_recognizer") as native, \
                patch("speech_check.subprocess.run", return_value=Mock(stdout=b"sample")):
            for samples, expected in [(("en", "en", "es"), {}), (("en", "", "en"), {}),
                                      (("es", "es", "es"), {"language": "spa"})]:
                native.return_value = Mock(side_effect=samples)
                self.assertEqual(speech_check.analyze("sample", 600, [], False), expected)

    def test_long_chapter_clock_rescales_only_exact_edits(self):
        # A 39-hour book at 44.1 kHz can overflow the chapter track's signed tick count.
        scale, length, delay = 44100, 6232866816, 2112
        new, (_, ticks, start) = repair.chapter_clock(scale, length / scale, (8, length, delay))
        self.assertLess(ticks, 2**31)
        self.assertEqual(ticks * scale, length * new)
        self.assertEqual(start, delay)
        prime = (8, length + 1, delay)
        self.assertEqual(repair.chapter_clock(scale, length / scale, prime), (scale, prime))

        # Reproduce the overflow on a short generated recording using a faster movie clock.
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"1234.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=6",
                            "-metadata", "title=1234", "-metadata", "artist=Ann Li",
                            "-movie_timescale", "1000000000", "-f", "ipod", source], check=True)
            before = audio.inspect(source)
            markers = repair.timed_chapters([(0, "Opening"), (.5, "One"), (2, "Two"), (4.7, "Three")], 6)
            tags = dict(MP4(source).tags)
            digest = repair.packet_hash(source)
            with patch("preferences.HOME", Path(tmp)/"prefs"), patch("chapters.table", side_effect=AssertionError):
                repair_history.remember(digest, before, dict(before, chapters=markers), tags, tags, recovered=True)
                result = repair.run(source, names=True, maintenance=True)
                self.assertEqual(result["status"], "verified")
                self.assertEqual(result["report"]["chapters"], markers)
                self.assertEqual(repair.packet_hash(source), digest)
                self.assertEqual(repair.nero_titles(source, markers), [c["title"] for c in markers])
                again = repair.run(source, names=True, maintenance=True, dry_run=True)
                self.assertEqual(again["status"], "unchanged")

    def test_clock_change_requires_identical_packets_and_exact_timing(self):
        left = [b"#tb 0: 1/11025", b"#sample_rate 0: 22050", b"0, -1024, 1024, 1024, 32, hash"]
        right = [b"#tb 0: 1/22050", left[1], b"0, -2048, 2048, 2048, 32, hash"]
        self.assertTrue(repair.rescaled_packets(left, right))
        for i, field in enumerate(right[-1].split(b", ")):
            changed = right[-1].split(b", ")
            changed[i] = b"2049" if i else b"1"
            self.assertFalse(repair.rescaled_packets(left, [*right[:-1], b", ".join(changed)]))
        self.assertFalse(repair.rescaled_packets(left, right[:-1]))
        self.assertFalse(repair.rescaled_packets(left, [right[0], b"other codec", right[-1]]))

    def test_edited_playback_requires_all_stored_packets_and_clean_audio(self):
        from struct import pack_into
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Short.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=7",
                            "-c:a", "aac", "-movie_timescale", "1000", "-f", "ipod", path], check=True)
            data = bytearray(path.read_bytes())
            # Play only the last four seconds, keeping the original sample table.
            for field, offset in ((b"mvhd", 20), (b"tkhd", 24), (b"elst", 12)):
                pack_into(">I", data, data.index(field) + offset, 4000)
            pack_into(">I", data, data.index(b"elst") + 16, 1024 + 3 * 44100)
            path.write_bytes(data)
            with patch("audio.verify_stored_audio", wraps=audio.verify_stored_audio) as verify:
                self.assertAlmostEqual(audio.inspect(path)["duration"], 4, places=2)
                verify.assert_called_once()
                _, expected, played = verify.call_args.args
                self.assertGreater(expected, played + 1)
            with self.assertRaisesRegex(audio.InvalidAudio, "Incomplete audio stream"):
                audio.verify_stored_audio(path, expected + 2, played)
            # Corrupt a packet hidden by the edit. A raw packet count alone is insufficient.
            start = data.index(b"mdat") + 3004
            data[start:start+1500] = b"\xff" * 1500
            path.write_bytes(data)
            with self.assertRaises(audio.InvalidAudio):
                audio.inspect(path)

    def test_multiple_playback_edits_preserve_stored_audio_and_timing(self):
        from struct import pack, pack_into, unpack_from
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Orbit.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=7:sample_rate=32000",
                            "-c:a", "aac", "-movie_timescale", "1000", "-f", "ipod", path], check=True)
            self.assertIsNone(repair.multiple_edits(path))
            data = bytearray(path.read_bytes())
            # Split the edit at a packet boundary. The second segment replays
            # AAC preroll, which a strict framehash muxer cannot timestamp.
            self.assertLess(data.index(b"mdat"), data.index(b"moov"))
            start = data.index(b"elst")
            for atom in (b"moov", b"trak", b"edts", b"elst"):
                pos = data.index(atom) - 4
                pack_into(">I", data, pos, unpack_from(">I", data, pos)[0] + 12)
            data[start+8:start+24] = pack(">7I", 2, 3200, 1024, 65536, 3800, 103424, 65536)
            path.write_bytes(data)
            timing = repair.multiple_edits(path)
            self.assertTrue(timing)
            before = audio.inspect(path)
            with patch("preferences.settings", return_value=dict(audio.library.preferences.settings(),
                                                                trashOriginals=False, trimSilence=False)):
                result = repair.run(path)
            self.assertEqual(result["status"], "verified")
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), data)
            self.assertEqual(repair.multiple_edits(path), timing)
            self.assertEqual(repair.packet_hash(path), repair.packet_hash(backup))
            self.assertEqual(audio.inspect(path)["duration"], before["duration"])
            # Shift only an edit offset. The stored packet stream is identical.
            changed = bytearray(path.read_bytes())
            pack_into(">I", changed, changed.index(b"elst") + 28, 103423)
            path.write_bytes(changed)
            self.assertNotEqual(repair.packet_hash(path), repair.packet_hash(backup))
            with self.assertRaisesRegex(Problem, "Playback edits changed"):
                repair.verify(backup, path, {}, [], None, before, False)
            # Conversely an unchanged edit list must not hide changed audio.
            data[data.index(b"mdat") + 1024] ^= 1
            path.write_bytes(data)
            self.assertEqual(repair.multiple_edits(path), timing)
            self.assertNotEqual(repair.packet_hash(path), repair.packet_hash(backup))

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

    def test_recording_credits_and_chapter_labels_have_separate_checks(self):
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"]}
        report = dict(duration=600, chapters=[dict(title=f"Chapter {i+1}", start=i*100) for i in range(6)])
        row = dict(title="Orbit", author="Ann Li", aliases=["Ann Lee"], duration=600, packet_sha256="audio",
                   timeline_sha256=chapters.timeline(report), chapter_count=4)
        with patch.dict(repair.CATALOG, recordings=[row]):
            self.assertEqual(repair.recording_credits(tags, report, lambda: "audio"), row)
            alias = {**tags, "©ART": ["Ann Lee"]}
            self.assertEqual(repair.recording_credits(alias, report, lambda: "audio"), row)
            self.assertIsNone(repair.recording_credits(tags, report, lambda: "other"))
            self.assertIsNone(repair.recording_credits(tags, dict(report, duration=601), self.fail))
            self.assertIsNone(repair.recording_credits({**tags, "©ART": ["A. Li"]}, report, self.fail))
        plan = repair.recording_labels(row, report)
        self.assertEqual(plan, dict(before=["Opening Credits"], count=4, after=["End Credits"]))
        report["chapters"][2]["title"] = "An Existing Name"
        self.assertIsNone(repair.recording_labels(row, report))
        report["chapters"][2].update(title="Chapter 3", start=190)
        self.assertIsNone(repair.recording_labels(row, report))
        self.assertEqual(repair.normalize({"©nam": ["Orbit?"]}, title="Orbit")["©nam"], ["Orbit?"])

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

    def test_spoken_sequence_needs_recorded_headings_in_order(self):
        cues = [(0, "Opening"), (30, "Book one. Chapter one."), (130, "Chapter II"),
                (230, "Book 2. Chapter 3."), (330, "Chapter four")]
        self.assertEqual(spoken_plan(cues, 420, "en"), dict(
            starts=[0, 30, 130, 230, 330],
            titles=["Front Matter", "Book 1 · Chapter 1", "Chapter 2", "Book 2 · Chapter 3", "Chapter 4"]))
        overlap = cues[:4] + [(233, "Chapter 3")] + cues[4:]
        self.assertEqual(spoken_plan(overlap, 420, "en"), spoken_plan(cues, 420, "en"))
        for bad in ("A pause", "In chapter 2", "Chapter 1", "Chapter 5", "Capítulo 2"):
            self.assertIsNone(spoken_plan(cues[:2]+[(130, bad)]+cues[3:], 420, "en"))
        self.assertIsNone(spoken_plan(cues, 1200, "en"))
        self.assertIsNone(spoken_plan([], 420, "en"))
        spanish = [(i*100, f"Capítulo {i+1}") for i in range(4)]
        spanish[1] = (100, "Capítulo dos")
        self.assertEqual(spoken_plan(spanish, 400, "es")["titles"], [f"Capítulo {i+1}" for i in range(4)])

    def test_short_clips_resolve_overlapping_disc_and_chapter_announcements(self):
        long = {30: "Chapter one", 110: "Chapter 2", 119: "Chapter two", 310: "Chapter IV"}
        short = {30: "Chapter 1", 110: "End of disc one", 119: "Chapter two",
                 220: "Chapter three", 310: "Chapter 4"}

        def discover():
            return discover_plan(sorted(short), 400, "en",
                                 lambda start, length: (long if length == 14 else short).get(start, ""))

        self.assertEqual(discover(), dict(starts=[0, 30, 119, 220, 310],
                         titles=["Front Matter", "Chapter 1", "Chapter 2", "Chapter 3", "Chapter 4"]))
        for conflict in ("Chapter 5", "Capítulo 2", "Book one. Chapter 2"):
            long[110] = conflict
            self.assertIsNone(discover())
        long[110] = "Chapter 2"
        short[220] = ""
        self.assertIsNone(discover())

    def test_short_isolated_heading_and_overlapping_cues_need_an_ordered_sequence(self):
        clips = {30: "Chapter one", 110: "Chapter two", 220: "Chapter three",
                 308: "Chapter four", 310: "Chapter four", 375: "Epilogue."}
        def discover():
            return discover_plan(sorted(clips), 400, "en",
                                 lambda t, length: "" if t == 220 and length != 4 else clips[t])
        self.assertEqual(discover()["starts"], [0, 30, 110, 220, 310, 375])
        self.assertEqual(discover()["titles"][-1], "Epilogue")
        clips[308] = "Chapter five"
        self.assertIsNone(discover())
        clips[300] = clips.pop(308).replace("five", "four")
        self.assertIsNone(discover())

    def test_spoken_credits_need_both_announcements_and_the_right_book(self):
        opening = "Recorded Books presents an unabridged recording of Orbit by Ann Li, narrated by Jo Day."
        end = "The end. You've been listening to Orbit by Ann Li, narrated by Jo Day."
        self.assertEqual(spoken_credits("Orbit", opening, end), dict(narrator="Jo Day", publisher="Recorded Books"))
        for bad in ("", end.replace("Orbit", "Other"), end.replace("Jo Day", "Joe Day"), "Try " + end):
            self.assertIsNone(spoken_credits("Orbit", opening, bad))
        self.assertIsNone(spoken_credits("Other", opening, end))

    def test_named_closing_credits_confirm_an_embedded_spelling_without_retiming(self):
        import speech_check
        first = 'Recorded Books Incorporated presents an unabridged recording of "Orbit" by A. Li, narrated by Lin Day.'
        last = "The End You've been listening to Orbit by A. Li, narrated by Lynn Day."
        labels = [dict(title="Chapter 1", start=0), dict(title="The End", start=550)]
        closing = speech_check.credit_start(dict(duration=600, chapters=labels))
        self.assertEqual(closing, 550)
        self.assertIsNone(speech_check.credit_start(dict(duration=900, chapters=labels)))
        self.assertIsNone(speech_check.credit_start(dict(duration=600, chapters=[dict(title="Chapter 2", start=550)])))
        for composer in ("", "Lynne May", "Anne Day", "Lynne Day, John Day"):
            self.assertIsNone(spoken_credits("Orbit", first, last, composer))
        for bad in ("", last.replace("Day", "May"), last.replace("A. Li", "Ann Lee")):
            self.assertIsNone(spoken_credits("Orbit", first, bad, "Lynne Day"))
        with patch("speech_check.BUNDLED", True), patch("speech_check.native_recognizer") as native, \
                patch("speech_check.subprocess.run", return_value=Mock(stdout=b"sample")):
            native.return_value = Mock(side_effect=["en", "en", "en", first, last])
            result = speech_check.analyze("sample", 600, labels, False, "Orbit", closing, "Lynne Day")
            self.assertEqual(result, dict(language="eng", credits=dict(narrator="Lynne Day", publisher="Recorded Books")))

    def test_numbered_outro_requires_matching_author_edition_and_reader(self):
        import speech_check
        intro = ("Random House Audio presents Nightflight, 20th Anniversary Edition by Sam Li, "
                 "with an introduction by the author. Read for you by Jo Ward.")
        end = ("This is Jo Ward. We hope you have enjoyed this unabridged production of "
               "Night Flight, 20th Anniversary Edition by Sam Li.")
        label = dict(title="2-12 Outro", start=560)
        self.assertEqual(speech_check.credit_start(dict(duration=600, chapters=[label])), 560)
        def credits(a, b):
            return speech_check.random_house_credits("Nightflight", "Sam Li", a, b)
        expected = dict(narrator="Jo Ward", publisher="Random House Audio")
        self.assertEqual(credits(intro, end), expected)
        self.assertEqual(credits(intro, end.replace("Night Flight", "Night Flights")), expected)
        for field in ("Jo Ward", "Night Flight", "20th", "Sam Li"):
            self.assertIsNone(credits(intro, end.replace(field, "Other")))
        for field in ("Jo Ward", "Nightflight", "20th", "Sam Li"):
            self.assertIsNone(credits(intro.replace(field, "Other"), end))
        with patch("speech_check.BUNDLED", True), patch("speech_check.native_recognizer") as native, \
                patch("speech_check.subprocess.run", return_value=Mock(stdout=b"sample")):
            native.return_value = Mock(side_effect=["en", "en", "en", intro[:45], intro, end])
            result = speech_check.analyze("sample", 600, [label], False, "Nightflight", 560, author="Sam Li")
            self.assertEqual(result["credits"], expected)

    def test_penguin_credits_need_a_matching_book_and_a_single_reader(self):
        from speech_check import penguin_credits
        intro = "Penguin Random House Audio presents. Orbit. A novel. By Ann Diaz. Narrated by Anna Preston."
        end = "This is Anna Preston. We hope you have enjoyed this unabridged production of Orbit, a novel by Ann Diaz."
        def match(a, b, name="Anna Preston"):
            return penguin_credits("Orbit", "Ann Díaz", name, a, b)
        self.assertEqual(match(intro, end), dict(narrator="Anna Preston", publisher="Random House Audio"))
        self.assertTrue(match(intro.replace("Preston", "Preton"), end.replace("Diaz", "Dias"))["confirm_reader"])
        for field in ("Orbit", "Ann", "Anna", "Preston"):
            self.assertIsNone(match(intro.replace(field, "Other"), end))
            self.assertIsNone(match(intro, end.replace(field, "Other")))
        for name in ("", "Anna Preston, Jo Day", "Dana Preston"):
            self.assertIsNone(match(intro, end, name))
        self.assertIsNone(match(intro + " And Jo Day.", end))

    def test_credits_require_a_short_verified_continuation(self):
        import speech_check
        last = dict(start=545, title="Credits", end=575)
        report = dict(chapters=[last], duration=600)
        self.assertEqual(speech_check.credit_start(report), 545)
        tail = "Copyright 1978 by Books. Production copyright 2020 Penguin Random House LLC. All rights reserved."
        notice = "Text copyright 1981. Originally published in Spanish as Obra. Copyright 1978 by Books."
        def check(marker, *clips):
            return speech_check.penguin_ending([marker], 600, 545, Mock(side_effect=clips))
        self.assertEqual(check(last, tail, notice), dict(extend_credits=True, original_year="1978", translation_year="1981"))
        for text in ("", "Chapter 2. " + tail, tail + " Bonus chapter.", tail.replace("Penguin", "Other")):
            self.assertFalse(check(last, text))
        for marker in (dict(last, title="Chapter 9"), dict(last, end=600), dict(last, end=565)):
            self.assertFalse(check(marker))
        for text in ("", notice.replace("1978", "1977"), notice.replace("1981", "1970")):
            self.assertEqual(check(last, tail, text), dict(extend_credits=True))

    def test_automatic_credit_repair_preserves_packets_and_all_chapter_starts(self):
        import preferences
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            path = home / "Orbit.m4b"
            labels = [dict(title="Night Watch", start=0, end=305), dict(title="Credits", start=305, end=335)]
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=360:sample_rate=8000",
                            "-f", "ffmetadata", "-i", "pipe:0", "-map", "0:a", "-map_chapters", "1",
                            "-metadata", "title=Orbit", "-metadata", "artist=Ann Li", "-metadata", "composer=Anna Preston",
                            "-metadata:s:a:0", "language=eng", "-c:a", "aac", "-f", "ipod", path],
                           input=repair.chapter_metadata(labels), check=True)
            self.assertEqual(audio.inspect(path)["chapters"], labels)
            fingerprint = repair.packet_hash(path)
            intro = "Penguin Random House Audio presents Orbit by Ann Li, narrated by Anna Preston."
            end = "This is Anna Preston. We hope you have enjoyed this unabridged production of Orbit by Ann Li."
            tail = "Production copyright 2020 Penguin Random House LLC. All rights reserved."
            prefs = dict(preferences.settings(), trashOriginals=False, trimSilence=False)
            with patch("preferences.settings", return_value=prefs), patch("speech_check.BUNDLED", True), \
                    patch("speech_check.native_recognizer") as native, patch("chapters.enrich", return_value=None), \
                    patch("speech_check.suggest") as worker:
                import speech_check
                native.return_value = Mock(side_effect=["en", "en", "en", intro, intro, end, tail, ""])
                worker.side_effect = lambda p, r, **k: speech_check.analyze(
                    p, r["duration"], r["chapters"], False, "Orbit", k["closing"], k["composer"], "Ann Li")
                result = repair.run(path, names=True)
            self.assertEqual(result["report"]["chapters"], [labels[0], dict(labels[1], end=360)])
            self.assertEqual(MP4(path)["©nrt"], ["Anna Preston"])
            self.assertEqual(repair.packet_hash(path), fingerprint)
            self.assertEqual(repair.packet_hash(result["backup"]), fingerprint)

    def test_no_second_pass_for_an_accepted_plan_or_no_spoken_headings(self):
        for cues in (["Chapter one", "Chapter 2", "Chapter III", "Chapter four"], ["Music"] * 4):
            cue = Mock(side_effect=cues)
            plan = discover_plan([0, 100, 200, 300], 400, "en", cue)
            self.assertEqual(bool(plan), cues[0] == "Chapter one")
            self.assertEqual(cue.call_count, 4)

    def test_missing_chapters_excludes_existing_tables_and_named_sections(self):
        def missing(*titles):
            return chapters.missing(dict(chapters=[dict(title=t) for t in titles]))
        self.assertTrue(missing())
        self.assertTrue(missing("Orbit.mp3"))
        self.assertTrue(missing("Track 001"))
        self.assertFalse(missing("End Credits"))
        self.assertFalse(missing("Chapter 1: Arrival"))
        self.assertFalse(missing("Track 001", "Track 002"))

    def test_local_discovery_is_optional_and_preserves_the_verified_audio(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "Orbit.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=8",
                            "-f", "ipod", str(path)], check=True)
            original = path.read_bytes()
            plan = dict(starts=[0, 2, 4, 6], titles=[f"Chapter {n}" for n in range(1, 5)])
            with patch("chapters.recover", return_value=None), patch("speech_check.suggest") as speech:
                repair.run(path, dry_run=True, names=False)
                speech.assert_not_called()
                speech.side_effect = Problem("Missing local model")
                self.assertIsNone(repair.run(path, dry_run=True, names=True)["chapters"])
                speech.side_effect = None
                speech.return_value = dict(chapters=plan)
                result = repair.run(path, names=True)
                self.assertTrue(speech.call_args.kwargs["discover"])
                speech.reset_mock()
                self.assertEqual(repair.run(path, names=True)["status"], "unchanged")
                speech.assert_not_called()
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(repair.packet_hash(path), repair.packet_hash(backup))
            self.assertEqual(repair.nero_titles(path, audio.inspect(path)["chapters"]), plan["titles"])

    def test_bad_nero_index_needs_an_independent_complete_table(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "Orbit.m4b"
            markers = repair.timed_chapters([(0, "Opening"), (2, "North")], 4)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=4",
                            "-f", "ffmetadata", "-i", "pipe:0", "-map_chapters", "1",
                            "-metadata", "title=Orbit", "-c:a", "aac", "-f", "ipod", path],
                           input=repair.chapter_metadata(markers), check=True)
            with path.open("r+b") as stream:
                index = repair.Atoms(stream)[b"moov.udta.chpl"]
                stream.seek(index.offset + 8 + 9 + 9)
                stream.write(b"\xff")
            raw = path.read_bytes()
            before = audio.inspect(path)
            self.assertEqual(before["chapters"], markers)
            with patch("audio.inspect", side_effect=[before, dict(before, chapters=markers[:1])]):
                with self.assertRaisesRegex(Problem, "Unreadable M4B metadata"):
                    repair.run(path)
            self.assertEqual(path.read_bytes(), raw)
            with patch("preferences.settings", return_value=dict(audio.library.preferences.settings(),
                                                                trashOriginals=False, trimSilence=False)):
                result = repair.run(path)
            self.assertEqual(result["status"], "verified")
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), raw)
            self.assertEqual(repair.packet_hash(path), repair.packet_hash(backup))
            self.assertEqual(audio.inspect(path)["chapters"], markers)
            self.assertEqual(repair.nero_titles(path, markers), ["Opening", "North"])
            self.assertEqual(MP4(path)["©nam"], ["Orbit"])

    def test_hidden_last_chapter_needs_matching_name_and_time_in_both_indexes(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "Orbit.m4b"
            markers = repair.timed_chapters([(0, "Opening"), (1, "North"), (3, "South")], 6)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=6",
                            "-f", "ffmetadata", "-i", "pipe:0", "-map_chapters", "1", "-movie_timescale", "1000",
                            "-metadata", "title=Orbit", "-c:a", "aac", "-f", "ipod", path],
                           input=repair.chapter_metadata(markers), check=True)
            with path.open("r+b") as stream:
                atoms = repair.Atoms(stream)
                # Damage the Nero header and first title but keep the last entry.
                index = atoms[b"moov.udta.chpl"]
                stream.seek(index.offset + 8)
                stream.write(b"\0")
                stream.seek(index.offset + 8 + 9 + 9)
                stream.write(b"\xff")
                # The QuickTime chapter track ends exactly at the final sample's start.
                track = list(atoms[b"moov"].findall(b"trak"))[1]
                for atom, offset in ((track[b"tkhd",], 20), (track[b"edts",], 16), (track[b"mdia", b"mdhd"], 16)):
                    stream.seek(atom.offset + 8 + offset)
                    stream.write((3000).to_bytes(4, "big"))
                timing = track[b"mdia", b"minf", b"stbl", b"stts"]
                stream.seek(timing.offset + timing.length - 4)
                stream.write(bytes(4))
            self.assertEqual(audio.inspect(path)["chapters"], markers[:-1])
            visible = audio.inspect(path, ignore_edits=True)
            self.assertEqual(repair.recover_index(path, visible)[1]["titles"], ["Opening", "North", "South"])
            visible["chapters"][-1]["title"] = "East"
            self.assertIsNone(repair.recover_index(path, visible))
            data = path.read_bytes()
            readable = bytearray(data)
            readable[index.offset + 8 + 9 + 9] = ord("O")
            path.write_bytes(readable)
            self.assertEqual(MP4(path)["©nam"], ["Orbit"])
            self.assertEqual(repair.run(path, dry_run=True)["chapters"]["titles"], ["Opening", "North", "South"])
            for offset in (-1, -7):  # Change the last name or its start in Nero alone.
                damaged = bytearray(data)
                damaged[index.offset + index.length + offset] ^= 1
                path.write_bytes(damaged)
                with self.assertRaisesRegex(Problem, "Unreadable M4B metadata"):
                    repair.run(path)
                self.assertEqual(path.read_bytes(), damaged)
            path.write_bytes(data)
            with patch("preferences.settings", return_value=dict(audio.library.preferences.settings(),
                                                                trashOriginals=False, trimSilence=False)):
                result = repair.run(path)
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["report"]["chapters"], markers)
            self.assertEqual(repair.packet_hash(path), repair.packet_hash(Path(result["backup"])))

    def test_chapter_repair_keeps_the_last_playback_tick(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "Orbit.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3",
                            "-movie_timescale", "600", "-f", "ipod", str(path)], check=True)
            # End the audio edit one tick before the last AAC packet ends.
            with path.open("r+b") as stream:
                edits = repair.Atoms(stream)[b"moov.trak.edts"]
                stream.seek(edits.offset + 8 + 16)
                stream.write((1799).to_bytes(4, "big"))
            duration = audio.inspect(path)["duration"]
            plan = dict(starts=[0, 1], titles=["Chapter 1", "Chapter 2"])
            with patch.dict(repair.RECIPES, {repair.file_hash(path): dict(chapters=plan)}):
                self.assertEqual(repair.run(path)["status"], "verified")
            self.assertEqual(audio.inspect(path)["duration"], duration)

    def test_quicktime_edit_inside_final_aac_frame(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "Orbit.m4b"
            # ADTS input gives full 1024-sample packets with no priming edit.
            raw = path.with_suffix(".aac")
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            "sine=duration=3:sample_rate=22050", "-f", "adts", str(raw)], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-i", str(raw), "-c:a", "copy",
                            "-movie_timescale", "600", "-f", "ipod", str(path)], check=True)
            scale, (width, length, delay) = repair.movie_clock(path)
            self.assertEqual((scale, width, delay), (600, 4, 0))
            # Simulate the bundled muxer exposing the entire last packet, even
            # on newer FFmpeg versions which already preserve the source edit.
            full = path.read_bytes()
            target = path.with_name("copy.m4b")
            target.write_bytes(full)
            with path.open("r+b") as stream:
                atoms = repair.Atoms(stream)
                for name, offset in ((b"moov.mvhd", 16), (b"moov.trak.tkhd", 20),
                                     (b"moov.trak.edts", 16)):
                    stream.seek(atoms[name].offset + 8 + offset)
                    stream.write((length - 18).to_bytes(4, "big"))
            _, original = repair.movie_clock(path)
            before = audio.inspect(path)
            self.assertNotEqual(before["duration"], audio.inspect(target)["duration"])
            for edit, clock in [((4, length - 30, 0), scale), ((4, length - 18, 1), scale),
                                (original, 1000), (original, None)]:
                repair.preserve_edits(target, {}, edit, aac_clock=clock)
                self.assertEqual(target.read_bytes(), full)
            repair.preserve_edits(target, {}, original, aac_clock=scale)
            self.assertEqual(audio.inspect(target)["duration"], before["duration"])
            self.assertEqual(repair.packet_hash(path), repair.packet_hash(target))
            plan = dict(starts=[0, 1], titles=["Opening", "North"])
            with patch.dict(repair.RECIPES, {repair.file_hash(path): dict(chapters=plan)}):
                result = repair.run(path)
            self.assertEqual(result["status"], "verified")
            self.assertEqual(result["report"]["duration"], before["duration"])
            self.assertEqual(result["packet_sha256"], repair.packet_hash(target))
            self.assertEqual([c["title"] for c in result["report"]["chapters"]], plan["titles"])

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
                with patch("speech_check.suggest") as speech:
                    result = repair.run(p, names=True)
                    speech.assert_not_called()
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), orig)
            self.assertEqual(repair.packet_hash(p), repair.packet_hash(backup))
            self.assertEqual(MP4(p)["©gen"], ["Audiobook"])
            marks = audio.inspect(p)["chapters"]
            self.assertEqual([c["start"] for c in marks], [0, 2])
            self.assertEqual(repair.nero_titles(p, marks), ["Opening", "Story"])
            self.assertEqual(repair.run(p, names=True)["status"], "unchanged")
