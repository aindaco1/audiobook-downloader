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
from select_books import Book, edition_title, work_key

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
        with patch.object(self.client, "read", side_effect=[html, detail]), \
                patch.object(self.client, "request", side_effect=Problem("No HEAD support")):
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
        name = "A Title - Full Subtitle (A Memoir).m4b"
        self.assertEqual(audio.destination(book), root / "Kurt Vonnegut" / name)
        self.assertEqual(audio.destination(book, self.root), self.root / name)

    def test_series_positions_are_not_part_of_the_title(self):
        from fallback import titles
        author, title = "Frank Herbert", "Heretics of Dune"
        plain = Book(title, author)
        for prefix in ("05 ", "05 - ", "05. ", "[05] ", "Frank Herbert - 05 ",
                       "8 - ", "12 – ", "Frank Herbert - 8 — "):
            book = Book(prefix + title + " (read by Someone)", author)
            with self.subTest(prefix=prefix):
                self.assertEqual(audio.destination(book), audio.destination(plain))
                self.assertEqual(work_key(book), work_key(plain))
                self.assertEqual(titles(book), [title])
        parsed = soulseek.parse(public_peer(), file(r"Books\05 Heretics of Dune.m4b"), "", title)
        self.assertEqual(parsed.title, title)
        self.assertEqual(parsed.path, r"Books\05 Heretics of Dune.m4b")
        self.assertEqual(audio.destination(parsed, metadata={"author":author}), audio.destination(plain))
        remote = r"Books\Frank Herbert - 8 - Heretics of Dune.m4b"
        book = soulseek.parse(public_peer(), file(remote), author, title)
        self.assertEqual((book.author, book.title, book.path), (author, title, remote))
        for name in ("1984", "2001: A Space Odyssey", "12 Angry Men", "007 James Bond", "1Q84",
                     "8½ Weeks", "8-Bit Stories", "007 - James Bond", "11-22-63",
                     "20,000 Leagues Under the Sea", "05", "05:30", "2001 A Space Odyssey"):
            self.assertEqual(edition_title(Book(name)), name)
            self.assertEqual(soulseek.parse(public_peer(), file(name+".m4b"), "", name).title, name)

    def test_numeric_title_repeated_in_soulseek_folder_is_not_part_of_the_author(self):
        from dataclasses import asdict
        import fallback
        peer = public_peer()
        path = r"Books\Ann_Li_2049\1990 - 2049.m4b"
        book = soulseek.parse(peer, file(path), "Ann Li", "2049")
        self.assertEqual((book.author, book.title, book.path), ("Ann Li", "2049", path))
        saved = Book(**{**asdict(book), "author": "Ann Li 2049"})
        self.assertEqual(saved, book)
        self.assertEqual(audio.destination(saved).parts[-2:], ("Ann Li", "2049.m4b"))
        info = dict(metadata=dict(title="2049", author="Ann Li", language="eng"), chapters=[{}, {}], warnings=[])
        fallback.verify(saved, None, info)
        for field, value in (("author", "Other Writer"), ("title", "2048")):
            with self.assertRaises(fallback.Mismatch):
                fallback.verify(saved, None, dict(info, metadata={**info["metadata"], field: value}))
        for change in (dict(inferred=False), dict(path=r"Books\Ann Li 2049\Elsewhere.m4b"),
                       dict(path=r"Books\Ann Li 1990\2049.m4b"), dict(title="204")):
            self.assertEqual(Book(**{**asdict(book), "author": "Ann Li 2049", **change}).author, "Ann Li 2049")

    def test_technical_suffix_requires_the_whole_audio_profile(self):
        import repair
        suffix = " B012345678 LC 64 22050 Stereo"
        path = "Orbit!" + suffix
        self.assertEqual(edition_title(Book(path)), "Orbit!")
        raw = {"©nam": ["Orbit!: A Space Story (Unabridged)"], "©ART": ["Ann Li"]}
        tags = repair.normalize(raw, title=path, author="Ann Li")
        self.assertEqual(tags["©nam"], ["Orbit!: A Space Story"])
        numbered = {"©nam": ["09 - Where In The World?"]}
        self.assertEqual(repair.normalize(numbered, title="Where in the World")["©nam"], ["Where in the World?"])
        for fragment in (" B012345678", " LC 64 22050 Stereo", suffix + " Edition"):
            self.assertEqual(edition_title(Book("Orbit" + fragment)), "Orbit" + fragment)
        fresh = soulseek.parse(public_peer(), file("Ann Li\\" + path + ".m4b"), "Ann Li", "Orbit")
        clean = self.root/"Orbit!.m4b"
        self.assertEqual(audio.destination(fresh, self.root), clean)
        legacy = self.root/(path+".m4b")
        legacy.touch()
        self.assertEqual(audio.destination(fresh, self.root), legacy)
        self.assertEqual(audio.destination(Book("Orbit!", "Ann Li"), self.root), clean)
        legacy.unlink()
        legacy.symlink_to(clean)
        clean.touch()
        self.assertEqual(audio.destination(fresh, self.root), clean)

    def test_underscored_soulseek_paths_keep_transfer_identity(self):
        peer = public_peer()
        for stem in ("Ann_Li__-_On_the_Road", "Ann_Li_-_8_-_On_the_Road",
                     "On_the_Road_-_Ann_Li", "On_the_Road_by_Ann_Li"):
            path = "Books\\" + stem + ".m4b"
            for author, title in (("Li", ""), ("", "On the Road")):
                with self.subTest(stem=stem, author=author):
                    book = soulseek.parse(peer, file(path), author, title)
                    self.assertEqual((book.author, book.title), ("Ann Li", "On the Road"))
                    self.assertEqual((book.path, book.files), (path, [stem + ".m4b"]))
                    self.assertEqual(book.release, soulseek.selection_id(peer.username, path, book.size))
                    self.assertEqual(audio.destination(book).parts[-2:], ("Ann Li", "On the Road.m4b"))
        bad = "Ann_Li__-_On_the_Road"
        for saved in (Book(bad, bad, inferred=True, soul="peer"), Book(bad, bad, inferred=True)):
            dest = audio.destination(saved, metadata={"author": "Ann Li"})
            self.assertEqual(dest.parts[-2:], ("Ann Li", "On the Road.m4b"))
        self.assertIsNone(soulseek.parse(peer, file(bad+"_Part_1.m4b"), "Ann Li", ""))
        book = soulseek.parse(peer, file(r"Ann_Li\8-Bit_Stories.m4b"), "Ann Li", "")
        self.assertEqual((book.author, book.title), ("Ann Li", "8-Bit Stories"))

    def test_release_suffix_is_removed_before_matching_and_naming(self):
        title = "The Edge of the World"
        plain = Book(title, "Ann Li")
        for suffix in (" (Baker) 64k 06.20.10 {175mb}", " 128 kbps 01-02-2020 {1.5 GB}"):
            path = "Ann Li\\" + title + suffix + ".m4b"
            parsed = soulseek.parse(public_peer(), file(path), "Ann Li", title)
            self.assertEqual((parsed.title, parsed.path, parsed.narrator), (title, path, ""))
            saved = Book(title + suffix, "Ann Li")
            self.assertEqual(work_key(saved), work_key(plain))
            self.assertEqual(audio.destination(saved), audio.destination(plain))
            memoir = Book(title + " (A Memoir)" + suffix)
            self.assertEqual(edition_title(memoir), title + " (A Memoir)")
        for suffix in (" (Baker)", " 64k", " 06.20.10", " {175mb}", " (Baker) 64k 06.20.10"):
            self.assertEqual(edition_title(Book(title + suffix)), title + suffix)

    def test_narration_credits_are_not_part_of_the_title(self):
        from select_books import work_key
        title, author = "The Sirens of Titan", "Kurt Vonnegut"
        expected = Book(title, author)
        for suffix in (" (read by Jay Snyder)", " [NARRATED BY: Jay Snyder] [128 kbps]",
                       " - Performed by Jay Snyder", " (narrator: Jay Snyder).m4b",
                       " (Novel)", " [A NOVEL] (Unabridged)",
                       " (leído por Jay Snyder)", " [Narrada por Ana López]", " read by Jay Snyder"):
            book = Book(title + suffix, author)
            with self.subTest(suffix=suffix):
                self.assertEqual(audio.destination(book), audio.destination(expected))
                self.assertEqual(work_key(book), work_key(expected))
                self.assertEqual(audio.destination(book, self.root).name, title + ".m4b")
        book = Book("A Novel – A Subtitle (A Memoir) – Read by Two Voices", author)
        self.assertEqual(audio.destination(book).name, "A Novel - A Subtitle (A Memoir).m4b")
        self.assertEqual(audio.destination(Book("The Reader (A Memoir)", author)).name,
                         "The Reader (A Memoir).m4b")
        for title in ("A Novel", "The Novel", "Orbit (A Graphic Novel)", "Novel (Part Two)"):
            self.assertEqual(audio.destination(Book(title, author)).name, title + ".m4b")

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

    def test_soulseek_byline_is_not_the_author_or_the_title(self):
        for author, title in [("Ann Li", ""), ("Li", "Orbit"), ("", "Orbit")]:
            book = soulseek.parse(public_peer(), file("Orbit by Ann Li.m4b"), author, title)
            self.assertEqual((book.title, book.author), ("Orbit", "Ann Li"))
            self.assertEqual(audio.destination(book).parts[-2:], ("Ann Li", "Orbit.m4b"))
        book = soulseek.parse(public_peer(), file("Death by Black Hole.m4b"), "", "Death by Black Hole")
        self.assertEqual(book.title, "Death by Black Hole")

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
             patch("archive_org.search", return_value=([], False)), \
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
        with patch("shelf.library", return_value=[book]), patch("archive_org.search", return_value=([], False)), \
             patch("bay.search", return_value=([],False)), \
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
            bytes_transferred=0, filesize=90000, is_finalized=lambda: True, state=Obj(VALUE=Obj(name="COMPLETE"), queue=AsyncMock())))))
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
        item.is_finalized = lambda: item.state.VALUE.name in ("FAILED", "COMPLETE")
        item.state.queue = AsyncMock(side_effect=queue)
        client = Obj(transfers=Obj(download=AsyncMock(return_value=item)))
        with patch("soulseek.asyncio.sleep", new=AsyncMock()):
            asyncio.run(soulseek.receive(client, book, path, Mock()))
        self.assertEqual(item.state.queue.await_count, 2)
        self.assertEqual(path.read_bytes(), b"abcdef")

    def test_requeued_completed_transfer_keeps_the_private_target(self):
        from aioslsk.transfer.model import Transfer, TransferDirection
        from aioslsk.transfer.state import CompleteState
        book = soulseek.parse(public_peer(), file(size=6), "", "Skinny Dip")
        path = self.root / "stage"
        path.write_bytes(b"abc")
        item = Transfer(book.soul, book.path, TransferDirection.DOWNLOAD)
        item.state = CompleteState(item)
        item.local_path = "stale"

        async def write_remaining(delay):
            self.assertEqual(item.local_path, str(path.resolve()))
            with path.open("ab") as stream:
                stream.write(b"def")
            item.state = CompleteState(item)

        with patch("soulseek.asyncio.sleep", write_remaining):
            asyncio.run(soulseek.watch(item, book, path, Mock(), 3))
        self.assertEqual(path.read_bytes(), b"abcdef")

    def test_only_a_moving_download_from_the_same_peer_extends_a_fresh_queue_wait(self):
        from progress import PeerWait
        book = Book("One", soul="peer", path="one.m4b", size=6)
        path = self.root / "stage"
        for peer, delta, partial, extended in (("peer", 1, 0, True), ("other", 1, 0, False),
                                                ("peer", 0, 0, False), ("peer", 1, 2, False)):
            sibling = Obj(username=peer, remote_path="two.m4b", bytes_transferred=1)
            transfers = Obj(get_downloading=lambda: [sibling])
            item = Obj(state=Obj(VALUE=Obj(name="QUEUED"), queue=AsyncMock()), bytes_transferred=partial,
                       is_finalized=lambda: False, filesize=6, get_speed=lambda: 0)
            seen = []
            async def tick(delay):
                if len(seen) == 1:
                    sibling.bytes_transferred += delta
            with patch("soulseek.time") as clock, patch("soulseek.asyncio.sleep", tick):
                clock.monotonic.side_effect = [0, 0, 119, 120, 239]
                with self.assertRaisesRegex(soulseek.Stalled, "two minutes"):
                    asyncio.run(soulseek.watch(item, book, path, seen.append, partial, transfers))
            self.assertEqual(len(seen), 3 if extended else 2)
            if extended:
                self.assertEqual(seen[-1], PeerWait(120, busy=True))
                self.assertIn("another book", str(seen[-1]))

    def test_only_fresh_queue_replies_keep_a_waiting_track_alive(self):
        from aioslsk.exceptions import RequestPlaceFailedError
        from progress import PeerWait
        book = Book("One", soul="peer", path="one.mp3", size=6)
        item = Obj(state=Obj(VALUE=Obj(name="QUEUED"), queue=AsyncMock()), bytes_transferred=0,
                   remotely_queued=True, place_in_queue=42, is_finalized=lambda: False, filesize=6)
        clock = [0]
        seen = []
        replies = [8, 8, 7, RequestPlaceFailedError(), 0]
        transfers = Obj(get_downloading=lambda: [], request_place_in_queue=AsyncMock(side_effect=replies))

        async def tick(delay):
            clock[0] += 5

        with patch("soulseek.time") as timer, patch("soulseek.asyncio.sleep", tick):
            timer.monotonic.side_effect = lambda: clock[0]
            with self.assertRaisesRegex(soulseek.Stalled, "two minutes"):
                asyncio.run(soulseek.watch(item, book, self.root / "stage", seen.append, 0, transfers))
        self.assertEqual(clock[0], 95 + 120)
        self.assertEqual(transfers.request_place_in_queue.await_count, len(replies))
        self.assertEqual(seen[1], PeerWait(5, position=8))
        self.assertEqual(seen[24], PeerWait(120, position=7))
        self.assertIn("queue position 7", str(seen[24]))
        self.assertIsNone(seen[-1].position)

    def test_queue_check_stops_when_audio_starts(self):
        book = Book("One", soul="peer", path="one.m4b", size=6)
        item = Obj(state=Obj(VALUE=Obj(name="QUEUED"), queue=AsyncMock()), bytes_transferred=0,
                   remotely_queued=True, is_finalized=lambda: False, filesize=6, get_speed=lambda: 0)

        async def check(transfer):
            transfer.state.VALUE.name = "DOWNLOADING"
            transfer.bytes_transferred = 3
            return 1

        transfers = Obj(get_downloading=lambda: [], request_place_in_queue=AsyncMock(side_effect=check))
        seen = []
        with patch("soulseek.time") as timer, patch("soulseek.asyncio.sleep", AsyncMock()):
            timer.monotonic.side_effect = [0, 5, 6, 6, 126]
            with self.assertRaises(soulseek.Stalled):
                asyncio.run(soulseek.watch(item, book, self.root / "stage", seen.append, 0, transfers))
        self.assertEqual([event.fraction for event in seen], [.5])
        transfers.request_place_in_queue.assert_awaited_once_with(item)

    def test_concurrent_downloads_share_login_and_pause_independently(self):
        import soulseek_pool
        self.enterContext(patch("preferences.settings", return_value={
            "sharing": False, "download": str(audio.library.preferences.DEFAULT)}))
        from progress import PeerWait, Transfer
        soulseek.ENABLED.touch()
        first = Book("One", soul="peer", path="one.m4b", size=6)
        second = Book("Two", soul="peer", path="two.m4b", size=6)
        for book in [first, second]:
            soulseek.partial_path(book, self.root).touch()
        both = []
        paused = asyncio.Event()
        release = asyncio.Event()
        client = Obj(start=AsyncMock(), stop=AsyncMock(), login=AsyncMock(), execute=AsyncMock(), session=Mock())

        async def receive(instance, book, partial, progress):
            self.assertIs(instance, client)
            self.assertEqual(partial, soulseek.partial_path(book, self.root))
            both.append(book.path)
            if book.path == first.path:
                try:
                    progress(PeerWait(18, position=4))
                    await asyncio.Event().wait()
                finally:
                    paused.set()
            else:
                progress(Transfer(3, 6, 3, 1, 0))
                await release.wait()
                partial.write_bytes(b"second")

        async def check():
            server = asyncio.create_task(soulseek_pool.serve(idle_seconds=.4))
            await asyncio.sleep(.05)
            seen = [[], []]
            a = asyncio.create_task(soulseek_pool.request(first, seen[0].append))
            b = asyncio.create_task(soulseek_pool.request(second, seen[1].append))
            for _ in range(100):
                if len(both) == 2 and all(len(events) >= 2 for events in seen):
                    break
                await asyncio.sleep(.01)
            self.assertEqual(set(both), {"one.m4b", "two.m4b"})
            self.assertEqual(seen[0][-1], PeerWait(18, position=4))
            self.assertEqual(seen[1][-1].fraction, .5)
            with self.assertRaisesRegex(Problem, "already downloading"):
                await soulseek_pool.request(second, Mock())
            self.assertEqual(await soulseek.collect("Writer", "Book"), [])
            a.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await a
            await asyncio.wait_for(paused.wait(), 1)
            self.assertFalse(b.done())
            client.stop.assert_not_called()
            release.set()
            await asyncio.wait_for(b, 1)
            await asyncio.wait_for(server, 2)
            client.login.assert_awaited_once()
            client.stop.assert_awaited_once()
            self.assertFalse(soulseek_pool.socket_path().exists())
        with patch("soulseek.make_client", return_value=client), patch("soulseek.credentials"), \
             patch("soulseek.search", new_callable=AsyncMock, return_value=[]), \
             patch("soulseek.receive", receive), patch("soulseek_pool.subprocess.Popen") as spawn:
            asyncio.run(check())
            spawn.assert_not_called()

    def test_shared_writer_is_paused_on_disconnect(self):
        item = Obj(bytes_transferred=0, filesize=6, state=Obj(VALUE=Obj(name="QUEUED"),
                   queue=AsyncMock(), pause=AsyncMock()), is_finalized=lambda: False)
        client = Obj(transfers=Obj(download=AsyncMock(return_value=item), get_downloading=lambda: []))
        def stop(_):
            raise asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(soulseek.receive(client, Book("One", soul="user", path="one.m4b", size=6),
                                         self.root / "file", stop))
        item.state.pause.assert_awaited_once()
