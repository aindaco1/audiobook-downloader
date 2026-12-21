"""The release must work without a shortlist, login, or access to real home folders."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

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
        self.assertTrue(settings["sharing"] and settings["hide"] and settings["auto"])
        self.assertFalse(settings["expanded"])

    def test_folders_are_independent(self):
        settings = preferences.settings()
        settings.update(download=str(self.home / "books"), share=str(self.home / "audio"))
        (self.home / "settings.json").write_text(json.dumps(settings))
        book = Book("Long Title: Part One", "A. Writer")
        self.assertEqual(library.destination(book), self.home / "books/A. Writer/Long Title – Part One.m4b")
        self.assertEqual(library.staging(), self.home / "books")
        self.assertEqual(preferences.settings()["share"], str(self.home / "audio"))
        (self.home / "settings.json").write_text("{")
        self.assertFalse(preferences.settings()["sharing"])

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

    def test_network_states(self):
        with patch("network.socket.create_connection") as connect:
            self.assertEqual(network.probe("Soulseek")["state"], "Off")
            connect.assert_not_called()
        with patch("network.requests.get", side_effect=requests.Timeout):
            self.assertEqual(network.probe("Golden Audiobooks")["state"], "Timed out")
        with patch("network.requests.get") as get:
            get.return_value.__enter__.return_value.status_code = 429
            self.assertEqual(network.probe("AudioBook Bay")["state"], "Rate limited")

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
