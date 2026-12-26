import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from mutagen.mp4 import MP4, Atoms

import audio
import book_metadata as meta
import engine
import repair
from select_books import Book, edition_title


def box(key, value):
    return struct.pack(">I4s", len(value) + 8, key) + value


def audible(values):
    entries = [struct.pack(">BH", 128, len(k)) + k + struct.pack(">HI", 1, len(v)) + v for k, v in values]
    return box(b"meta", struct.pack(">I", len(entries)) + b"".join(entries))


class TagPolicy(unittest.TestCase):
    def test_description_credit_and_sound_check_are_not_synopses(self):
        credit = "Read by Jo Day"
        sound_check = " 0000AB12" * 10
        tags = {"©des": [credit], "desc": [credit], "ldes": [sound_check]}
        clean = repair.normalize(tags)
        self.assertEqual(clean["©nrt"], ["Jo Day"])
        self.assertEqual(clean["©wrt"], ["Jo Day"])
        self.assertFalse(set(meta.DESCRIPTIONS).intersection(clean))
        self.assertEqual(repair.normalize(clean), clean)
        for conflict in ({"©wrt": ["Pat Day"]}, {"desc": ["Read by Pat Day"]}):
            result = repair.normalize({**tags, **conflict})
            self.assertNotIn("©nrt", result)
            self.assertEqual(result["©des"], [credit])
        for prose in (credit + " in London.", sound_check + " notes"):
            self.assertEqual(repair.normalize({"desc": [prose]})["desc"], [prose])

    def test_audiobookshelf_fields_visible_to_ffprobe_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"Orbit.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                            "-metadata", "title=Orbit: A Journey Of Discovery", "-metadata", "artist=Jo Day",
                            "-metadata", "genre=Fantasy/Fiction; Fantasy", "-metadata", "comment=Old notes",
                            "-f", "ipod", path], check=True)
            book = MP4(path)
            book["©nrt"] = ["Sam Lee", "Robin Day"]
            book["©pub"] = ["Music Press"]
            book[meta.FREE+"audible_asin"] = [b"B123456789"]
            book[meta.FREE+"isbn"] = [b"9780306406157"]
            book.save()
            original = repair.packet_hash(path)
            line = "An astronaut must navigate a new galaxy to find her way home."
            with patch("book_metadata.work", return_value=dict(year=1981, logline=line,
                                                               series="Up In The Air", position=1.5)):
                self.assertEqual(repair.run(path)["status"], "verified")
                self.assertEqual(repair.run(path)["status"], "unchanged")
            self.assertEqual(repair.packet_hash(path), original)
            report = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format_tags",
                                              "-of", "json", path])
            tags = {k.lower(): v for k, v in json.loads(report)["format"]["tags"].items()}
            expected = dict(title="Orbit", album="Orbit", subtitle="A Journey of Discovery",
                            artist="Jo Day", album_artist="Jo Day", composer="Sam Lee, Robin Day",
                            publisher="Music Press", date="1981", year="1981", genre="Fantasy; Fiction",
                            comment=line, description=line, series="Up in the Air", language="English",
                            asin="B123456789", isbn="9780306406157")
            expected["series-part"] = "1.5"
            self.assertEqual({key: tags.get(key) for key in expected}, expected)
            facts = engine.report(path)["facts"]
            self.assertEqual(facts["Title"], "Orbit")
            self.assertEqual(facts["Subtitle"], expected["subtitle"])

    def test_split_once_and_restore_the_full_title_for_matching(self):
        for main in ("Orbit?", "Run!", "At 12:30"):
            title = main + ": A Journey: Book 5"
            tags = {"©nam": [title], "sonm": [title], "soal": [title], "©ART": ["Jo Day"]}
            meta.audiobookshelf(tags)
            for key in ("©nam", "©alb", "sonm", "soal"):
                self.assertEqual(tags[key], [main])
            self.assertEqual(tags[meta.FREE+"SUBTITLE"], [b"A Journey: Book 5"])
            for filename in (main, main + " - A Journey - Book 5"):
                restored = repair.normalize(tags, title=filename, author="Jo Day")
                self.assertEqual(restored["©nam"], [title])
        tags = {"©nam": ["Orbit: The Return"], meta.FREE+"SUBTITLE": [b"A Space Story"]}
        original = dict(tags)
        meta.audiobookshelf(tags)
        self.assertEqual(tags, original)

    def test_placeholder_subtitle_does_not_become_part_of_the_title(self):
        for title in ("Orbit", "2084"):
            tags = {"©nam": [title], "©ART": ["Ann Li"], meta.FREE+"SUBTITLE": [b"null"]}
            self.assertEqual(audio.recording_title(dict(title=title, subtitle="Null")), title)
            restored = repair.normalize(tags)
            self.assertNotIn(meta.FREE+"SUBTITLE", restored)
            self.assertEqual(restored["©nam"], [title])

    def test_placeholder_after_colon_is_not_recreated_on_export(self):
        key = meta.FREE+"SUBTITLE"
        for suffix in ("null", "Null", " NULL "):
            title = "Orbit: " + suffix
            self.assertEqual(edition_title(Book(title, "Ann Li")), "Orbit")
            self.assertEqual(audio.recording_title(dict(title=title, subtitle="The Return")), "Orbit: The Return")
            tags = {"©nam": [title], "sonm": [title], "soal": [title], key: [b"null"]}
            meta.audiobookshelf(tags)
            self.assertEqual(tags, {field: ["Orbit"] for field in ("©nam", "©alb", "sonm", "soal")})
            meta.audiobookshelf(tags)
            self.assertNotIn(key, tags)
        self.assertEqual(edition_title(Book("Null", "Ann Li")), "Null")
        tags = {"©nam": ["Orbit: Null Island: Book 2"], key: [b"NULL"]}
        meta.audiobookshelf(tags)
        self.assertEqual(tags[key], [b"Null Island: Book 2"])

    def test_null_values_cannot_mask_a_real_subtitle(self):
        key, alias = meta.FREE+"SUBTITLE", "----:other:Subtitle"
        for raw in ({key: [b"null", b"The Return", b" "]},
                    {alias: [b"The Return"], key: [b"Null"]},
                    {key: [b""], alias: [b"NULL", b"The Return"]}):
            tags = repair.normalize({"©nam": ["Orbit: null"], **raw})
            meta.audiobookshelf(tags)
            self.assertEqual(tags[key], [b"The Return"])
            self.assertNotIn(alias, tags)
            self.assertEqual(tags["©nam"], ["Orbit"])

    def test_join_maps_id3_book_fields_without_copying_track_comments(self):
        from mutagen.id3 import ID3, TCON, TIT3, TXXX, COMM
        from join_audio import tags_for
        class Track(dict):
            tags = ID3()
        track = Track(TCON=TCON(text=["Adventure", "Fiction"]), TIT3=TIT3(text=["Into The Night"]))
        track.tags.add(TXXX(desc="SUBTITLE", text=["null"]))
        for name, value in {"MVNM": "Out Of Time", "MVIN": "2.5", "ISBN": "9780306406157",
                            "AUDIBLE_ASIN": "B123456789", "DESCRIPTION": "A longer publisher synopsis."}.items():
            track.tags.add(TXXX(desc=name, text=[value]))
        track.tags.add(COMM(text=["Track comment"]))
        tags = tags_for(Book("Orbit", "Ann Li"), [track], {})
        meta.audiobookshelf(tags)
        self.assertEqual(tags["desc"], ["A longer publisher synopsis."])
        self.assertEqual(tags["©gen"], ["Adventure; Fiction"])
        self.assertNotIn("©cmt", tags)
        for k, v in {"SUBTITLE":"Into the Night", "SERIES":"Out of Time", "SERIES-PART":"2.5",
                     "ISBN":"9780306406157", "ASIN":"B123456789"}.items():
            self.assertEqual(meta.first(tags, meta.FREE+k), v)

    def test_join_confirms_listing_labels_and_reader_from_tracks(self):
        from mutagen.id3 import ID3, COMM, TXXX
        from join_audio import tags_for

        class Track(dict):
            def __init__(self, album="The Crossing", author="Ann Li", credit="Read by Jo Day;"):
                super().__init__(TALB=album, TPE1=author)
                self.tags = ID3()
                self.tags.add(COMM(text=[credit]))

        book = Book("Voyages Series 02 - Crossing", "Ann Li")
        result = tags_for(book, [Track(), Track()], {})
        self.assertEqual(result["©nam"], ["The Crossing"])
        self.assertEqual(result[meta.FREE+"SERIES"], [b"Voyages"])
        self.assertEqual(result[meta.FREE+"SERIES-PART"], [b"2"])
        self.assertEqual(result["©wrt"], ["Jo Day"])
        self.assertNotIn("©cmt", result)
        self.assertEqual(repair.normalize(result, title=book.title), result)
        dated = Book("The Crossing (1595)", "Ann Li")
        self.assertEqual(tags_for(dated, [Track(), Track()], {})["©nam"], ["The Crossing"])
        for other in (Track(""), Track("Other"), Track(author="Other")):
            for listed in (book, dated):
                self.assertEqual(tags_for(listed, [Track(), other], {})["©nam"], [listed.title])
        for credit in ("Read by Pat Day", "Read by Jo Day on tape", "Read by the author", ""):
            self.assertNotIn("©nrt", tags_for(book, [Track(), Track(credit=credit)], {}))
        conflict = Track()
        conflict.tags.add(TXXX(desc="SERIES", text=["Other"]))
        self.assertEqual(tags_for(book, [conflict, Track()], {})["©nam"], [book.title])

    def test_year_prefix_needs_consistent_album_and_author_tags(self):
        from join_audio import tags_for

        class Track(dict):
            tags = None

        album = "The Crossing (Northbound)"
        track = Track(TALB=album, TPE1="Ann Li")
        book = Book("1892 - " + album, "Li, Ann")
        tags = tags_for(book, [track, track], {})
        self.assertEqual(tags["©nam"], [album])
        self.assertEqual(tags["©ART"], ["Ann Li"])
        for other in (Track(TALB=album, TPE1="Sam Li"), Track(TALB="The Crossing", TPE1="Ann Li"), Track()):
            for author in ("Li, Ann", "Ann Li"):
                result = tags_for(Book(book.title, author), [track, other], {})
                self.assertEqual(result["©nam"], [book.title])
                self.assertEqual(result["©ART"], [author])
        coauthors = Book(book.title, "Ann Li, Sam Lee")
        self.assertEqual(tags_for(coauthors, [track], {})["©nam"], [book.title])
        self.assertEqual(tags_for(Book("1984", "Ann Li"), [track], {})["©nam"], ["1984"])

    def test_mp4_joins_require_a_unanimous_album_to_remove_date_labels(self):
        from join_audio import tags_for
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"Track.m4a"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                            "-metadata", "album=Orbit", "-metadata", "album_artist=Li, Ann", path], check=True)
            tracks = [MP4(path), MP4(path)]
        for label in ("[1981] Orbit", "(1981) - Orbit", "1981 – Orbit", "Orbit [1981]", "Orbit (1981)"):
            tags = tags_for(Book(label, "Ann Li"), tracks, {})
            self.assertEqual(tags["©nam"], ["Orbit"])
            self.assertEqual(tags["©ART"], ["Ann Li"])
        for label in ("1981 Orbit", "Orbit (Part 1)", "9999 - Orbit"):
            self.assertEqual(tags_for(Book(label, "Ann Li"), tracks, {})["©nam"], [label])
        tracks[-1].tags["©alb"] = ["Elsewhere"]
        book = Book("1981 - Orbit", "Ann Li")
        self.assertEqual(tags_for(book, tracks, {})["©nam"], [book.title])

    def test_managed_repair_keeps_confirmed_title_despite_dated_filename(self):
        with tempfile.TemporaryDirectory() as tmp, patch("library.root", return_value=Path(tmp)/"Books"):
            path = Path(tmp)/"Books"/"Ann Li"/"1892 - The Crossing.m4b"
            path.parent.mkdir(parents=True)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                            "-metadata", "title=1892 - The Crossing", "-metadata", "album=The Crossing",
                            "-metadata", "artist=Li, Ann",
                            "-f", "ipod", path], check=True)
            repair.run(path)
            self.assertEqual(MP4(path)["©nam"], ["The Crossing"])
            self.assertEqual(repair.run(path)["status"], "unchanged")

    def test_generated_book_and_secondary_copyright(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"Book.m4b"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3",
                            "-metadata", "title=Along The Edge Of Time", "-metadata", "artist=Ann Li",
                            "-metadata", "copyright=Old publisher", "-f", "ipod", path], check=True)
            tags = MP4(path)
            tags["©nrt"] = ["Sam Lee", "Robin Day"]
            tags["©wrt"] = ["Another name"]
            tags[meta.FREE+"COPYRIGHT"] = [b"Other notice"]
            tags.save()
            title = (b"TITLE", b"Keep this")
            block = audible([title, (b"COPYRIGHT", b"Old notice")])
            cover = box(b"cvrx", b"preserve these unrelated bytes")
            nested = box(b"tags", block + cover + box(b"tseg", block))
            extra = box(b"cprt", b"Other copyright") + nested
            with path.open("r+b") as stream:
                atoms = Atoms(stream)
                for key in (b"moov", b"moov.udta"):
                    atom = atoms[key]
                    self.assertEqual(atom.offset + atom.length, path.stat().st_size)
                    stream.seek(atom.offset)
                    stream.write(struct.pack(">I", atom.length+len(extra)))
                stream.seek(0, 2)
                stream.write(extra)
            original = path.read_bytes()
            preview = repair.run(path, dry_run=True)
            self.assertIn("additional copyright", preview["tags"])
            self.assertEqual(path.read_bytes(), original)
            result = repair.run(path)
            backup = Path(result["backup"])
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(repair.packet_hash(backup), repair.packet_hash(path))
            self.assertEqual(repair.run(path)["status"], "unchanged")
            self.assertFalse(repair.extra_copyright(path))
            self.assertIn(audible([title]) + cover + box(b"tseg", audible([title])), path.read_bytes())
            new = MP4(path)
            self.assertEqual(new[meta.LANGUAGE], [b"English"])
            self.assertEqual(audio.inspect(path)["stream_language"], "eng")
            self.assertFalse(any(meta.copyright_tag(k) for k in new))
            self.assertEqual(new["©wrt"], ["Sam Lee, Robin Day"])
            self.assertEqual(new["©nrt"], new["©wrt"])
            self.assertEqual(new["©nam"], ["Along the Edge of Time"])
            self.assertEqual(new["©nam"], new["©alb"])
            self.assertEqual(audio.inspect(path)["metadata"]["narrator"], "Sam Lee, Robin Day")

    def test_language_uses_recording_then_listing_then_default(self):
        for stream, tag, listing, name, code in [
            ("spa", None, "English", "Spanish", "spa"),
            ("deu", None, "Spanish", "German", "deu"),
            ("xxx", "XXX", "English", "English", "eng"),
            ("und", "French", "English", "French", "fra"),
            ("und", "und", "es-MX", "Spanish", "spa"),
            ("und", None, "", "English", "eng"),
        ]:
            with self.subTest(stream=stream, tag=tag, listing=listing), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/"Orbit.m4b"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                                "-metadata:s:a:0", "language="+stream, "-f", "ipod", path], check=True)
                if tag:
                    book = MP4(path)
                    book["----:com.pilabor.tone:LANGUAGE"] = [tag.encode()]
                    book.save()
                if not tag and stream == "und":
                    self.assertIsNone(audio.inspect(path)["metadata"]["language"])
                source = Book("Orbit", narrator="Jo Ward", lang=listing)
                repair.run(path, source=source)
                self.assertEqual(MP4(path)[meta.LANGUAGE], [name.encode()])
                self.assertEqual(MP4(path)["©nrt"], ["Jo Ward"])
                self.assertEqual(audio.inspect(path)["stream_language"], code)
                self.assertEqual(repair.run(path)["status"], "unchanged")

    def test_cast_names_and_missing_credit(self):
        self.assertEqual(meta.narrators(["Jo A; Sam B & Jo A", "Kim C and Robin D"]), "Jo A, Sam B, Kim C, Robin D")
        self.assertEqual(meta.narrators(["Various Narrators", "Sam", "Others"]), "Sam")
        for label in ("Various artists", "Full Cast", "Multiple Narrators"):
            tags = repair.normalize({"©nrt": [label], "©wrt": ["Other"]})
            self.assertEqual(tags["©nrt"], ["Various"])
            self.assertEqual(tags["©wrt"], tags["©nrt"])
        tags = repair.normalize({"©wrt": ["Music credit"]})
        self.assertNotIn("©nrt", tags)
        self.assertEqual(tags["©wrt"], ["Music credit"])
        self.assertEqual(repair.normalize(tags, reader="Jo Doe")["©wrt"], ["Jo Doe"])

    def test_recording_lookup_supplies_credits(self):
        tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"], "©nrt": ["Various"]}
        for readers, expected in [([{}, {}], "Various"), ([{"name":"Sam"}, {"name":"Jo"}], "Sam, Jo")]:
            with patch("book_metadata.published_work", return_value={}), \
                 patch("covers.catalog_product", return_value={"narrators": readers}):
                result = meta.apply(tags, 3600, online=True)
            self.assertEqual(result["©nrt"], [expected])
            self.assertEqual(result["©wrt"], [expected])

    def test_combined_byline_in_both_managed_fields(self):
        combined = "A Walk by the Sea by Ann Li"
        tags = repair.normalize({}, title=combined, author=combined)
        self.assertEqual(tags["©nam"], ["A Walk by the Sea"])
        self.assertEqual(tags["©alb"], tags["©nam"])
        self.assertEqual(tags["©ART"], ["Ann Li"])
        self.assertEqual(tags["aART"], tags["©ART"])
        self.assertEqual(repair.normalize(tags, title=combined, author=combined), tags)

    def test_managed_filename_preserves_a_matching_embedded_subtitle(self):
        source = {"©nam": ["Orbit: The Return"], "©ART": ["Ann Li"], "sonm": ["Old"]}
        tags = repair.normalize(source, title="Ann_Li__-_Orbit", author="Ann Li")
        for key in ("©nam", "©alb", "sonm"):
            self.assertEqual(tags[key], source["©nam"])
        self.assertEqual(repair.normalize(tags, title="Orbit", author="Ann Li"), tags)
        for title, author in [("Orbit", "Jo Day"), ("Orbit Two", "Ann Li")]:
            self.assertEqual(repair.normalize(source, title=title, author=author)["©nam"], [title])

    def test_numbered_filename_cannot_reintroduce_a_series_position(self):
        source = {"©nam": ["Orbit: A Novel (Unabridged)"], "©alb": ["Orbit"], "sonm": ["8 - Orbit"]}
        self.assertEqual(repair.normalize(source)["©nam"], ["Orbit"])
        tags = repair.normalize(source, title="8 - Orbit", author="Ann Li")
        for key in ("©nam", "©alb", "sonm"):
            self.assertEqual(tags[key], ["Orbit"])
        self.assertEqual(repair.normalize(tags, title="8 - Orbit", author="Ann Li"), tags)

    def test_titles_and_sort_fields(self):
        punctuated = repair.normalize({"©nam": ["Orbit: The Return"]}, title="Orbit the Return")
        self.assertEqual(punctuated["©nam"], ["Orbit: The Return"])
        title = "The Map Of A City: A Walk Through The U.S. With McKay"
        expected = "The Map of a City: A Walk Through the U.S. with McKay"
        self.assertEqual(edition_title(Book(title)), expected)
        self.assertEqual(edition_title(Book("What We Live For")), "What We Live For")
        self.assertEqual(edition_title(Book("A Tale Of Two: The Return Of J. A. Smith (A Memoir)")),
                         "A Tale of Two: The Return of J. A. Smith (A Memoir)")
        self.assertEqual(edition_title(Book("A Room With A View")), "A Room with a View")
        tags = repair.normalize({"©nam": [title], "sonm": [title], "soal": [title], "©ART": ["The Band"]})
        for key in ("©nam", "©alb", "sonm", "soal"):
            self.assertEqual(tags[key], [expected])
        self.assertEqual(tags["©ART"], ["The Band"])

    def test_split_m4bs_combine_readers_and_discard_copyright(self):
        from join_audio import tags_for
        with tempfile.TemporaryDirectory() as tmp:
            tracks = []
            for i, reader in enumerate(("Sam Lee", "Jo Day", "Sam Lee")):
                p = Path(tmp)/f"{i}.m4b"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                                "-metadata", "copyright=notice", "-f", "ipod", p], check=True)
                track = MP4(p)
                track["©nrt"] = [reader]
                tracks.append(track)
            tags = tags_for(Book("A Walk In The Woods: The Way Of The Pines", "Ann Li"), tracks, {})
            self.assertNotIn("cprt", tags)
            self.assertEqual(tags["©nam"], ["A Walk in the Woods: The Way of the Pines"])
            self.assertEqual(tags["©nrt"], ["Sam Lee, Jo Day"])
            self.assertEqual(tags["©nrt"], tags["©wrt"])

    def test_freeform_tags_and_aliases(self):
        tags = {meta.FREE+"NARRATOR": [b"Full Cast"], meta.FREE+"SUBTITLE": [b"The Last Of Us"],
                meta.FREE+"Audio Copyright": [b"notice"], "©cpy": ["notice"], "©phg": ["notice"]}
        self.assertEqual(repair.normalize(tags), {
            "©nrt": ["Various"], "©wrt": ["Various"], "stik": [2], "©gen": ["Audiobook"],
            meta.FREE+"SUBTITLE": [b"The Last of Us"]})

    def test_join_reads_explicit_mp3_credits(self):
        from mutagen.id3 import ID3, TXXX
        from join_audio import tags_for
        class Track(dict):
            def __init__(self, name):
                self.tags = ID3()
                self.tags.add(TXXX(desc="NARRATOR", text=[name]))
        tags = tags_for(Book("Orbit", "Ann Li"), [Track("Jo Lee"), Track("Robin Day")], {})
        self.assertEqual(tags["©wrt"], ["Jo Lee, Robin Day"])
        self.assertEqual(tags["©nrt"], tags["©wrt"])
