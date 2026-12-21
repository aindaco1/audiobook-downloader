import asyncio
from contextlib import asynccontextmanager, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, Mock, patch

import audio
import cli
import finder
import golden
import soulseek
import tui
from net import Client, GOLDEN, MEDIA, Problem
from select_books import Book

POST = GOLDEN + "/carl-hiaasen-razor-girl-audio-book/"
URL = MEDIA + "/wp-content/uploads/GOLN/Razor%20Girl/"
NAME = r"@@demo\Books\Carl Hiaasen - 2004 Skinny Dip.m4b"


def file(path=NAME, size=145000):
    return Obj(filename=path, filesize=size, attributes=[Obj(key=0, value=96)])


def public_peer():
    return Obj(username="test peer", shared_items=[file()], locked_results=[file("Private.m4b")],
               has_free_slots=True, queue_size=0)


class Providers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.object(audio.library, "DESKTOP", self.root))
        self.client = Client(self.root)
        flag = patch.object(soulseek, "ENABLED", self.root / "soulseek.on")
        flag.start()
        self.addCleanup(flag.stop)

    def test_golden_avoids_ads_and_unrelated_matches(self):
        html = f"""<article><h2 class="title-post"><a href="{POST}">Carl Hiaasen – Razor Girl Audiobook</a></h2>
            <a href="https://example.com/ads">Download and Keep Forever</a></article>
            <article><h2 class="title-post"><a href="{GOLDEN}/other/">Someone – Other</a></h2></article>"""
        detail = ('<article><div class="post-single"><a href="https://example.com/1.mp3">Advertisement</a>'
                  + ''.join(f'<audio><source src="{URL}{i:02d}.mp3?_={i}"></audio>' for i in (1,2))
                  + '</div></article>')
        with patch.object(self.client, "read", side_effect=[html, detail]):
            groups, _, _ = finder.find(self.client, author="Hiaasen", source="golden")
            book, = groups[0]
            self.assertEqual((book.title, book.golden, book.parts), ("Razor Girl", POST, 2))
            self.assertEqual(len(groups), 1)
            self.assertEqual(golden.tracks(self.client, book)[1], URL + "02.mp3?_=2")

    def test_join_finds_a_book_by_author_and_title(self):
        book = Book("Cat's Cradle", "Kurt Vonnegut", parts=127)
        self.assertEqual(tui.route(book), "Join")
        path = self.root / "Audiobooks" / "Kurt Vonnegut" / "Cat's Cradle.m4b"
        path.parent.mkdir(parents=True)
        path.touch()
        self.assertEqual(tui.route(book), "Saved")
        self.assertEqual(audio.destination(book), path)
        other = Book(book.title, "Another Author", parts=12)
        self.assertEqual(tui.route(other), "Join")
        self.assertEqual(audio.destination(Book(book.title, book.author, soul="peer")), path)
        self.assertEqual(audio.destination(Book(book.title, book.author, golden=POST)), path)

    def test_clean_names_keep_subtitles_and_strip_labels(self):
        root = self.root / "Audiobooks"
        for title in ("The Algebraist (Peter Kenny)", "The Algebraist [Booktrack Edition]",
                      "The Algebraist (Unabridged)", "The Algebraist (128 kbps).m4b"):
            book = Book(title, "Iain M Banks", narrator="Peter Kenny")
            self.assertEqual(audio.destination(book), root / "Iain M. Banks" / "The Algebraist.m4b")
        book = Book("A Title – Full Subtitle (A Memoir)", "Vonnegut, Kurt")
        self.assertEqual(audio.destination(book), root / "Kurt Vonnegut" / (book.title + ".m4b"))
        self.assertEqual(audio.destination(book, self.root), self.root / (book.title + ".m4b"))

    def test_narration_credits_are_not_part_of_the_title(self):
        from select_books import work_key
        title, author = "The Sirens of Titan", "Kurt Vonnegut"
        expected = Book(title, author)
        for suffix in (" (read by Jay Snyder)", " [NARRATED BY: Jay Snyder] [128 kbps]",
                       " - Performed by Jay Snyder", " (narrator: Jay Snyder).m4b",
                       " (leído por Jay Snyder)", " [Narrada por Ana López]", " read by Jay Snyder"):
            book = Book(title + suffix, author)
            with self.subTest(suffix=suffix):
                self.assertEqual(audio.destination(book), audio.destination(expected))
                self.assertEqual(work_key(book), work_key(expected))
                self.assertEqual(audio.destination(book, self.root).name, title + ".m4b")
        book = Book("A Novel – A Subtitle (A Memoir) – Read by Two Voices", author)
        self.assertEqual(audio.destination(book).name, "A Novel – A Subtitle (A Memoir).m4b")
        self.assertEqual(audio.destination(Book("The Reader (A Memoir)", author)).name,
                         "The Reader (A Memoir).m4b")

    def test_unsafe_names_cannot_escape_or_follow_author_links(self):
        root = self.root / "Audiobooks"
        self.assertTrue(audio.destination(Book("../Title", "../Author")).resolve().is_relative_to(root.resolve()))
        root.mkdir()
        (root / "Author").symlink_to(self.root)
        self.assertRaises(Problem, audio.library.prepare, root / "Author")

    def test_unknown_author_uses_file_metadata(self):
        path = audio.destination(Book("Orbit", inferred=True), metadata={"author": "Zoë Quinn"})
        self.assertEqual(path, self.root / "Audiobooks" / "Zoë Quinn" / "Orbit.m4b")

    def test_golden_rejects_unsafe_or_missing_tracks(self):
        for value in ("http://example.com/01.mp3", URL+"%2e%2e/01.mp3", URL+"01.mp3?next=redirect",
                      URL+"01.mp3.exe", MEDIA+".example.com/wp-content/uploads/01.mp3"):
            self.assertRaises(Problem, golden.media_path, value, ".mp3")
        with patch.object(self.client, "cached", return_value=[URL+"01.mp3",URL+"03.mp3"]):
            self.assertRaises(Problem, golden.tracks, self.client, Book("Test", golden=POST))

    def test_soulseek_only_public_single_files(self):
        peer = public_peer()
        book = soulseek.parse(peer, file(), "Hiaasen", "Skinny Dip")
        self.assertEqual((book.title, book.author, book.kbps), ("Skinny Dip", "Carl Hiaasen", 96))
        other = soulseek.parse(peer, file(r"Books\+Iain M. Banks audiobooks\1994 - Feersum Endjinn.m4b"),
                               "", "Feersum Endjinn")
        self.assertEqual(audio.destination(other).parts[-2:], ("Iain M. Banks", "Feersum Endjinn.m4b"))
        self.assertEqual(tui.route(book), "Soulseek")
        self.assertIn("Free slot", soulseek.availability(book))
        self.assertIn("test%20peer", soulseek.link(book))
        for name in ["abc.exe", "Book.m4b.zip", "../Book.m4b", "Book CD 01.m4b", "Book 1 of 2.m4b",
                     "Book Part 1.m4b", "Book\x1b.m4b"]:
            self.assertIsNone(soulseek.parse(peer, file(name), "", ""))
        self.assertIsNone(soulseek.parse(peer, file(), "", "Other Book"))
        peer.shared_items = []
        fake = Obj(searches=Obj(search=AsyncMock(return_value=Obj(results=[peer]))))
        @asynccontextmanager
        async def session():
            yield fake
        with patch("soulseek.session", session):
            self.assertEqual(asyncio.run(soulseek.collect("Hiaasen", "", seconds=0)), [])

    def test_default_cli_includes_peer_alongside_direct_without_duplicate_search(self):
        peer = soulseek.parse(public_peer(), file(), "", "Skinny Dip")
        direct = Book("Skinny Dip", "Carl Hiaasen", direct="https://example.com/audio", files=["a.m4b"])
        soulseek.ENABLED.touch()
        out = io.StringIO()
        with patch("sys.argv", ["m4b","find","--title","Skinny Dip","--json"]), \
             patch("cli.Client", return_value=self.client), patch("shelf.library", return_value=[direct]), \
             patch("bay.search", return_value=([],False)), patch("golden.search", return_value=[]), \
             patch("soulseek.collect", new=AsyncMock(return_value=[peer])) as collect, redirect_stdout(out):
            cli.main()
            finder.find(self.client, title="Skinny Dip", show_all=True, source="all")
            collect.assert_awaited_once()
        groups = json.loads(out.getvalue())["books"]
        self.assertEqual(len(groups), 1)
        self.assertEqual([b["soul"] for b in groups[0]], ["", peer.soul])
        self.assertEqual(finder.lookup(self.client, peer.release), peer)
        self.assertNotIn("password", out.getvalue())

    def test_disable_and_failure_leave_others_available(self):
        book = Book("Skinny Dip", "Carl Hiaasen", parts=82)
        with patch("shelf.library", return_value=[book]), patch("bay.search", return_value=([],False)), \
             patch("golden.search", side_effect=Problem("offline")), \
             patch("soulseek.collect", side_effect=Problem("busy")) as collect:
            for active in (False, True):
                if active:
                    soulseek.ENABLED.touch()
                groups, _, _ = finder.find(self.client, title=book.title, source="all")
                self.assertEqual(groups, [[book]])
                self.assertEqual(collect.await_count, int(active))
        self.assertIn("Soulseek: busy", self.client.warnings)
        self.assertIn("Golden Audiobooks: offline", self.client.warnings)

    def test_soulseek_isolation(self):
        async def check():
            client = soulseek.make_client(self.root, dict(username="demo", password="local-test"))
            self.assertFalse(client.settings.network.upnp.enabled)
            self.assertFalse(any(client.network.listening_connections))
            self.assertFalse(client.settings.shares.directories)
            self.assertFalse(client.settings.shares.scan_on_start)
        asyncio.run(check())

    def test_peer_size_change_prevents_publication(self):
        fake = Obj(transfers=Obj(download=AsyncMock(return_value=Obj(
            bytes_transferred=0, filesize=90000, state=Obj(VALUE=Obj(name="COMPLETE"), queue=AsyncMock())))))
        book = soulseek.parse(public_peer(), file(), "", "Skinny Dip")
        with self.assertRaisesRegex(Problem,"size"):
            asyncio.run(soulseek.receive(fake, book, self.root/"stage.m4b", Mock()))
        self.assertFalse(list(self.root.glob("*.m4b")))

    def test_soulseek_is_staged_before_publication(self):
        book = soulseek.parse(public_peer(), file(), "", "Skinny Dip")
        def fake_download(book, path, progress, directory):
            path.write_bytes(b"not audio")
        with patch("soulseek.download", fake_download):
            self.assertRaises(Problem, audio.download, self.client, book, self.root)
        self.assertFalse(audio.destination(book, self.root).exists())

    def test_soulseek_resume_is_scoped_to_one_peer_path_and_size(self):
        book = soulseek.parse(public_peer(), file(size=6), "", "Skinny Dip")
        target = self.root / "verified"
        partial = soulseek.partial_path(book, self.root)
        @asynccontextmanager
        async def session(folder):
            yield None
        async def fetch(client, item, path, progress):
            if not path.stat().st_size:
                path.write_bytes(b"abc")
                raise Problem("Interrupted")
            self.assertEqual(path.read_bytes(), b"abc")
            with path.open("ab") as stream:
                stream.write(b"def")
        with patch("soulseek.session", session), patch("soulseek.receive", fetch):
            self.assertRaises(Problem, soulseek.download, book, target, Mock(), self.root)
            self.assertFalse(target.exists())
            self.assertEqual(partial.read_bytes(), b"abc")
            for field, change in (("soul", "other"), ("size", 12), ("path", "Another.m4b")):
                with patch.object(book, field, change):
                    self.assertNotEqual(soulseek.partial_path(book, self.root), partial)
            soulseek.download(book, target, Mock(), self.root)
            self.assertEqual(target.read_bytes(), b"abcdef")
            self.assertFalse(partial.exists())

    def test_partial_transfer_requeues_after_disconnect(self):
        book = soulseek.parse(public_peer(), file(size=6), "", "Skinny Dip")
        path = self.root / "stage"
        item = Obj(bytes_transferred=0, filesize=6, state=Obj(VALUE=Obj(name="PAUSED")))
        async def queue():
            with path.open("ab") as stream:
                stream.write(b"abc" if not item.bytes_transferred else b"def")
            item.bytes_transferred += 3
            item.state.VALUE.name = "COMPLETE" if item.bytes_transferred == 6 else "FAILED"
        item.state.queue = AsyncMock(side_effect=queue)
        client = Obj(transfers=Obj(download=AsyncMock(return_value=item)))
        with patch("soulseek.asyncio.sleep", new=AsyncMock()):
            asyncio.run(soulseek.receive(client, book, path, Mock()))
        self.assertEqual(item.state.queue.await_count, 2)
        self.assertEqual(path.read_bytes(), b"abcdef")
