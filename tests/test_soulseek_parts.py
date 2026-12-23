"""Public search replies and generated tracks only. No peer or real library is used."""
import asyncio
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch

import audio
import engine
import finder
import join_audio
import repair
import soulseek
import soulseek_pool
import wishlist
from net import Client, Problem, Stalled
from select_books import Book, rank

FOLDER = "Music\\Jo - Orbit\\"


def peer(*names, user="listener", folder=FOLDER):
    items = [Obj(filename=folder + name, filesize=100, attributes=[]) for name in names]
    return Obj(username=user, shared_items=items, has_free_slots=True, queue_size=0)


def results(*peers):
    return list(soulseek.selections(peers, "Jo", "Orbit"))


class SoulseekParts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = Client(self.root / "cache")
        self.client.workspace = self.root / "job"
        self.enterContext(patch("library.staging", return_value=self.root))
        self.enterContext(patch("library.root", return_value=self.root / "library"))

    def test_completed_size_requires_every_track_duration(self):
        result = peer("01.mp3", "02.mp3")
        result.shared_items[0].attributes = [Obj(key=1, value=300)]
        self.assertIsNone(finder.completed_size(results(result)[0]))
        result.shared_items[1].attributes = [Obj(key=1, value=360)]
        book, = results(result)
        self.assertEqual(book.seconds, 660)
        self.assertEqual(engine.offer(book, 0)["facts"]["Joined size"], "≈11 MB")

    def test_combined_byline_in_folder_identifies_one_work(self):
        result = peer("01.mp3", "02.mp3", folder="Music\\Orbit by Ann Li\\")
        book, = soulseek.selections([result], "Ann Li", "")
        self.assertEqual((book.title, book.author, book.parts), ("Orbit", "Ann Li", 2))

    def test_folder_separators_do_not_change_the_ordered_source_paths(self):
        folder = "Music\\Ann_Li__-_Near_the_Moon\\"
        result = peer("Part_02.mp3", "Part_01.mp3", folder=folder)
        book, = soulseek.selections([result], "Ann Li", "")
        self.assertEqual((book.title, book.author), ("Near the Moon", "Ann Li"))
        self.assertEqual((book.path, book.files), (folder, ["Part_01.mp3", "Part_02.mp3"]))

    def test_search_merges_repeated_replies_but_not_peers_or_directories(self):
        a = peer("Orbit part 02.mp3", "Orbit part 01.mp3")
        a.locked_items = peer("Orbit part 03.mp3").shared_items
        b = peer("Orbit part 01.mp3", user="another")
        c = peer("Orbit part 02.mp3", folder="Other\\Jo - Orbit\\")
        client = Obj(searches=Obj(search=AsyncMock(return_value=Obj(results=[a, b, c]))))
        book, = asyncio.run(soulseek.search(client, "Jo", "Orbit", seconds=0))
        self.assertEqual((book.title, book.author, book.parts, book.size), ("Orbit", "Jo", 2, 200))
        self.assertEqual(book.files, ["Orbit part 01.mp3", "Orbit part 02.mp3"])
        self.assertIn("orbit jo", [call.args[0] for call in client.searches.search.await_args_list])
        finder.remember(self.client, book)
        self.assertEqual(finder.lookup(self.client, book.release), book)
        row = engine.offer(book, 0)
        self.assertEqual((row["source"], row["route"], row["facts"]["Files"]), ("Soulseek", "Join", "2 MP3 tracks"))
        self.assertIsNone(wishlist.recommend([book], [row], "Orbit", "Jo"))
        single = Book("Orbit", "Jo", soul="other", files=["Orbit.m4b"])
        self.assertIs(rank([book, single])[0], single)

    def test_display_explicit_language_only(self):
        for folder, filename, expected in [
            ("Orbit [es-MX]", "Jo - Orbit.m4b", "Spanish"),
            ("Orbit", "Jo - Orbit (EN).m4b", "English"),
            ("Orbit", "Jo - Orbit.m4b", None),
        ]:
            book, = results(peer(filename, folder=folder + "\\"))
            self.assertEqual(engine.offer(book, 0)["facts"].get("Language"), expected)
        parts, = results(peer("01 [Spanish].mp3", "02 [Spanish].mp3"))
        self.assertEqual(parts.lang, "Spanish")

    def test_ambiguous_or_incomplete_sets_are_not_offered(self):
        for names in [("01.mp3", "03.mp3"), ("1.mp3", "01.mp3"), ("01.m4a", "02.aac"),
                      ("01 of 03.mp3", "02 of 03.mp3"), ("first.mp3", "last.mp3"),
                      ("01.mp3", "..\\02.mp3"), ("Orbit Part 1.m4b", "Orbit Part 3.m4b")]:
            with self.subTest(names=names):
                self.assertEqual(results(peer(*names)), [])
        book, = results(peer(*(f"Chapter {i} - Name {i}.mp3" for i in range(11, 0, -1))))
        self.assertEqual(book.files[9], "Chapter 10 - Name 10.mp3")
        split, = results(peer("Jo - Orbit - Part 1.aac", "Jo - Orbit - Part 2.aac", folder="Audio\\"))
        self.assertEqual(split.title, "Orbit")
        self.assertFalse(any(b.parts for b in results(peer("01 - First.m4b", "02 - Last.m4b"))))
        for changed in [replace(book, soul="other"), replace(book, track_sizes=[101] * 11),
                        replace(book, files=book.files[::-1]), replace(book, files=["../x.mp3"]+book.files[1:])]:
            self.assertRaises(Problem, soulseek.tracks, changed)

    def test_directory_must_still_match_all_search_results(self):
        book, = results(peer("1.mp3", "2.mp3"))
        row = Obj(name=FOLDER[:-1], files=[Obj(filename=n, filesize=100) for n in book.files])
        client = Obj(execute=AsyncMock(return_value=[row]))
        def confirm():
            asyncio.run(soulseek.confirm_folder(client, book.soul, book.path, ".mp3", book.release))
        confirm()
        row.files[0].filesize = 99
        self.assertRaises(Problem, confirm)
        row.files[0].filesize = 100
        row.files.append(Obj(filename="3.mp3", filesize=100))
        self.assertRaises(Problem, confirm)
        client.execute.side_effect = TimeoutError()
        self.assertRaises(Stalled, confirm)

    def test_shared_session_checks_the_peer_folder_before_receiving_tracks(self):
        book, = results(peer("1.m4b", "2.m4b"))
        flag = self.root / "soulseek.on"
        flag.touch()
        row = Obj(name=FOLDER[:-1], files=[Obj(filename=n, filesize=100) for n in book.files])
        client = Obj(execute=AsyncMock(return_value=[row]))

        async def check():
            server = asyncio.create_task(soulseek_pool.serve(idle_seconds=.2))
            await asyncio.sleep(.05)
            await soulseek_pool.request(book, str)
            row.files.pop()
            with self.assertRaisesRegex(Problem, "changed"):
                await soulseek_pool.request(book, str)
            await asyncio.wait_for(server, 2)

        with patch("soulseek.ENABLED", flag), patch("soulseek_pool.connect", AsyncMock(return_value=client)), \
                patch("soulseek_pool.subprocess.Popen") as spawn:
            asyncio.run(check())
            spawn.assert_not_called()
        self.assertEqual(client.execute.await_count, 2)

    def test_verified_join_and_resume_for_each_format(self):
        for ext in ("mp3", "m4b", "m4a", "aac"):
            with self.subTest(ext=ext):
                folder = self.root / ext
                folder.mkdir()
                listing = peer("part 1."+ext, "part 2."+ext)
                tracks = {}
                for i, item in enumerate(listing.shared_items, 1):
                    path = folder / f"source{i}.{ext}"
                    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={i*330}:duration=2"]
                    meta = None
                    if ext in ("m4a", "m4b"):
                        meta = repair.chapter_metadata(repair.timed_chapters([(0, f"Act {i}"), (1, f"Scene {i}")], 2))
                        cmd += ["-f", "ffmetadata", "-i", "pipe:0", "-map_chapters", "1"]
                        if i == 2:
                            cmd += ["-metadata:s:a:0", "language=spa"]
                        elif ext == "m4a":
                            cmd += ["-metadata:s:a:0", "language=eng"]
                    elif ext == "mp3":
                        cmd += ["-metadata", "language=fra"]
                    fmt = {"mp3": "mp3", "m4b": "ipod", "m4a": "ipod", "aac": "adts"}[ext]
                    subprocess.run([*cmd, "-f", fmt, str(path)], input=meta, check=True)
                    tracks[item.filename] = path.read_bytes()
                    item.filesize = path.stat().st_size
                book, = results(listing)
                self.assertEqual(engine.offer(book, 0)["facts"]["Files"], f"2 {ext.upper()} tracks")
                fetched = []
                async def request(part, progress):
                    if part.parts:
                        self.assertEqual(part, book)
                        return
                    fetched.append(part.path)
                    if len(fetched) == 2:
                        raise Stalled("paused")
                    soulseek.partial_path(part, self.root).write_bytes(tracks[part.path])
                with patch("soulseek_pool.request", request):
                    self.assertRaises(Stalled, audio.download, self.client, book, folder)
                    self.assertFalse((folder / "Orbit.m4b").exists())
                    path, report = audio.download(self.client, book, folder)
                    self.assertEqual(len(fetched), 3)
                self.assertEqual(report["codec"], "aac")
                codes = {"aac": "eng", "mp3": "fra", "m4b": "spa", "m4a": "mul"}
                self.assertEqual(report["stream_language"], codes[ext])
                self.assertAlmostEqual(report["duration"], 4, delta=.2)
                expected = (["Act 1", "Scene 1", "Act 2", "Scene 2"] if ext in ("m4a", "m4b")
                            else ["Chapter 1", "Chapter 2"])
                self.assertEqual([c["title"] for c in report["chapters"]], expected)
                self.assertEqual(repair.nero_titles(path, report["chapters"]), expected)
                saved = sorted(join_audio.original_folder(path, book).glob("*."+ext))
                self.assertEqual([p.read_bytes() for p in saved], list(tracks.values()))
                self.assertRaises(Problem, audio.download, self.client, book, folder)
