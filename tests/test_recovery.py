from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

import audio
import cli
import engine
import library
from net import Client, Problem, Stalled
import peer
import preferences
import recovery
import repair
from select_books import Book
import tui
import wishlist


class Recovery(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        cache = self.home / "Cache"
        cache.mkdir()
        self.enterContext(patch.multiple(preferences, HOME=self.home, CACHE=cache))
        self.enterContext(patch("engine.progress"))
        self.enterContext(patch("covers.fetch", return_value=b""))
        (self.home / "settings.json").write_text(json.dumps(dict(
            download=str(self.home / "Books"), names=False, artwork=False, trashOriginals=False, hide=False)))
        self.tone = self.home / "tone.m4b"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                        "-c:a", "aac", "-f", "ipod", self.tone], check=True)
        self.raw = self.tone.read_bytes()
        self.book = Book("Orbit", "A. Writer", soul="peer", path="remote", size=len(self.raw))
        self.dest = library.destination(self.book)
        self.req = dict(ticket="a"*24, id=0, job=str(uuid.uuid4()))
        self.folder = self.home / "Transfers" / self.req["job"]
        self.page = cache / ("window-" + self.req["ticket"] + ".json")
        self.page.write_text(json.dumps(dict(ticket=self.req["ticket"], books=[asdict(self.book)])))

    def fail_verification(self, data):
        def receive(book, target, *args, **kwargs):
            target.write_bytes(data)
        with patch("soulseek.download", side_effect=receive):
            result = engine.run(dict(self.req, action="get"))
        self.assertTrue(result["retained"])
        self.assertFalse(self.dest.exists())
        self.assertEqual((self.folder / "unverified.part").read_bytes(), data)
        self.page.unlink()
        self.enterContext(patch("fallback.download", side_effect=AssertionError("redownload")))
        self.enterContext(patch("peer.probe", side_effect=AssertionError("probe")))

    def test_index_restored_without_refetch_or_lost_wish(self):
        wishlist.edit("add", title=self.book.title)
        raw = bytearray(self.raw)
        pos = raw.index(b"mdat")
        raw[pos-4:pos] = bytes(4)
        self.fail_verification(raw)
        request = dict(self.req, action="recover", mode="verify")
        self.assertIn("error", engine.run(request))
        self.assertTrue(wishlist.edit())
        self.assertFalse(self.dest.exists())
        result = engine.run(dict(request, mode="repair"))
        self.assertEqual(result.get("path"), str(self.dest), result.get("error"))
        self.assertFalse(wishlist.edit())
        self.assertEqual(repair.packet_hash(self.dest), repair.packet_hash(self.tone))
        backup = library.originals(self.dest) / "Orbit (before recovery).m4b"
        self.assertEqual(backup.read_bytes(), raw)

    def test_retry_checks_identity_integrity_and_destination_without_network(self):
        with patch("audio.inspect", side_effect=audio.InvalidAudio("Busy")):
            self.fail_verification(self.raw)
        req = dict(self.req, action="recover", mode="verify")
        self.assertIn("error", engine.run(dict(req, id=1)))
        saved = self.folder / "unverified.part"
        saved.write_bytes(self.raw[::-1])
        self.assertIn("error", engine.run(req))
        saved.unlink()
        saved.symlink_to(self.tone)
        self.assertIn("error", engine.run(req))
        saved.unlink()
        self.assertIn("error", engine.run(req))
        saved.write_bytes(self.raw)
        self.dest.parent.mkdir(exist_ok=True, parents=True)
        self.dest.write_bytes(b"existing")
        self.assertIn("error", engine.run(req))
        self.assertEqual(self.dest.read_bytes(), b"existing")
        self.dest.unlink()
        self.assertEqual(engine.run(req)["path"], str(self.dest))
        self.assertEqual(self.dest.read_bytes(), self.raw)

    def test_truncation_cannot_be_repaired_by_shortening_the_recording(self):
        self.fail_verification(self.raw[:len(self.raw)//2])
        result = engine.run(dict(self.req, action="recover", mode="repair"))
        self.assertTrue(result["retained"])
        self.assertFalse(self.dest.exists())
        self.assertEqual((self.folder / "unverified.part").read_bytes(), self.raw[:len(self.raw)//2])

    def test_transfer_interruption_never_creates_a_recovery(self):
        with patch("soulseek.download", side_effect=Stalled("No peers")):
            result = engine.run(dict(self.req, action="get", force=True))
        self.assertTrue(result["networkStall"])
        self.assertFalse(self.folder.exists())

    def test_http_and_torrent_handoff_keep_only_one_private_copy(self):
        for source in ("http", "torrent"):
            client = Client()
            client.workspace = self.home / "Transfers" / source
            client.workspace.mkdir(parents=True)
            book = Book("Orbit", shelf="fixture", path="book", size=len(self.raw))
            if source == "http":
                key = hashlib.sha256(json.dumps([book.golden, book.path, book.size]).encode()).hexdigest()
                checkpoint = client.workspace / (key + ".part")
                checkpoint.write_bytes(self.raw)
                checkpoint.with_suffix(".json").write_text(json.dumps(dict(complete=True, length=len(self.raw))))
            else:
                book = Book("Orbit", magnet="magnet:fixture", release="b"*40)
                checkpoint = peer.partial(book.release, library.staging())
                def fetch(ref, folder, progress):
                    path = folder / "audio.m4b"
                    path.write_bytes(self.raw)
                    return path
                self.enterContext(patch("peer.fetch", side_effect=fetch))
            with patch("audio.inspect", side_effect=audio.InvalidAudio("Busy")), self.assertRaises(recovery.Retained):
                audio.download(client, book)
            self.assertFalse(checkpoint.exists())
            saved = client.workspace / "unverified.part"
            self.assertEqual(saved.read_bytes(), self.raw)
            self.assertEqual(saved.stat().st_nlink, 1)

    def test_terminal_recovery_preserves_output_and_uses_no_search_cache(self):
        for ui in ("cli", "tui"):
            dest = self.home / ui
            with patch("soulseek.download", side_effect=lambda b,p,*a: p.write_bytes(self.raw)), \
                    patch("audio.inspect", side_effect=audio.InvalidAudio("Busy")), self.assertRaises(recovery.Retained):
                audio.download(Client(), self.book, dest)
            folder, = (self.home / "Recovery").iterdir()
            with patch("builtins.print"), patch("tui.choose", return_value=("\n", 0)), \
                    patch("tui.indicator"), patch("tui.message"), patch("sys.argv", ["m4b", "recover", folder.name]):
                cli.main() if ui == "cli" else tui.retained(None)
            self.assertEqual((dest / "Orbit.m4b").read_bytes(), self.raw)
            self.assertFalse(folder.exists())
        with self.assertRaises(Problem):
            recovery.terminal_folder("../escape")
