"""The release must work without a shortlist, login, or access to real home folders."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, Mock, patch

import requests
import audio
import engine
import library
import network
import preferences
import soulseek
from net import Problem
from select_books import Book


class Integration(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(preferences, "HOME", self.home))
        self.enterContext(patch.object(preferences, "CACHE", self.home / "Cache"))
        self.enterContext(patch.object(soulseek, "ENABLED", self.home / "on"))

    def test_defaults(self):
        state = engine.run({"action":"settings"})
        self.assertFalse(state["enabled"])
        settings = state["settings"]
        self.assertEqual(settings["download"], str(Path.home() / "Desktop/Audiobooks"))
        self.assertEqual(settings["download"], settings["share"])
        self.assertFalse(settings["originals"])
        self.assertTrue(settings["trashOriginals"])
        self.assertTrue(settings["trimSilence"])
        self.assertTrue(settings["sharing"] and settings["hide"] and settings["auto"])
        self.assertFalse(settings["expanded"])
        self.assertFalse(settings["stayConnected"])

    def test_search_checks_skip_metadata_and_never_log_in(self):
        with patch("network.check_http", return_value=("Reachable", "")) as http, \
             patch("soulseek.session") as login, patch("socket.create_connection") as connect:
            request = dict(action="network", searchOnly=True)
            rows = engine.run(request)["network"]
            self.assertEqual([row["source"] for row in rows], ["shelf", "bay", "golden", "archive", "soulseek"])
            self.assertEqual(rows[-1]["state"], "Off")
            self.assertEqual(http.call_count, 4)
            connect.assert_not_called()
            soulseek.ENABLED.touch()
            connect.side_effect = TimeoutError
            self.assertEqual(engine.run(request)["network"][-1]["state"], "Timed out")
            login.assert_not_called()
            self.assertIsNone(network.probe("Open Library").get("source"))

    def test_search_combines_selected_sources_into_one_ticket(self):
        (self.home / "settings.json").write_text(json.dumps(dict(download=str(self.home))))
        books = [Book(f"Orbit {i}", "A. Writer", release=str(i)*40, magnet=f"magnet:{i}") for i in range(8)]
        request = dict(action="find", field="title", query="Orbit", expanded=False, sources=["bay", "golden"])
        soulseek.ENABLED.touch()
        with patch("engine.progress"), patch("shelf.library") as shelf, patch("soulseek.collect") as peers, \
             patch("golden.search", return_value=[]) as golden, patch("bay.search", return_value=(books, False)) as bay:
            result = engine.run(request)
            shelf.assert_not_called()
            peers.assert_not_called()
            bay.assert_called_once()
            golden.assert_called_once()
        self.assertEqual([row["id"] for row in result["books"]], list(range(8)))
        self.assertFalse(result["more"])
        self.assertEqual(engine.run(dict(action="copy", ticket=result["ticket"], id=7))["link"], "magnet:7")

    def test_empty_invalid_or_disabled_selection_never_widens_search(self):
        request = dict(action="find", field="author", query="Writer", expanded=False)
        with patch("shelf.library") as shelf, patch("bay.search") as bay, \
             patch("golden.search") as golden, patch("soulseek.collect") as peers:
            for sources in ([], ["unknown"], ["soulseek"], ["bay", "saved"], "all", None):
                with self.subTest(sources=sources), self.assertRaises(Problem):
                    engine.run(dict(request, sources=sources))
            for provider in (shelf, bay, golden, peers):
                provider.assert_not_called()

    def test_search_reports_lost_networks_but_not_empty_results(self):
        request = dict(action="find", field="title", query="Orbit", expanded=False, sources=["golden", "bay"])
        with patch("engine.progress"), patch("net.Client.read", side_effect=[Problem("Offline"), '<form id="searchform"></form>']):
            result = engine.run(request)
        self.assertEqual(result["unavailable"], {"golden": "Offline"})
        self.assertEqual(result["books"], [])
        self.assertIn("Golden Audiobooks: Offline", result["warnings"])

    def test_folders_are_independent(self):
        settings = preferences.settings()
        settings.update(download=str(self.home / "books"), share=str(self.home / "audio"))
        (self.home / "settings.json").write_text(json.dumps(settings))
        book = Book("Long Title: Part One", "A. Writer")
        self.assertEqual(library.destination(book), self.home / "books/A. Writer/Long Title - Part One.m4b")
        self.assertEqual(library.staging(), self.home / "books")
        self.assertEqual(preferences.settings()["share"], str(self.home / "audio"))
        (self.home / "settings.json").write_text("{")
        self.assertFalse(preferences.settings()["sharing"])
        self.assertFalse(preferences.settings()["stayConnected"])
        self.assertFalse(preferences.settings()["trashOriginals"])

    def test_subtitle_filename_keeps_display_title_and_recognizes_legacy_copy(self):
        self.enterContext(patch.object(library, "root", return_value=self.home / "books"))
        book = Book("Orbit: The Return Of The Moon", "Ann Li")
        path = library.destination(book)
        self.assertEqual(path.name, "Orbit - The Return of the Moon.m4b")
        self.assertEqual(engine.offer(book, 0)["title"], "Orbit: The Return of the Moon")
        path.parent.mkdir(parents=True, exist_ok=True)
        legacy = path.with_name("Orbit – The Return of the Moon.m4b")
        legacy.touch()
        self.assertEqual(library.destination(book), legacy)
        self.assertEqual(engine.offer(book, 0)["route"], "Saved")

    def test_cleanup_requires_every_field_and_unchanged_originals(self):
        path = self.home / "input.m4b"
        path.touch()
        opts = self.home / "settings.json"
        opts.write_text(json.dumps(dict(repair=True)))
        self.assertTrue(preferences.settings()["trashOriginals"])
        metadata = dict(title="Orbit", album="Orbit", author="Jo", publisher="Press", narrator="Lee",
                        date="1981", published=True, comment="A description.", cover=True, language="eng")
        report = dict(metadata=metadata, chapters=[dict(title="Arrival")], warnings=[])
        with patch("send2trash.send2trash") as trash:
            for key in metadata:
                incomplete = dict(metadata)
                del incomplete[key]
                self.assertFalse(library.finish_originals(path, dict(report, metadata=incomplete), lambda: True))
            for values in (dict(warnings=["Source damage"]), dict(chapters=[]),
                           dict(metadata=dict(metadata, author="Unknown Author"))):
                self.assertFalse(library.finish_originals(path, dict(report, **values), lambda: True))
            self.assertFalse(library.finish_originals(path, report, lambda: False))
            for value in (False, "false", 1):
                opts.write_text(json.dumps(dict(trashOriginals=value)))
                self.assertFalse(library.finish_originals(path, report, lambda: True))
            trash.assert_not_called()
            opts.unlink()
            trash.side_effect = OSError
            self.assertFalse(library.finish_originals(path, report, lambda: True))
            self.assertTrue(path.exists())
            self.assertIn("unavailable", report["originals"])

    def test_custom_originals_stay_private_and_separate(self):
        path = self.home / "settings.json"
        books, shared, archive = (self.home / name for name in ("books", "shared", "archive"))
        settings = dict(download=str(books), share=str(shared), sharing=True)
        def choose(folder):
            path.write_text(json.dumps(dict(settings, originals=str(folder))))
        book = books / "Jo/Orbit.m4b"
        for folder in (books, shared / "sub", self.home):
            folder.mkdir(parents=True, exist_ok=True)
            choose(folder)
            self.assertRaises(Problem, library.originals, book)
        choose(archive)
        self.assertRaises(Problem, library.originals, book)
        archive.symlink_to(books)
        self.assertRaises(Problem, library.originals, book)
        archive.unlink()
        archive.mkdir()
        self.assertEqual(library.originals(book), archive / "Jo")
        self.assertEqual(library.originals(self.home / "standalone.m4b"), archive)
        (archive / "existing.m4b").touch()
        with patch("audio.inspect") as check:
            self.assertFalse(soulseek.completed(archive))
            check.assert_not_called()
        library.prepare_originals(library.originals(book))
        (archive / "Jo/Orbit.m4b").touch()
        choose("relative")
        self.assertEqual(library.originals(book), self.home / "M4B Originals/Jo")
        with patch("audio.inspect") as check:
            for root in (self.home, archive, archive / "Jo"):
                self.assertFalse(soulseek.completed(root))
            check.assert_not_called()

    def test_no_sharing_of_unverified_or_transient_files(self):
        root = self.home / "library"
        for name in ("Book.m4b", "Notes.txt", "record.mp3", "book.part.m4b", ".secret.m4b",
                     ".partial/item.m4b", "M4B Originals/copy.m4b", "Author/Invalid.m4b"):
            path = root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(b"fixture")
        (root / "linked.m4b").symlink_to(root / "Book.m4b")
        (root / "other").symlink_to(self.home)
        def verify(path):
            if path.name != "Book.m4b":
                raise audio.InvalidAudio("Unreadable")
        with patch.object(audio, "inspect", side_effect=verify) as check:
            self.assertEqual([p.name for p, _ in soulseek.completed(root)], ["Book.m4b"])
            self.assertEqual(check.call_count, 2)
            soulseek.completed(root)
            self.assertEqual(check.call_count, 3)
            self.assertFalse(soulseek.completed(root / "other"))

    def test_share_index_after_start(self):
        root = self.home / "books"
        root.mkdir()
        path = root / "Book.m4b"
        path.touch()
        async def test():
            client = soulseek.make_client(self.home, dict(username="offline", password="offline"))
            await client.start(connect=False)
            try:
                with patch.object(audio, "inspect"):
                    self.assertEqual(soulseek.index_audio(client, root), 1)
                share = next(iter(client.shares.shared_directories))
                item = next(iter(share.items))
                self.assertEqual(Path(item.get_absolute_path()), path)
                path.unlink()
                path.symlink_to(self.home / "private.txt")
                self.assertRaises(FileNotFoundError, item.get_absolute_path)
            finally:
                await client.stop()
        asyncio.run(test())

    def test_share_refresh_lists_and_uploads_only_verified_audio(self):
        from aioslsk.network.connection import PeerConnection
        root = self.home / "share"
        root.mkdir()
        path = root / "Orbit.m4b"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                        "-f", "ipod", str(path)], check=True)
        original = path.read_bytes()
        (root / "private.m4b").write_bytes(b"not audio")
        (root / ".partial.m4b").write_bytes(original)

        async def test():
            # Keep the real share manager, transfer state machine and file reader.
            # The peer writes into memory and no sockets leave this machine.
            client = soulseek.make_client(self.home, dict(username="offline", password="offline"))
            self.assertEqual(soulseek.index_audio(client, root), 1)
            listed, locked = client.shares.create_shares_reply("fixture")
            self.assertEqual([f.filename for d in listed for f in d.files], [path.name])
            self.assertFalse(locked)
            item, = client.shares.query("Orbit")[0]
            transfer = await client.transfers._add_upload("fixture", item.get_remote_path())
            await transfer.state.queue()
            await transfer.state.initialize()
            peer = PeerConnection("127.0.0.1", 0, client.network)
            data = bytearray()
            peer.send_data = AsyncMock(side_effect=data.extend)
            peer.receive_until_eof = AsyncMock()
            await client.transfers._upload_file(transfer, peer)
            self.assertEqual(data, original)
            self.assertEqual(transfer.state.VALUE.name, "COMPLETE")
            pending = await client.transfers._add_upload("later", item.get_remote_path())
            old = path.stat()
            path.rename(root / "New.m4b")
            path.write_bytes(b"unverified")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            with self.assertRaises(FileNotFoundError):
                open(pending.local_path, "rb")
            self.assertEqual(soulseek.index_audio(client, root), 1)
            self.assertFalse(client.shares.query("Orbit")[0])
            self.assertEqual(len(client.shares.query("New")[0]), 1)
            (root / "New.m4b").unlink()
            self.assertEqual(soulseek.index_audio(client, root), 0)
            self.assertEqual(client.shares.create_shares_reply("fixture"), ([], []))
        asyncio.run(test())

    def test_network_states(self):
        with patch("soulseek.session") as connect:
            self.assertEqual(network.probe("Soulseek")["state"], "Off")
            connect.assert_not_called()
        with patch("network.requests.get", side_effect=requests.Timeout):
            self.assertEqual(network.probe("Golden Audiobooks")["state"], "Timed out")
        with patch("network.requests.get") as get:
            get.return_value.__enter__.return_value.status_code = 429
            self.assertEqual(network.probe("AudioBook Bay")["state"], "Rate limited")

    def test_audible_checks_real_catalog_with_fixed_query_and_region_fallback(self):
        with patch("network.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.iter_content.return_value = [b'{"products":[{"asin":"B012345678","title":"Example"}]}']
            self.assertEqual(network.probe("Audible metadata")["detail"], "US catalog returned metadata")
            get.assert_called_once()
            self.assertEqual(get.call_args.args, ("https://api.audible.com/1.0/catalog/products",))
            self.assertFalse(get.call_args.kwargs["allow_redirects"])
            self.assertEqual(get.call_args.kwargs["params"], dict(title="Pride and Prejudice",
                             author="Jane Austen", num_results=1, response_groups="contributors,media,product_attrs"))
            get.side_effect = [requests.Timeout, get.return_value]
            self.assertEqual(network.probe("Audible metadata")["detail"], "UK catalog returned metadata")
            self.assertEqual(get.call_args.args, ("https://api.audible.co.uk/1.0/catalog/products",))

    def test_audible_rejects_bad_metadata_and_stops_on_rate_limit(self):
        with patch("network.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            for body in (b"<html>", b'{"products":[]}', b'{"products":[{}]}', b"x"*262145):
                response.iter_content.return_value = [body]
                self.assertEqual(network.probe("Audible metadata")["state"], "Unavailable")
            response.status_code = 403
            self.assertEqual(network.probe("Audible metadata")["state"], "Access restricted")
            get.reset_mock()
            response.status_code = 429
            self.assertEqual(network.probe("Audible metadata")["state"], "Rate limited")
            get.assert_called_once()

    def test_no_peers_does_not_start_the_selected_transfer(self):
        b = Book("Orbit", "A. Writer", release="b"*40, magnet="magnet:test", files=["Orbit.m4b"])
        req = dict(action="find", query="Orbit", field="title", expanded=False, page=1)
        with patch("finder.find", return_value=([[b]], 0, False)), patch("engine.progress"):
            page = engine.run(req)
            req = dict(action="get", id=0, ticket=page["ticket"])
            with patch("peer.probe", return_value=Mock(ready=False, lines=lambda:["No peers"])), \
                 patch("fallback.alternatives", return_value=None) as fallback, patch("fallback.download") as get:
                self.assertIn("No peers", engine.run(req)["prompt"])
                fallback.assert_called_once()
                get.assert_not_called()
                self.assertRaises(Problem, engine.run, dict(req, ticket="expired"))

    def test_retry_selects_exact_saved_release_and_checks_partial_before_peers(self):
        import peer
        (self.home / "settings.json").write_text(json.dumps(dict(download=str(self.home), repair=False)))
        books = [Book("Orbit", "Writer", release=c*40, magnet="magnet:test", files=["book.m4b"])
                 for c in "ab"]
        chosen = books[1]
        partial = peer.partial(chosen.release, self.home)
        partial.mkdir()
        (partial / "release.torrent").touch()
        with patch("book_actions.shortlist", return_value=books):
            self.assertFalse(engine.run(dict(action="saved", release="c"*40))["books"])
            reply = engine.run(dict(action="saved", release=chosen.release))
        self.assertEqual([row["route"] for row in reply["books"]], ["Resume"])
        with patch("peer.probe") as probe, patch("fallback.download", side_effect=Problem("Incomplete")) as get, \
             patch("wishlist.fulfill") as fulfill:
            with self.assertRaisesRegex(Problem, "Incomplete"):
                engine.run(dict(action="get", ticket=reply["ticket"], id=0))
            self.assertEqual(get.call_args.args[1].release, chosen.release)
            probe.assert_not_called()
            fulfill.assert_not_called()

    def test_two_searches_keep_their_own_selections(self):
        first = Book("First", "Writer", release="a"*40, magnet="magnet:first", files=["1.m4b"])
        second = Book("Second", "Writer", release="b"*40, magnet="magnet:second", files=["2.m4b"])
        with patch("finder.find", side_effect=[([[first]], 0, False), ([[second]], 0, False)]):
            tickets = [engine.run(dict(action="find", query=b.title, field="title",
                                       expanded=False, page=1))["ticket"] for b in (first, second)]
        for ticket, book in zip(tickets, (first, second)):
            self.assertEqual(engine.run(dict(action="copy", ticket=ticket, id=0))["link"], book.magnet)
        self.assertRaises(Problem, engine.run, dict(action="copy", ticket="../settings", id=0))

    def test_download_shares_one_session_with_search(self):
        from unittest.mock import AsyncMock
        from types import SimpleNamespace
        soulseek.ENABLED.touch()
        client = SimpleNamespace(start=AsyncMock(), stop=AsyncMock(), login=AsyncMock(),
                                 execute=AsyncMock(), session=Mock())
        offer = Book("First", "Writer", release="ss-test", soul="someone", files=["First.m4b"])
        async def test():
            async with soulseek.session(self.home) as active:
                self.assertTrue(soulseek.ENABLED.with_suffix(".sock").is_socket())
                self.assertEqual(await soulseek.collect("Writer", "First"), [offer])
                self.assertIs(active, client)
                client.stop.assert_not_called()
            self.assertFalse(soulseek.ENABLED.with_suffix(".sock").exists())
            client.login.assert_awaited_once()
            client.stop.assert_awaited_once()
        with patch("soulseek.make_client", return_value=client), patch("soulseek.credentials") as login, \
             patch("soulseek.search", new_callable=AsyncMock, return_value=[offer]) as search, \
             patch("preferences.settings", return_value={"sharing":False}):
            asyncio.run(test())
            login.assert_called_once()
            search.assert_awaited_once_with(client, "Writer", "First")

    def test_app_uses_shared_keychain_item_without_background_prompts(self):
        import sys
        soulseek.ENABLED.touch()
        vault = Mock()
        saved = {}
        vault.get_password.side_effect = lambda service, account: saved.get(service)
        vault.set_password.side_effect = lambda service, account, value: saved.update({service: value})
        security = Mock()
        security.SecKeychainSetUserInteractionAllowed.return_value = 0
        fake = {"username": "reader" + "1"*14, "password": "a"*24}
        with patch("keyring.backends.macOS.Keyring", return_value=vault), patch("ctypes.CDLL", return_value=security), \
             patch.object(sys, "frozen", True, create=True):
            self.assertEqual(soulseek.credentials(migrate=fake), fake)
            self.assertEqual(soulseek.credentials(), fake)
            self.assertRaises(Problem, soulseek.credentials, migrate=dict(fake, password="b"*24))
            self.assertEqual(list(saved), [soulseek.APP_SERVICE])
            self.assertEqual(vault.set_password.call_count, 1)
            security.SecKeychainSetUserInteractionAllowed.assert_called_with(False)
            vault.get_password.side_effect = RuntimeError("private data")
            with self.assertRaisesRegex(Problem, "unavailable") as failed:
                soulseek.credentials(create=True)
            self.assertNotIn("private data", str(failed.exception))
            self.assertEqual(vault.set_password.call_count, 1)

    def test_pinned_ticket_expires_only_after_dequeue(self):
        import os
        book = Book("Book", "Writer", release="a"*40, magnet="magnet:one", files=["1.m4b"])
        with patch("finder.find", return_value=([[book]], 0, False)):
            ticket = engine.run(dict(action="find", query="Book", field="title", expanded=False, page=1))["ticket"]
        page = preferences.CACHE / f"window-{ticket}.json"
        os.utime(page, (1, 1))
        queue = self.home / "downloads.json"
        queue.write_text(json.dumps([dict(ticket=ticket, stage="paused")]))
        request = dict(action="copy", ticket=ticket, id=0)
        self.assertEqual(engine.run(request)["link"], book.magnet)
        queue.write_text(json.dumps([dict(ticket=ticket, stage="completed")]))
        self.assertRaises(Problem, engine.run, request)

    def test_http_resume_checks_source_and_range(self):
        def response(data, code=200, span="", tag='"A"'):
            r = requests.Response()
            r.status_code = code
            r.headers.update({"Content-Length": str(len(data)), "ETag": tag, "Content-Range": span})
            r._content_consumed = True
            r.iter_content = lambda _: iter([data[:3], data[3:]])
            return r
        book = Book("Book", path="one", size=6)
        for attempt, result in [(response(b"def", 206, "bytes 3-5/6"), b"abcdef"),
                                (response(b"ABCDEF", tag='"B"'), b"ABCDEF"),
                                (response(b"def", 206, "bytes 0-2/6"), None),
                                (response(b"def", 206, "bytes 3-5/6", '"B"'), None)]:
            client = engine.Client()
            client.workspace = self.home / str(id(attempt))
            target = client.workspace / "target"
            def interrupt(_):
                raise KeyboardInterrupt
            with patch("audio.shelf.open_file", return_value=response(b"abcdef")):
                self.assertRaises(KeyboardInterrupt, audio.receive, client, book, target, interrupt)
            def restart(*args, **kwargs):
                self.assertEqual(client.media_range, (3, '"A"'))
                return attempt
            with patch("audio.shelf.open_file", side_effect=restart) as source:
                if result is None:
                    self.assertRaises(Problem, audio.receive, client, book, target, Mock())
                    self.assertFalse(target.exists())
                else:
                    audio.receive(client, book, target, Mock())
                    self.assertEqual(target.read_bytes(), result)
                    audio.receive(client, book, client.workspace / "again", Mock())
                    source.assert_called_once()
                self.assertIsNone(client.media_range)

    def test_concurrency_defaults_and_clamping(self):
        path = self.home / "settings.json"
        for value, expected in [(None, 3), (2, 2), (0, 1), (57, 8), (True, 3), ("5", 3)]:
            path.write_text(json.dumps(dict(concurrentDownloads=value, download=str(self.home))))
            settings = engine.run({"action": "settings"})["settings"]
            self.assertEqual(settings["concurrentDownloads"], expected)
            self.assertEqual(settings["download"], str(self.home))

    def test_peer_idle_signal_is_structured(self):
        from progress import PeerWait, Transfer
        with patch.object(engine, "send") as send:
            engine.progress(PeerWait(17))
            self.assertEqual(send.call_args.kwargs["peerIdle"], 17)
            engine.progress("Verifying")
            self.assertIsNone(send.call_args.kwargs["peerIdle"])
            engine.progress(Transfer(0, 0, 0, 0, 21))
            self.assertEqual(send.call_args.kwargs["peerIdle"], 21)


class SessionHealth(unittest.TestCase):
    def test_server_timeouts_are_not_empty_searches(self):
        from unittest.mock import AsyncMock
        with TemporaryDirectory() as root, patch.object(soulseek, "ENABLED", Path(root)/"on"):
            soulseek.ENABLED.touch()
            client = Mock(start=AsyncMock(), login=AsyncMock(), stop=AsyncMock(),
                          execute=AsyncMock(side_effect=TimeoutError))
            with patch("soulseek.credentials"), patch("soulseek.make_client", return_value=client), \
                 patch("soulseek.index_audio") as share:
                row = network.probe("Soulseek")
                self.assertEqual(row["state"],"Stalled")
                self.assertIn("Login accepted", row["detail"])
                self.assertIn("Session closed", row["detail"])
                client.execute.side_effect = None
                self.assertEqual(network.probe("Soulseek")["state"], "Reachable")
                share.assert_not_called()
                client.searches.search.assert_not_called()
                self.assertEqual(client.stop.await_count, 2)
