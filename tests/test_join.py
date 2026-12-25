import subprocess
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from struct import pack
from unittest.mock import Mock, patch

from mutagen.mp3 import MPEGFrame

import audio
import join_audio as join
import shelf
import tui
from finder import find
from net import Client, FILES, Problem
from select_books import Book, rank

ID = "b"*40


def indexed_track():
    """Generated CBR frames with a separate, silent VBRI index frame."""
    payload = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=4",
                                       "-b:a", "128k", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-"])
    stream = BytesIO(payload)
    sizes = []
    while stream.tell() < len(payload):
        start = stream.tell()
        MPEGFrame(stream)
        sizes.append(stream.tell() - start)
    sizes.insert(0, sizes[0])
    entries = [sum(sizes[i:i+8]) for i in range(0, len(sizes)-7, 8)]
    index = pack(">4s3H2I4H", b"VBRI", 1, 0, 100, sum(sizes), len(sizes), len(entries), 1, 2, 8)
    header = payload[:4] + bytes(32) + index + pack(f">{len(entries)}H", *entries)
    return header.ljust(sizes[0], b"\x00") + payload


class Join(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mp3 = []
        for i in (1, 2):
            cls.mp3.append(subprocess.check_output([
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={400*i}:duration={i}",
                "-metadata", "artist=Jo", "-metadata", "album=Orbit", "-metadata", "track="+str(i),
                "-f", "mp3", "pipe:1"]))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = Client(self.root / "cache")
        self.client.key = "local"
        self.rows = [{"name": f"Orbit-{i}.mp3", "url": FILES + f"/Orbit/Orbit-{i}.mp3"} for i in (1, 2)]
        self.record = {"hash": ID, "author": "Jo", "title": "Jo - Orbit (2016)", "audioCount": 2,
                       "primary": {"name": "Orbit-2.mp3"}, "audioSize": sum(map(len, self.mp3))}
        self.book = next(shelf.parse_shelf([self.record]))
        self.client.read = Mock(return_value={"tracks": self.rows})
        def request(url, method):
            data = self.mp3[0 if "Orbit-1" in url else 1]
            resp = Mock(headers={"Content-Type": "audio/mpeg", "Content-Length": str(len(data))})
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=False)
            resp.iter_content.return_value = [data]
            return resp
        self.client.request = Mock(side_effect=request)

    def test_join_applies_book_and_chapter_names_before_encoding(self):
        from mutagen.mp4 import MP4
        import repair
        line = "Two stranded pilots have one orbit to find their way home."
        def table(asin):
            return dict(asin=asin, isAccurate=True, runtimeLengthMs=3000, chapters=[
                dict(title="Liftoff", startOffsetMs=0, lengthMs=1000),
                dict(title="Landing", startOffsetMs=1000, lengthMs=2000)])
        with patch("book_metadata.work", return_value=dict(logline=line, year=1981)), \
                patch("covers.catalog_product", return_value=None), \
                patch("covers.catalog_asin", return_value="B123456789"), patch("chapters.table", side_effect=table):
            path, result = audio.download(self.client, self.book, self.root, metadata=True, names=True)
        self.assertEqual(result["metadata"]["comment"], line)
        self.assertEqual(MP4(path)["©day"], ["1981"])
        self.assertEqual(MP4(path)["----:com.apple.iTunes:ASIN"], [b"B123456789"])
        titles = ["Chapter 1: Liftoff", "Chapter 2: Landing"]
        self.assertEqual([c["title"] for c in result["chapters"]], titles)
        self.assertEqual(repair.nero_titles(path, result["chapters"]), titles)

    def test_join_shortens_silence_without_another_encode_or_source_cleanup(self):
        first = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=40",
            "-af", "volume=0:enable='between(t,3,37)'", "-f", "mp3", "pipe:1"])
        self.mp3 = [first, self.mp3[1]]
        self.record["audioSize"] = sum(map(len, self.mp3))
        self.book = next(shelf.parse_shelf([self.record]))
        with patch("covers.catalog_product", return_value=None), patch("book_metadata.published_work", return_value={}), \
             patch("join_audio.encode", wraps=join.encode) as encode, patch("send2trash.send2trash") as trash:
            path, report = audio.download(self.client, self.book, self.root, metadata=True)
            encode.assert_called_once()
            trash.assert_not_called()
        self.assertTrue(30 < report["trimmed"] < 32)
        self.assertAlmostEqual(report["chapters"][1]["start"], 9, delta=.2)
        self.assertTrue(join.original_folder(path, self.book).is_dir())

    def test_aac_join_and_reuse_originals(self):
        import preferences
        archive = self.root / "Separate archive"
        archive.mkdir()
        self.enterContext(patch("preferences.settings", return_value=dict(preferences.settings(), originals=str(archive))))
        events = []
        path, result = audio.download(self.client, self.book, self.root, events.append)
        self.assertEqual(path.name, "Orbit.m4b")
        self.assertEqual(result["codec"], "aac")
        self.assertLess(abs(result["kbps"] - 128), 16)
        self.assertEqual(result["metadata"]["author"], "Jo")
        self.assertEqual([c["title"] for c in result["chapters"]], ["Chapter 1", "Chapter 2"])
        self.assertTrue(any("Encoding 128 kbps AAC" in str(x) for x in events))
        self.assertTrue(any("Verifying audio" in str(x) for x in events))
        backup = join.original_folder(path, self.book)
        self.assertEqual(backup.parent, archive)
        tracks = sorted(backup.glob("*.mp3"))
        self.assertEqual([t.read_bytes() for t in tracks], self.mp3)
        raw = b"".join(subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(t), "-f", "s24le", "-"])
                       for t in tracks)
        self.assertLessEqual(abs(result["duration"] - len(raw)/(3 * 44100)), 1024/44100 + .001)
        self.assertRaises(Problem, audio.download, self.client, self.book, self.root)
        path.unlink()
        self.client.request.reset_mock()
        _, again = audio.download(self.client, self.book, self.root)
        for field in ("chapters", "metadata", "duration", "channels", "codec"):
            self.assertEqual(again[field], result[field])
        self.client.request.assert_not_called()

    def test_trash_only_new_verified_sources_and_repair_backup(self):
        import repair
        from mutagen.mp4 import MP4, MP4Cover
        from test_covers import jpeg
        line = "Two stranded pilots have one orbit to find their way home."
        tags = {"©nam": ["Orbit"], "©alb": ["Orbit"], "©ART": ["Jo"], "©pub": ["Books"],
                "©nrt": ["Lee"], "covr": [MP4Cover(jpeg((100, 100)))]}
        self.enterContext(patch("join_audio.tags_for", side_effect=lambda *_: dict(tags)))
        self.enterContext(patch("book_metadata.work", return_value=dict(year=1981, logline=line)))
        destination = self.root / "Orbit.m4b"
        def move(name):
            self.assertTrue(destination.is_file())
            self.assertFalse(audio.inspect(destination)["warnings"])
            Path(name).rename(self.root / ("trashed-" + Path(name).name))
        trash = self.enterContext(patch("send2trash.send2trash", side_effect=move))
        path, report = audio.download(self.client, self.book, self.root, metadata=True)
        folder = join.original_folder(path, self.book)
        trash.assert_called_once_with(str(folder))
        self.assertEqual(report["originals"], "Moved to Trash")
        self.assertFalse(folder.exists())
        (self.root / ("trashed-" + folder.name)).rename(folder)
        path.unlink()
        audio.download(self.client, self.book, self.root, metadata=True)
        self.assertTrue(folder.is_dir())
        trash.reset_mock()
        saved = MP4(path)
        saved["cprt"] = ["Remove me"]
        saved.save()
        before = path.read_bytes()
        repair.run(path, dry_run=True)
        trash.assert_not_called()
        result = repair.run(path)
        self.assertIsNone(result["backup"])
        self.assertEqual(result["report"]["originals"], "Moved to Trash")
        self.assertEqual((self.root / "trashed-Orbit.m4b").read_bytes(), before)
        self.assertTrue(path.is_file())
        trash.assert_called_once()

    def test_mid_frame_splits_recover_the_continuous_decode_only_with_exact_overlap(self):
        from mutagen.id3 import ID3, TRCK
        source = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=sample_rate=24000:duration=4:seed=1,apad=pad_dur=2",
            "-b:a", "64k", "-reservoir", "0", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "-"])
        expected = subprocess.check_output(["ffmpeg", "-v", "error", "-xerror", "-f", "mp3",
                                            "-i", "pipe:0", "-f", "s24le", "-"], input=source)
        files = [self.root / f"{i}.mp3" for i in range(3)]
        for path, chunk in zip(files, (source[:10301], source[9901:20907], source[20506:])):
            tags = ID3()
            tags.add(TRCK(text=["1"]))
            tags.save(path)
            with path.open("ab") as stream:
                stream.write(chunk + b"TAG" + bytes(125))
        before = [f.read_bytes() for f in files]
        pcm = self.root/"test.pcm"
        rate, channels, offsets, _, repaired = join.decode(files, pcm, str)
        self.assertEqual((rate, channels, repaired), (24000, 1, [1, 2, 3]))
        self.assertEqual(len(offsets), 4)
        self.assertEqual(offsets[-1] * 3, len(expected))
        self.assertEqual(pcm.read_bytes(), expected)
        pcm.unlink()
        join.decode(files, pcm, str)  # Retrying in the same workspace must be safe.
        self.assertEqual(pcm.read_bytes(), expected)
        self.assertEqual([f.read_bytes() for f in files], before)
        # A partial copy of silent padding can be dropped. Repeating a
        # non-silent audio frame the same way must fail the PCM check.
        frame = 192  # MPEG-2, 64 kb/s at 24 kHz
        for repeated in (source[-frame:], source[30*frame:31*frame]):
            tail = repeated * 8 + repeated[:53]
            files[-1].write_bytes(before[-1][:-128-8*frame] + tail + before[-1][-128:])
            if repeated == source[-frame:]:
                silent = self.root/"silent.pcm"
                join.decode(files, silent, str)
                self.assertEqual(silent.read_bytes(), expected)
            else:
                with self.assertRaisesRegex(Problem, "tail contains audio"):
                    join.decode(files, self.root/"unsafe.pcm", str)
        files[-1].write_bytes(before[-1])
        with files[1].open("r+b") as stream:
            stream.seek(join.MP3(files[1]).tags.size + 5)
            byte = stream.read(1)[0]
            stream.seek(-1, 1)
            stream.write(bytes([byte ^ 1]))
        with self.assertRaisesRegex(Problem, "order conflicts"):
            join.decode(files, self.root/"bad.pcm", str)

    def test_grouped_tracks_require_matching_start_numbers_totals_and_titles(self):
        tracks = [dict(TRCK=n, TIT2=n+" - Orbit", TALB="Orbit") for n in ("01/08", "04/08", "07/08")]
        self.assertTrue(join.grouped_numbers(tracks, [3, 3, 2]))
        for wrong in (None, [3, 3], [3, 3, 3], [3, 2, 3], [0, 6, 2], [3, True, 4]):
            self.assertFalse(join.grouped_numbers(tracks, wrong))
        for change in (dict(TRCK="05/08"), dict(TIT2="04/08 - Other"), dict(TALB="")):
            self.assertFalse(join.grouped_numbers([tracks[0], dict(tracks[1], **change), tracks[2]], [3, 3, 2]))

    def test_lyrics3_trailer_preserves_audio_and_id3(self):
        source, other = (self.root / name for name in ("1.mp3", "2.mp3"))
        data, second = self.mp3
        source.write_bytes(data)
        other.write_bytes(second)
        reference = self.root / "clean.pcm"
        join.decode([source, other], reference, str)
        body = b"LYRICSBEGININD0000210LYR00000ETT00005Orbit"
        trailer = body + b"%06d" % len(body) + b"LYRICS200"
        tag = b"TAG" + bytes(125)
        for i, suffix in enumerate((b"", tag)):
            source.write_bytes(data + trailer + suffix)
            copy = self.root / f"clean-{i}.mp3"
            count, cut = join.mp3_repair.scan(source, join.MP3(source).info, restored=copy)
            self.assertGreater(count, 8)
            self.assertIsNone(cut)
            self.assertEqual(copy.read_bytes(), data + suffix)
        actual = self.root / "actual.pcm"
        join.decode([source, other], actual, str)
        self.assertEqual(actual.read_bytes(), reference.read_bytes())
        self.assertEqual(source.read_bytes(), data + trailer + tag)
        for malformed in (trailer[:-1], b"x" + trailer, trailer.replace(b"00005", b"00006"),
                          trailer.replace(b"LYRICSBEGIN", b"LYRICSBEGUN"), trailer[:-15] + b"000011LYRICS200"):
            source.write_bytes(data + malformed + tag)
            copy = self.root / "refused.mp3"
            self.assertEqual(join.mp3_repair.scan(source, join.MP3(source).info, restored=copy), (0, None))
            self.assertFalse(copy.exists())

    def test_join_accepts_jpg_alias_only_for_jpeg(self):
        from mutagen.id3 import APIC
        source = self.root / "1.mp3"
        source.write_bytes(self.mp3[0])
        track = join.MP3(source)
        for data in (b"not a JPEG", b"\xff\xd8\xff\xe0payload"):
            track.tags.setall("APIC", [APIC(mime="image/jpg", data=data)])
            tags = join.tags_for(self.book, [track], {})
            self.assertEqual(bool(tags.get("covr")), data.startswith(b"\xff"))

    def test_generic_mp3_recovery_restores_exact_pcm_and_keeps_sources(self):
        clean = [self.root / f"{i}.mp3" for i in (1, 2)]
        for path, data in zip(clean, self.mp3):
            path.write_bytes(data)
        original = self.root / "original.pcm"
        expected = join.decode(clean, original, str)[:3]
        first, second = self.mp3
        # Duplicate bytes across a frame, then append only the next frame's
        # header to the other track before its ID3v1 tag.
        header = second[join.MP3(clean[1]).info.frame_offset:][:12]
        damaged = [first[:4901] + first[2300:4901] + first[4901:],
                   second + header + b"TAG" + bytes(125)]
        for path, data in zip(clean, damaged):
            path.write_bytes(data)
        with self.assertRaises(Problem):
            join.decode(clean, self.root / "strict.pcm", str, recover=False)
        actual = self.root / "actual.pcm"
        events = []
        self.assertEqual(join.decode(clean, actual, events.append)[:3], expected)
        self.assertEqual(actual.read_bytes(), original.read_bytes())
        self.assertEqual([path.read_bytes() for path in clean], damaged)
        self.assertEqual(sum("Repairing track" in str(event) for event in events), 2)

    def test_restore_broken_sync_without_changing_a_sample(self):
        files = [self.root / f"{i}.mp3" for i in (1, 2)]
        for path, data in zip(files, self.mp3):
            path.write_bytes(data)
        reference = self.root / "reference.pcm"
        join.decode(files, reference, str)
        damaged = bytearray(self.mp3[1])
        with files[1].open("rb") as stream:
            stream.seek(join.MP3(files[1]).info.frame_offset)
            for _ in range(20):
                join.mp3_repair.MPEGFrame(stream)
            damaged[stream.tell()] = 0
        files[1].write_bytes(damaged)
        with self.assertRaises(Problem):
            join.decode(files, self.root / "strict.pcm", str, recover=False)
        actual = self.root / "actual.pcm"
        join.decode(files, actual, str)
        self.assertEqual(actual.read_bytes(), reference.read_bytes())
        self.assertEqual(files[1].read_bytes(), damaged)
        self.assertEqual((self.root / "restored-2.mp3").read_bytes(), self.mp3[1])

    def test_reconstruct_indexed_displacement_and_protect_originals(self):
        from mutagen.mp4 import MP4Cover
        from test_covers import jpeg
        from repair import file_hash
        clean = indexed_track()
        a, b = 8191, 16383
        broken = clean[:a] + clean[b-4:b] + clean[a:b-4] + clean[b:]
        path, other = self.root/"a.mp3", self.root/"b.mp3"
        other.write_bytes(self.mp3[1])
        path.write_bytes(clean)
        expected = file_hash(path)
        reference = self.root/"clean.pcm"
        join.decode([path, other], reference, str)
        path.write_bytes(broken)
        with self.assertRaisesRegex(Problem, "differs from the verified repair"):
            join.decode([path, other], self.root/"wrong.pcm", str, reconstructed={"1": "wrong"})
        (self.root/"restored-1.mp3").unlink()
        actual = self.root/"repaired.pcm"
        *_, repaired = join.decode([path, other], actual, str, recover=False, reconstructed={"1": expected})
        self.assertEqual(repaired, [1])
        self.assertEqual(actual.read_bytes(), reference.read_bytes())
        self.assertEqual(path.read_bytes(), broken)
        self.assertEqual((self.root/"restored-1.mp3").read_bytes(), clean)
        # The same damage on a new download must opt out of an otherwise eligible cleanup.
        self.mp3 = [broken, self.mp3[1]]
        self.book.size = sum(map(len, self.mp3))
        tags = {"©nam": ["Orbit"], "©alb": ["Orbit"], "©ART": ["Jo"], "©pub": ["Books"],
                "©nrt": ["Lee"], "covr": [MP4Cover(jpeg((100, 100)))]}
        with patch("join_audio.tags_for", return_value=tags), patch("send2trash.send2trash") as trash, \
                patch("book_metadata.work", return_value=dict(year=1981, logline="A new home awaits.")):
            dest, report = audio.download(self.client, self.book, self.root, metadata=True)
        self.assertFalse(report["warnings"])
        self.assertIn("Repaired MP3", report["originals"])
        self.assertEqual((join.original_folder(dest, self.book)/"001.mp3").read_bytes(), broken)
        trash.assert_not_called()

    def test_displacement_refuses_inconsistent_index_or_unpaired_shifts(self):
        clean = indexed_track()
        a, b = 8191, 16383
        bad = clean[:a] + clean[b-4:b] + clean[a:b-4] + clean[b:]
        path, target = self.root/"broken.mp3", self.root/"fixed.mp3"
        for data in [bad[:63] + bytes([bad[63] ^ 1]) + bad[64:], bad[:-1],
                     bad[:36] + b"none" + bad[40:], clean[:a] + b"abcd" + clean[a:-4]]:
            path.write_bytes(data)
            self.assertEqual(join.mp3_repair.scan(path, join.MP3(path).info, restored=target), (0, None))
            self.assertFalse(target.exists())

    def test_identical_audio_with_different_tags_blocks_publication(self):
        other = self.root / "other.mp3"
        other.write_bytes(self.mp3[0])
        tagged = join.MP3(other)
        tagged["TRCK"].text = ["2"]
        tagged.save()
        with patch.object(self, "mp3", [self.mp3[0], other.read_bytes()]):
            self.book.size = sum(map(len, self.mp3))
            with self.assertRaisesRegex(Problem, "Tracks 1 and 2 contain identical audio"):
                audio.download(self.client, self.book, self.root)
            self.assertFalse(list(self.root.rglob("*.m4b")))
            self.assertEqual([p.read_bytes() for p in sorted(self.root.rglob("00*.mp3"))], self.mp3)

    def test_unknown_corruption_is_not_cut(self):
        data = self.mp3[0]
        path = self.root / "one.mp3"
        for damaged in (data[:4100] + b"not a frame" + data[4160:],
                        data[:-70] + b"TAG" + bytes(125), data + b"partial header"):
            path.write_bytes(damaged)
            self.assertIsNone(join.mp3_repair.scan(path, join.MP3(path).info)[1])

    def test_no_output_on_bad_recovery(self):
        rule = {"shelf": ID, "damaged": [2], "pcm_sha256": "wrong hash"}
        with patch("join_audio.rules", return_value={join.fingerprint([]):rule}), \
             patch("join_audio.fingerprint", return_value=join.fingerprint([])):
            with self.assertRaisesRegex(Problem, "Recovered samples differ"):
                audio.download(self.client, self.book, self.root)
        self.assertFalse(list(self.root.glob("*.m4b")))
        self.assertEqual(len(list(self.root.rglob("*.mp3"))), 2)

    def test_library_reuses_originals_from_flat_layout(self):
        with patch.object(audio.library, "DESKTOP", self.root):
            path, _ = audio.download(self.client, self.book, self.root)
            original = join.original_folder(path, self.book)
            path.unlink()
            self.client.request.reset_mock()
            path, _ = audio.download(self.client, self.book)
            self.assertEqual(path, self.root / "Audiobooks" / "Jo" / "Orbit.m4b")
            self.assertEqual(join.original_folder(path, self.book), original)
            self.client.request.assert_not_called()

    def test_bad_aac_decode_is_not_published(self):
        original = join.run_ffmpeg
        def fail_verification(args, *rest):
            if "null" in args:
                raise Problem("Verification failed")
            return original(args, *rest)
        with patch("join_audio.run_ffmpeg", side_effect=fail_verification):
            with self.assertRaisesRegex(Problem, "Verification failed"):
                audio.download(self.client, self.book, self.root)
        self.assertFalse(list(self.root.glob("*.m4b")))

    def test_portable_aac_encoder(self):
        with patch("join_audio.aac_options", return_value=["-c:a", "aac"]):
            _, result = audio.download(self.client, self.book, self.root)
        self.assertEqual(result["codec"], "aac")
        self.assertEqual(len(result["chapters"]), 2)

    def test_mixed_tracks_resample_before_one_encode(self):
        for channels in (1, 2):
            with self.subTest(channels=channels):
                second = subprocess.check_output([
                    "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=700:duration=2",
                    "-ar", "22050", "-ac", str(channels), "-f", "mp3", "pipe:1"])
                with patch.object(self, "mp3", [self.mp3[0], second]):
                    self.book.size = sum(map(len, self.mp3))
                    steps = []
                    with patch.object(join, "encode", wraps=join.encode) as encode:
                        path, result = audio.download(self.client, self.book, self.root / str(channels), steps.append)
                    encode.assert_called_once()
                    self.assertIn("Converting track 2", str(steps))
                    self.assertEqual(join.MP4(path).info.sample_rate, 44100)
                    self.assertEqual(result["channels"], channels)
                    self.assertAlmostEqual(result["duration"], 3, delta=.25)
                    self.assertAlmostEqual(result["chapters"][1]["start"], 1, delta=.1)
                    backup = join.original_folder(path, self.book)
                    self.assertEqual((backup / "002.mp3").read_bytes(), second)

    def test_golden_uses_same_joiner_and_retains_sources(self):
        urls = [f"https://ipaudio.club/wp-content/uploads/Orbit/Orbit-{n}.mp3?_={n}" for n in (1, 2)]
        self.client.read.return_value = '<article><div class="post-single">' + "".join(
            f'<audio><source src="{url}"></audio>' for url in urls) + "</div></article>"
        book = Book("Orbit", "Jo", golden="https://goldenaudiobooks.com/jo-orbit/", release="ga-"+"1"*16, parts=2)
        path, info = audio.download(self.client, book, self.root)
        self.assertEqual(info["codec"], "aac")
        self.assertEqual([x["title"] for x in info["chapters"]], ["Chapter 1", "Chapter 2"])
        self.assertEqual((join.original_folder(path, book) / "001.mp3").read_bytes(), self.mp3[0])

    def test_order_and_origin(self):
        for tracks in [self.rows[::-1], [self.rows[0]]*2, self.rows[:1],
                       [self.rows[0], dict(self.rows[1], url="https://example.org/Orbit-2.mp3")]]:
            self.client.read.return_value = {"tracks": tracks}
            self.assertRaises(Problem, join.tracks, self.client, self.book)
        self.client.request.assert_not_called()

    def test_no_collection_or_single_mp3(self):
        for changes in [dict(title="Orbit Collection"), dict(audioCount=1), dict(audioCount=500)]:
            self.assertFalse(list(shelf.parse_shelf([dict(self.record, **changes)])))

    def test_tui_decline(self):
        win = Mock()
        win.get_wch.return_value = "\x1b"
        with patch.object(audio.library, "DESKTOP", self.root), patch("tui.message"), \
             patch("tui.find", return_value=([[self.book]], 0, False)), \
             patch("tui.choose", side_effect=[("\n", 0), ("q", 0)]), patch("audio.download") as save:
            self.assertEqual(tui.route(self.book), "Join")
            tui.results(win, "author", "Jo")
            save.assert_not_called()

    def test_native_file_first(self):
        b = self.book
        direct = Book("Orbit", "Jo", release="f"*40, direct="link", files=["a.m4b"])
        self.assertIs(rank([b, direct])[0], direct)
        magnet = Book("Orbit", "Jo", release="a"*40, magnet="magnet", files=["a.m4b"])
        with patch("shelf.library", return_value=[b]), patch("bay.search", return_value=([magnet], False)):
            groups, _, _ = find(self.client, author="Jo")
            self.assertEqual(groups, [[magnet, b]])

    def test_changed_edition_refused(self):
        with patch("join_audio.listing", return_value={"title": "Orbit"}):
            with self.assertRaisesRegex(Problem, "recording changed"):
                audio.download(self.client, self.book, self.root)
        self.assertFalse(list(self.root.glob("*.m4b")))

    def test_verified_maps(self):
        labels = {r["title"]: r for r in join.rules().values()}
        for title, n in (("Bad Monkey", 31), ("Skinny Dip", 32)):
            markers = labels[title]["markers"]
            self.assertEqual(len(markers), 34)
            self.assertEqual([name for _,_,name in markers if name.startswith("Chapter")],
                             [f"Chapter {x}" for x in range(1,n+1)])
        self.assertEqual(len(labels["Skinny Dip"]["damaged"]), 13)

    def test_cuts_are_guarded_and_never_overwrite_the_input(self):
        p = self.root / "test.mp3"
        p.write_bytes(b"before-block-block-end")
        result, = join.corrected_tracks([p], self.root, [(1, 7, 6)])
        self.assertEqual(result.read_bytes(), b"before-block-end")
        self.assertEqual(p.read_bytes(), b"before-block-block-end")
        self.assertRaises(Problem, join.corrected_tracks, [p], self.root, [(1, 2, 6)])
        rule = next(r for r in join.rules().values() if r["title"] == "Chapterhouse Dune")
        self.assertFalse(join.matches_source(rule, Book("Other", golden="page", release="other")))
        self.assertEqual(len(rule["markers"]), 50)
