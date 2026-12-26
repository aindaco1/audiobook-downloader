import errno
import hashlib
import json
import subprocess
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch

import audio
import repair
from speech_check import infer_chapters
import bay
import shelf
from finder import find
from net import BAY, Client, Problem
from select_books import Book, CATALOG, grouped, matches, merge, rank

ID = "a" * 40
DETAIL = """<div class="postInfo">Language: English Keywords: Book</div>
<div class="postContent"><span class="author">Zoë Quinn</span> Read by
<span class="narrator">Sam Lee</span> <span class="format">M4B</span>
Bitrate: 96 Kbps AAC mono Unabridged named chapters fully tagged
<table><tr><td>This is a Multifile Torrent</td></tr>
<tr><td>Orbit.m4b 20 MBs</td></tr><tr><td>Cover.jpg 200 KBs</td></tr>
<tr><td>Info Hash:</td><td>""" + ID + """</td></tr></table>
<a href="/now">Direct Download</a></div>"""


def saved_rows():
    return dict(date="test", shelf=[], editions=[
        dict(author=author, title=title, release=key, files=[title + ".m4b"], magnet="magnet:test", bay=BAY+"/test")
        for author, title, key in [("Mario Vargas Llosa", "Harsh Times", ID),
                                    ("H.P. Lovecraft", "The Complete Fiction", list(CATALOG["collections"])[1])]])


class Selection(unittest.TestCase):
    def book(self, **kwargs):
        return Book("Orbit", **{"author": "Zoë Quinn", "files": ["one.m4b"], "magnet": "magnet:test", **kwargs})

    def test_match(self):
        self.assertTrue(matches(self.book(), "Zoe Quinn", "Orbit"))
        self.assertFalse(matches(self.book(narrator="Tom Lee"), "Tom Lee", ""))
        self.assertFalse(matches(Book("Biography of Zoe Quinn", "Joe"), "Zoe Quinn", ""))
        self.assertFalse(matches(self.book(), "Zoe Quinn", "Something"))
        self.assertTrue(matches(Book("Tiempos recios", "Mario Vargas Llosa"), "", "Harsh Times"))

    def test_mixed_file_listing(self):
        b = bay.detail(DETAIL, BAY + "/abss/orbit/", "Orbit (Book 3)", "", "")
        self.assertEqual((b.author, b.narrator, b.lang), ("Zoë Quinn", "Sam Lee", "English"))
        self.assertEqual((b.kbps, b.channels, b.codec), (96, 1, "AAC"))
        self.assertTrue(b.tags and b.named and not b.bundle)
        self.assertEqual(b.files, ["Orbit.m4b"])
        self.assertTrue(b.magnet.startswith("magnet:?xt=urn:btih:" + ID))
        self.assertFalse(b.direct)
        self.assertFalse(bay.detail(DETAIL.replace(ID, "bad"), "page", "Orbit", "", "").magnet)
        self.assertIsNone(bay.detail(DETAIL.replace(".m4b", ".mp3"), "page", "Orbit", "", ""))

    def test_listing(self):
        html = """<div class="post"><div class="postTitle"><a href="/abss/test/">Orbit - Zoë Quinn</a></div>
        <div class="postContent">Format: M4B / Bitrate: ?</div></div>
        <a href="/page/2/?s=orbit" title="2">2</a>"""
        cards, nxt = bay.listing(html, BAY, 1)
        self.assertEqual(cards[0][1:3], ["Orbit", "Zoë Quinn"])
        self.assertEqual(nxt, BAY + "/page/2/?s=orbit")
        self.assertFalse(bay.listing(html.replace("M4B", "MP3"), BAY, 1)[0])

    def test_bundles(self):
        b = self.book()
        b.title = "Orbit, Books 1-7"
        b.annotate(b.title)
        self.assertTrue(b.hidden)
        b.release = next(iter(CATALOG["collections"]))
        self.assertTrue(b.published)
        self.assertTrue(b.hidden)
        self.assertFalse(b.visible(""))
        self.assertTrue(b.visible(b.title))
        split = DETAIL.replace("Cover.jpg", "Orbit Part 2.m4b")
        self.assertFalse(bay.detail(split, "page", "Orbit", "", "").bundle)

    def test_languages(self):
        en = self.book(lang="English")
        es = self.book(lang="Spanish", direct="https://example.test")
        self.assertIs(rank([self.book(), es, en])[0], en)
        self.assertIs(rank([self.book(), es])[0], es)
        self.assertTrue(self.book(lang="German").hidden)
        translated = [Book(s, "Mario Vargas Llosa") for s in ("The Feast of the Goat", "La fiesta del chivo")]
        self.assertEqual(len(grouped(translated)), 1)

    def test_single_and_chapters(self):
        single = self.book(chapters="32")
        split = self.book(files=["a.m4b", "b.m4b"], direct="url", named=True, tags=True)
        self.assertIs(rank([split, single])[0], single)
        direct = self.book(direct="url")
        self.assertIs(rank([direct, single])[0], single)
        self.assertIs(rank([self.book(), direct])[0], direct)
        self.assertIs(rank([self.book(chapters="none"), direct])[0], direct)

    def test_compare_bitrate(self):
        direct = self.book(direct="url", kbps=64, codec="AAC", channels=1)
        other = self.book(kbps=128, codec="AAC", channels=2)
        self.assertIs(rank([direct, other])[0], direct)
        other.channels = 1
        self.assertIs(rank([direct, other])[0], other)

    def test_dedup(self):
        a, b = self.book(shelf=ID, release=ID, magnet=""), self.book(bay="page", release=ID)
        other = self.book(narrator="another", release="b"*40)
        releases = merge([a, b, other])
        self.assertEqual(len(releases), 2)
        self.assertTrue(releases[0].magnet and releases[0].shelf)
        self.assertEqual(len(grouped(releases)), 1)

    @patch.dict(bay.SAVED, saved_rows())
    def test_saved_on_timeout(self):
        client = Client()
        with patch.object(client, "cached", side_effect=Problem("offline")):
            rows, _, more = find(client, author="Mario Vargas Llosa", source="bay")
        self.assertTrue(rows and rows[0][0].magnet)
        self.assertFalse(more)
        self.assertTrue(any("saved Bay" in w for w in client.warnings))

    @patch.dict(bay.SAVED, saved_rows())
    def test_single_file_for_saved_authors(self):
        for name in ("H.P. Lovecraft", "Mario Vargas Llosa"):
            results, _ = bay.saved(name, "")
            self.assertTrue(results)
            self.assertTrue(all(b.magnet and b.bay.startswith(BAY) for b in results))
        items, _ = bay.saved("H.P. Lovecraft", "The Complete Fiction")
        self.assertTrue(items[0].published)
        self.assertEqual(len(items[0].files), 1)

    def test_guessed_author(self):
        data = {"hash": ID, "title": "Orbit", "files": [
            {"kind": "audio", "name": "Zoë Quinn - Orbit.m4b"}]}
        item = next(shelf.parse_shelf([data]))
        self.assertTrue(item.inferred and matches(item, "Zoe Quinn", "Orbit"))
        data["files"][0]["name"] = "Orbit - Read by Nell.m4b"
        self.assertFalse(matches(next(shelf.parse_shelf([data])), "Nell", ""))

    def test_partial_search(self):
        with patch("shelf.library", side_effect=Problem("offline")), patch("bay.search", return_value=([self.book()], False)):
            client = Client()
            rows, _, _ = find(client, title="Orbit")
            self.assertTrue(client.warnings and rows[0][0].magnet)

    def test_two_picks_and_more(self):
        d = self.book(shelf="d", release="d", direct="url")
        m = self.book(release="m", chapters="36")
        others = [Book(f"Title {i}", "Zoë Quinn", release=str(i)) for i in range(7)]
        with patch("shelf.library", return_value=[d]), patch("shelf.enrich"), patch("bay.search", return_value=([m]+others, False)):
            rows, _, more = find(Client(), author="Zoe Quinn")
            self.assertEqual(rows[0], [m, d])
            self.assertEqual(len(rows), 5)
            self.assertTrue(more)
            self.assertEqual(len(find(Client(), author="Zoe Quinn", page=2)[0]), 3)

    def test_unpaged_search_follows_bay_links_once_and_stops_at_a_loop(self):
        def read(url):
            if "/abss/" in url:
                return DETAIL.replace(ID, url.split("/")[-2] * 40)
            number = int(url.split("/page/")[1][0]) if "/page/" in url else 1
            return f"""<div class="post"><div class="postTitle">
                <a href="/abss/{number}/">Orbit {number} - Zoë Quinn</a></div></div>
                <a href="/page/{min(number+1, 3)}/?s=orbit" title="{number+1}">Next</a>"""

        with tempfile.TemporaryDirectory() as folder:
            client = Client(folder)
            with patch.object(client, "read", side_effect=read) as load:
                groups, _, more = find(client, title="Orbit", page=None, source="bay")
            self.assertEqual([group[0].title for group in groups], ["Orbit 1", "Orbit 2", "Orbit 3"])
            self.assertFalse(more)
            self.assertEqual(load.call_count, 6)


class Transfer(unittest.TestCase):
    """Real HTTP and real ffprobe, with a synthetic local recording and no external network."""
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        cls.root = Path(cls.scratch.name)
        meta = cls.root / "meta.txt"
        meta.write_text(";FFMETADATA1\ntitle=Orbit\nartist=Zoë Quinn\n"
                        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=0\nEND=1000\ntitle=Dawn\n"
                        "[CHAPTER]\nTIMEBASE=1/1000\nSTART=1000\nEND=2000\ntitle=Dusk\n")
        cls.recording = cls.root / "tone.m4b"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2",
                        "-i", str(meta), "-map", "0:a", "-map_metadata", "1", "-map_chapters", "1",
                        "-movflags", "+faststart", "-c:a", "aac", "-f", "ipod", str(cls.recording)], check=True)
        cls.media = cls.recording.read_bytes()
        cls.calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                cls.calls.append((self.command, self.path.partition("?")[0]))
                mime = "application/json"
                if self.path.startswith("/advancedsearch.php?"):
                    data = json.dumps(dict(response=dict(numFound=1, docs=[
                        dict(identifier="orbit", creator="Zoë Quinn", title="Orbit")]))).encode()
                elif self.path == "/metadata/orbit":
                    data = json.dumps(dict(metadata=dict(identifier="orbit", creator="Zoë Quinn", title="Orbit",
                        mediatype="audio", collection="librivoxaudio", language="eng",
                        licenseurl="https://creativecommons.org/publicdomain/mark/1.0/"),
                        files=[dict(name="Orbit.m4b", size=str(len(cls.media)),
                                    sha1=hashlib.sha1(cls.media).hexdigest())])).encode()
                elif self.path == "/download/orbit/Orbit.m4b":
                    mime, data = cls.mime, cls.payload
                elif self.path == "/api/library":
                    item = {"title": "Zoë Quinn - Orbit", "hash": ID, "author": "Zoë Quinn", "files": [
                        {"kind": "audio", "name": "Orbit.m4b", "size": len(cls.media), "path": "Orbit.m4b"}]}
                    data = json.dumps({"books": [item]}).encode()
                elif self.path.startswith("/api/chapters"):
                    data = b'{"chapters":[{"title":"Dawn"},{"title":"Dusk"}]}'
                elif self.path.startswith("/api/details"):
                    data = b'{"authors":["Not the author"],"narrators":["Not this edition"]}'
                elif self.path == "/api/stream-key":
                    data = b'{"k":"local-test-only"}'
                elif "k=local-test-only" not in self.path:
                    self.send_error(403)
                    return
                else:
                    mime, data = cls.mime, cls.payload
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(cls.media) if self.path.startswith("/file") else len(data)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(data)
            do_HEAD = do_GET

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=cls.server.serve_forever, daemon=True).start()
        origin = f"http://127.0.0.1:{cls.server.server_port}"
        cls.mods = [patch.multiple(mod, FILES=origin+"/file", API=origin+"/api") for mod in ("shelf", "net")]
        for mod in cls.mods:
            mod.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        for mod in cls.mods:
            mod.stop()
        cls.scratch.cleanup()

    def setUp(self):
        self.enterContext(patch("covers.fetch", return_value=b""))
        cls = type(self)
        cls.mime, cls.payload = "audio/x-m4b", self.media
        self.calls.clear()
        self.dest = self.root / self._testMethodName
        self.enterContext(patch("preferences.HOME", self.root / ("state-" + self._testMethodName)))
        self.client = Client(self.dest / "cache")
        self.book = shelf.lookup(self.client, ID[:12])

    def archive_selection(self, fix=False):
        import engine
        import preferences
        import wishlist
        origin = f"http://127.0.0.1:{self.server.server_port}"
        for module in ("net", "archive_org"):
            self.enterContext(patch(module + ".ARCHIVE", origin))
        self.enterContext(patch("engine.progress"))
        self.enterContext(patch("preferences.CACHE", self.client.cache))
        self.enterContext(patch("book_actions.shortlist", return_value=[]))
        preferences.save_json(preferences.HOME / "settings.json", dict(
            download=str(self.dest), repair=fix, artwork=False, names=False, trashOriginals=False, hide=False))
        wish, = wishlist.edit("add", title="Orbit", author="Zoë Quinn")
        result = engine.run(dict(action="find", field="title", query="Orbit", expanded=False,
                                 sources=["archive"], queue=True, author="Zoë Quinn"))
        self.assertIsNone(result["recommendedID"])
        row, = result["books"]
        self.assertEqual((row["source"], row["route"], row["singleM4B"]), ("Internet Archive", "Direct", True))
        request = dict(ticket=result["ticket"], id=row["id"])
        self.assertEqual(engine.run(dict(request, action="copy"))["link"], "https://archive.org/details/orbit")
        self.assertTrue(wishlist.edit())
        return request, wish

    def test_archive_conflict_keeps_destination_and_wish(self):
        import engine
        import wishlist
        local = self.root / "mismatch.m4b"
        local.write_bytes(self.media)
        tags = repair.MP4(local)
        tags["©nam"] = ["Orbit_librivox"]
        tags.save()
        with patch.multiple(type(self), media=local.read_bytes(), payload=local.read_bytes()), \
             patch("book_metadata.apply", side_effect=lambda tags, *a, **kw: tags):
            request, wish = self.archive_selection(fix=True)
            done = engine.run(dict(request, action="get"))
            self.assertEqual(Path(done["path"]), self.dest / "Zoë Quinn/Orbit.m4b")
            self.assertEqual(done["facts"]["Title"], "Orbit_librivox")
            self.assertEqual(done["chapters"], ["Dawn", "Dusk"])
            self.assertEqual(done["removedWishIDs"], [])
            self.assertEqual(wishlist.edit()[0]["id"], wish["id"])
            self.assertTrue(any("embedded title" in w for w in done["warnings"]))
            self.assertEqual(repair.packet_hash(local), repair.packet_hash(Path(done["path"])))

    def test_archive_verified_download(self):
        import engine
        import wishlist
        request, wish = self.archive_selection()
        cls = type(self)
        cls.payload = b"x" * len(cls.media)
        with self.assertRaisesRegex(Problem, "checksum"):
            engine.run(dict(request, action="get"))
        self.assertTrue(wishlist.edit())
        cls.payload = cls.media
        done = engine.run(dict(request, action="get"))
        self.assertEqual(done["verifiedBytes"], len(self.media))
        self.assertEqual(done["chapters"], ["Dawn", "Dusk"])
        self.assertEqual(done["removedWishIDs"], [wish["id"]])
        self.assertEqual(Path(done["path"]).read_bytes(), self.media)
        self.assertEqual(self.calls.count(("GET", "/metadata/orbit")), 3)

    def test_tui_download_and_reopen(self):
        import tui
        import wishlist
        wishlist.edit("add", title="Orbit", author="Zoë Quinn")
        rows = [("\n", 0), ("\n", 0), ("q", 0)]
        with patch.object(audio.library, "DESKTOP", self.dest), patch.object(tui, "Client", return_value=self.client), \
             patch("archive_org.search", return_value=([], False)), patch("finder.extra_sources", return_value=[]), \
             patch("bay.search", return_value=([], False)), \
             patch("tui.choose", side_effect=rows), \
             patch("tui.message"), patch("book_actions.importlib.util.find_spec", return_value=None):
            tui.results(None, "title", "Orbit")
        path = self.dest / "Audiobooks" / "Zoë Quinn" / "Orbit.m4b"
        self.assertEqual(self.calls.count(("GET", "/file/Orbit.m4b")), 1)
        self.assertFalse(any(row["title"] == "Orbit" for row in wishlist.edit()))
        self.assertEqual(repair.MP4(path)["stik"], [2])
        self.assertEqual((self.dest / "M4B Originals" / "Zoë Quinn" / path.name).read_bytes(), self.media)

    def test_shortlist_destinations(self):
        import tui
        item = dict(title="The Algebraist", author="Iain M. Banks", files=["novel.m4b"])
        with patch.dict(bay.SAVED, dict(saved_rows(), shelf=[dict(item, shelf="a"), dict(item, shelf="b")])):
            books = tui.shortlist()
        paths = [audio.destination(b) for b in books]
        self.assertEqual(len(set(paths)), 3)
        self.assertEqual([p.name for p in paths].count("The Algebraist.m4b"), 2)
        self.assertEqual(next(p.parent.name for p in paths if p.name == "Harsh Times.m4b"), "Mario Vargas Llosa")
        self.assertEqual([b.collection for b in books], sorted(b.collection for b in books))
        self.assertTrue(all(len(b.files) == 1 for b in books))

    def test_peer_selection(self):
        from unittest.mock import Mock
        import peer
        files = Mock()
        files.num_files.return_value = 2
        files.file_flags.return_value = 0
        for other in ("extra.m4b", "extra.mp3", "../image.jpg", "/tmp/image.jpg"):
            files.file_path.side_effect = ["book.m4b", other]
            self.assertRaises(Problem, peer.select, files)
        files.file_path.side_effect = ["cover.jpg", "book.M4B"]
        self.assertEqual(peer.select(files), (1, Path("book.M4B")))
        files.file_path.side_effect = ["book.m4b", "cover.jpg"]
        files.file_flags.return_value = 8
        self.assertRaises(Problem, peer.select, files)

    def test_peer_interruption_and_resume(self):
        import peer
        b = Book("Orbit", release=ID, magnet="magnet", files=["Orbit.m4b"])
        self.assertEqual(peer.state(ID, self.dest), "P2P")

        def start(ref, folder, progress):
            self.assertEqual(peer.state(ID, self.dest), "Active")
            with self.assertRaises(Problem):
                with peer.transfer(ID, self.dest, progress):
                    self.fail("Second writer was allowed")
            (folder.parent / "release.torrent").write_bytes(b"metadata")
            (folder / "book.m4b").write_bytes(self.media[:123])
            raise KeyboardInterrupt

        def resume(ref, folder, progress):
            file = folder / "book.m4b"
            self.assertEqual(file.read_bytes(), self.media[:123])
            file.write_bytes(self.media)
            return file

        with patch("peer.fetch", side_effect=start):
            self.assertRaises(KeyboardInterrupt, audio.download, self.client, b, self.dest)
        self.assertEqual(peer.state(ID, self.dest), "Resume")
        self.assertFalse((self.dest / "Orbit.m4b").exists())
        with patch("peer.fetch", side_effect=resume):
            file, report = audio.download(self.client, b, self.dest)
        self.assertEqual(file.read_bytes(), self.media)
        self.assertEqual(peer.state(ID, self.dest), "P2P")
        self.assertEqual(len(report["chapters"]), 2)

    cover = b"cover"
    piece_length = 16384

    def resume_torrent(self, media, progress):
        """Recheck local pieces with libtorrent, without trackers or peer connections."""
        import peer
        lt = peer.library()
        payload = self.cover + self.media
        length = self.piece_length
        pieces = b"".join(hashlib.sha1(payload[i:i+length]).digest() for i in range(0, len(payload), length))
        files = [{b"length": len(self.cover), b"path": [b"cover.jpg"]},
                 {b"length": len(self.media), b"path": [b"book.m4b"]}]
        torrent = lt.bencode({b"info": {b"name": b"fixture", b"piece length": length,
                                        b"pieces": pieces, b"files": files}})
        ref = str(lt.torrent_info(torrent).info_hashes().v1)
        (self.dest / "release.torrent").write_bytes(torrent)
        data = self.dest / "data"
        (data / "fixture").mkdir(parents=True)
        (data / "fixture/cover.jpg").write_bytes(self.cover)
        (data / "fixture/book.m4b").write_bytes(media)
        session = lt.session(dict(enable_dht=False, enable_lsd=False, enable_upnp=False, enable_natpmp=False,
                                  listen_interfaces="", enable_outgoing_tcp=False, enable_outgoing_utp=False,
                                  alert_mask=int(lt.alert.category_t.storage_notification)))
        deadline = time.monotonic() + 5

        def observe(item):
            self.assertLess(time.monotonic(), deadline, "Local recheck failed to settle")
            progress(item)

        with patch("peer.TRACKERS", []), patch("peer.session", return_value=session):
            return peer.fetch(ref, data, observe)

    def test_peer_completes_audio_sharing_a_piece_with_cover(self):
        path = self.resume_torrent(self.media, lambda item: None)
        self.assertEqual(path.read_bytes(), self.media)

    def test_peer_excludes_cover_and_corrupt_piece_from_audio_progress(self):
        # The full-length file exists, but its last piece cannot be verified.
        corrupt = self.media[:-1] + bytes([self.media[-1] ^ 1])

        def stop_after_recheck(item):
            if item.done:
                self.assertEqual(item.seeds, 0)
                self.assertIn("0 seeds", str(item))
                self.assertEqual((item.done + len(self.cover)) % self.piece_length, 0)
                self.assertLess(item.done, item.total)
                self.assertEqual(item.total, len(self.media))
                raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.resume_torrent(corrupt, stop_after_recheck)

    def test_peer_refuses_unrelated_folder_and_multipart(self):
        import peer
        b = Book("Orbit", release=ID, magnet="magnet", files=["first.m4b", "second.m4b"])
        folder = peer.partial(ID, self.dest)
        folder.mkdir()
        note = folder / "note"
        note.write_text("keep")
        with patch("peer.fetch") as fetch:
            self.assertRaises(Problem, audio.download, self.client, b, self.dest)
            b.files.pop()
            self.assertRaises(Problem, audio.download, self.client, b, self.dest)
            fetch.assert_not_called()
        self.assertEqual(note.read_text(), "keep")

    def test_named_section_copy(self):
        p = self.dest / "Orbit.m4b"
        p.write_bytes(self.media)
        titles = ["Prologue", "Part 1 · Étoiles"]
        rule = {"chapters": {"titles": titles}}
        with patch.dict(repair.RECIPES, {repair.file_hash(p):rule}):
            result = repair.run(p)
        self.assertEqual(result["status"], "verified")
        self.assertEqual([c["title"] for c in audio.inspect(p)["chapters"]], titles)
        self.assertEqual(repair.packet_hash(p), repair.packet_hash(self.recording))

    def test_verified_edition_can_split_credits_without_changing_audio(self):
        p = self.dest / "Orbit.m4b"
        p.write_bytes(self.media)
        rule = {"before": ["Opening"], "count": 1, "after": ["Credits"], "starts": [0, .2, 1.75]}
        with patch.dict(repair.RECIPES, {repair.file_hash(p): {"chapters": rule}}):
            self.assertEqual(repair.run(p)["status"], "verified")
        info = audio.inspect(p)
        self.assertEqual([(c["start"], c["title"]) for c in info["chapters"]],
                         [(0, "Opening"), (.2, "Chapter 1"), (1.75, "Credits")])
        self.assertEqual(repair.packet_hash(p), repair.packet_hash(self.recording))
        for starts in ([0, 1], [.2, .5, 1], [0, 1, 1], [0, 1, 2.1]):
            self.assertRaises(Problem, repair.chapter_plan, info, dict(rule, starts=starts))

    def gapless_nero_book(self):
        from mutagen.mp4 import MP4FreeForm
        p = self.dest / "Nero.m4b"
        p.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=3",
                        "-af", "atrim=end_sample=90112", "-c:a", "aac", "-use_editlist", "0",
                        "-f", "ipod", str(p)], check=True)
        tags = repair.MP4(p)
        total = round(tags.info.length * tags.info.sample_rate)
        valid = total - 2624 - 811
        smpb = f" 00000000 00000A40 0000032B {valid:016X}" + " 00000000"*8
        tags["----:com.apple.iTunes:iTunSMPB"] = [MP4FreeForm(smpb.encode())]
        tags.save()
        return p, valid

    def test_nero_gapless_audio_keeps_its_playable_duration(self):
        p, valid = self.gapless_nero_book()
        rule = {"chapters": {"titles": ["Opening", "Chapter 1"], "starts": [0, .25]}}
        self.assertAlmostEqual(audio.inspect(p)["duration"], valid/44100, places=5)
        with patch.dict(repair.RECIPES, {repair.file_hash(p): rule}):
            result = repair.run(p)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(repair.packet_hash(p), repair.packet_hash(Path(result["backup"])))

    def test_opus_chapter_repair_preserves_packets_and_both_indexes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Orbit.m4b"
            marks = repair.timed_chapters([(0, "01"), (1, "02")], 2)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2",
                            "-f", "ffmetadata", "-i", "pipe:0", "-map", "0:a", "-map_chapters", "1",
                            "-c:a", "libopus", "-f", "mp4", str(path)],
                           input=repair.chapter_metadata(marks), check=True)
            original = path.read_bytes()
            result = repair.run(path)
            self.assertEqual(result["status"], "verified")
            self.assertEqual(Path(result["backup"]).read_bytes(), original)
            self.assertEqual(repair.packet_hash(path), result["packet_sha256"])
            after = audio.inspect(path)
            self.assertEqual(after["codec"], "opus")
            self.assertEqual(after["stream_language"], "eng")
            expected = [dict(c, title=f"Chapter {i}") for i, c in enumerate(marks, 1)]
            self.assertEqual(after["chapters"], expected)
            self.assertEqual(repair.nero_titles(path, expected), ["Chapter 1", "Chapter 2"])
            self.assertEqual(repair.run(path, dry_run=True)["status"], "unchanged")

    def test_numbered_nero_index_uses_the_playable_clock(self):
        p, valid = self.gapless_nero_book()
        # A Nero-only index with the first marker at the AAC encoder delay.
        raw = bytearray(b"\x01" + bytes(7) + b"\x02")
        for samples, label in [(2624, b"001"), (2624 + 44100, b"002")]:
            raw.extend(round(samples * 10_000_000 / 44100).to_bytes(8, "big"))
            raw.extend(bytes([len(label)]) + label)
        size = 8 + len(raw)
        with p.open("r+b") as stream:
            atoms = repair.Atoms(stream)
            for key in (b"moov", b"moov.udta"):
                atom = atoms[key]
                self.assertEqual(atom.offset + atom.length, p.stat().st_size)
                stream.seek(atom.offset)
                stream.write((atom.length + size).to_bytes(4, "big"))
            stream.seek(0, 2)
            stream.write(size.to_bytes(4, "big") + b"chpl" + raw)
        original = p.read_bytes()
        before = audio.inspect(p)
        self.assertEqual([m["start"] for m in before["chapters"]], [0, 1])
        self.assertEqual(before["chapters"][-1]["end"], round(valid / 44100, 6))
        result = repair.run(p)
        after = audio.inspect(p)
        self.assertEqual(Path(result["backup"]).read_bytes(), original)
        self.assertEqual(after["duration"], before["duration"])
        self.assertEqual(after["chapters"], [dict(c, title=f"Chapter {i}")
                                             for i, c in enumerate(before["chapters"], 1)])
        self.assertEqual(repair.nero_titles(p, after["chapters"]), ["Chapter 1", "Chapter 2"])
        self.assertEqual(repair.run(p)["status"], "unchanged")

    def test_unconfirmed_chapter_clocks_are_never_shifted(self):
        stream = dict(codec_name="aac", sample_rate=44100, time_base="1/44100", start_pts=1024, duration_ts=46080)
        tags = {"itunsmpb": " 00000000 00000400 000003BC 000000000000AC44"}
        for first, end in [(0, 47104), (1024, 46080), (1023, 47104), (1024, 47103)]:
            markers = [dict(start_time=str(first / 44100), end_time=str(end / 44100))]
            self.assertEqual(audio.playback_timing(stream, tags, 46080/44100, markers), (1, 0))

    def test_damaged_nero_only_index_requires_exact_recording(self):
        from mutagen.mp4 import MP4FreeForm
        path = self.dest / "Orbit.m4b"
        path.write_bytes(self.media)
        tags = repair.MP4(path)
        tags["----:com.apple.iTunes:publisher"] = [MP4FreeForm(b"Print")]
        tags.save()
        with path.open("r+b") as stream:
            atoms = repair.Atoms(stream)
            # Remove the independent QuickTime chapter track. With only the
            # broken Nero table remaining, a fingerprint must supply the times.
            for track in atoms[b"moov"].findall(b"trak"):
                if track[b"mdia", b"hdlr"].read(stream)[1][8:12] == b"text":
                    stream.seek(track.offset + 4)
                    stream.write(b"free")
                else:
                    stream.seek(track[b"tref",].offset + 4)
                    stream.write(b"free")
            atom = atoms[b"moov", b"udta", b"chpl"]
            stream.seek(atom.offset + 8 + 9 + 9)
            stream.write(b"\xff")
        self.assertRaises(Problem, repair.run, path)
        rule = {"chapters": {"titles": ["Dawn", "Dusk"], "starts": [0, 1]}, "tags": {"©pub": "Audio"}}
        with patch.dict(repair.RECIPES, {repair.file_hash(path): rule}):
            self.assertEqual(repair.run(path)["status"], "verified")
        self.assertEqual(audio.inspect(path)["metadata"]["publisher"], "Audio")
        self.assertEqual(repair.MP4(path)["----:com.apple.iTunes:ORIGINAL PUBLISHER"], [b"Print"])

    def test_automatic_edition_titles(self):
        p = self.dest / "Orbit.m4b"
        local = audio.inspect(self.recording)["chapters"]
        local[0]["title"] = "Chapter 1"
        tags = dict(repair.MP4(self.recording).tags)
        tags["----:com.apple.iTunes:ASIN"] = [b"B123456789"]
        repair.write_copy(self.recording, p, tags, local, None, True)
        raw = p.read_bytes()
        data = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=2000, chapters=[
            dict(title="El comienzo", startOffsetMs=0, lengthMs=1000),
            dict(title="Replacement", startOffsetMs=1000, lengthMs=1000)])
        with patch("chapters.requests.get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.json.return_value = data
            preview = repair.run(p, dry_run=True, names=True)
            self.assertEqual(p.read_bytes(), raw)
            self.assertEqual(preview["chapters"]["titles"], ["Chapter 1: El comienzo", "Dusk"])
            result = repair.run(p, names=True)
            self.assertTrue(get.call_args.args[0].endswith("/B123456789/chapters"))
        self.assertEqual(result["status"], "verified")
        self.assertEqual(Path(result["backup"]).read_bytes(), raw)
        local[0]["title"] = "Chapter 1: El comienzo"
        self.assertEqual(audio.inspect(p)["chapters"], local)
        self.assertEqual(repair.packet_hash(p), repair.packet_hash(self.recording))

    def test_end_to_end(self):
        self.client.key = "expired"
        rows, _, _ = find(self.client, title="Orbit", source="shelf")
        self.assertTrue(rows[0][0].direct and rows[0][0].named)
        self.assertFalse(rows[0][0].narrator)
        self.assertNotIn(("GET", "/file/Orbit.m4b"), self.calls)
        self.assertEqual(self.calls.count(("HEAD", "/file/Orbit.m4b")), 2)
        self.assertEqual(self.calls.count(("GET", "/api/library")), 1)
        path, report = audio.download(self.client, self.book, self.dest)
        self.assertEqual(path.read_bytes(), self.media)
        self.assertEqual([c["title"] for c in report["chapters"]], ["Dawn", "Dusk"])
        self.assertEqual(report["metadata"]["author"], "Zoë Quinn")
        self.assertRaises(Problem, audio.download, self.client, self.book, self.dest)
        self.assertFalse(list(self.dest.glob("*.part")))
        for p in self.client.cache.iterdir():
            self.assertNotIn("local-test-only", p.read_text())

    def test_repair_backup_and_idempotence(self):
        self.dest.mkdir(exist_ok=True)
        p = self.dest / "Orbit.m4b"
        p.write_bytes(self.media)
        self.assertEqual(repair.run(p, dry_run=True)["status"], "preview")
        self.assertFalse((self.dest / "M4B Originals").exists())
        self.assertEqual(p.read_bytes(), self.media)
        result = repair.run(p)
        self.assertEqual(result["status"], "verified")
        original = Path(result["backup"])
        self.assertEqual(original.read_bytes(), self.media)
        self.assertEqual(repair.packet_hash(original), repair.packet_hash(p))
        self.assertEqual(repair.run(p)["status"], "unchanged")
        self.assertRaises(Problem, repair.run, original)

    def test_repair_wont_overwrite_existing_backup(self):
        backup = self.dest / "M4B Originals" / "Orbit.m4b"
        backup.parent.mkdir(parents=True)
        backup.write_bytes(b"previous original")
        p = self.dest / backup.name
        p.write_bytes(self.media)
        self.assertRaises(Problem, repair.run, p)
        self.assertEqual(p.read_bytes(), self.media)
        self.assertEqual(backup.read_bytes(), b"previous original")

    def test_repair_verifies_cross_volume_original_before_install(self):
        import preferences
        archive = self.dest / "Archive"
        archive.mkdir(parents=True)
        p = self.dest / "Books/Jo/Orbit.m4b"
        p.parent.mkdir(parents=True)
        p.write_bytes(self.media)
        backup = archive / "Jo" / p.name
        prefs = dict(preferences.settings(), originals=str(archive), download=str(self.dest / "Books"))
        with patch("preferences.settings", return_value=prefs), patch("os.link", side_effect=OSError(errno.EXDEV, "")):
            with patch("library.shutil.copyfileobj", return_value=None):
                self.assertRaisesRegex(Problem, "Backup verification failed", repair.run, p)
            self.assertEqual(p.read_bytes(), self.media)
            self.assertFalse(backup.exists())
            result = repair.run(p)
            self.assertEqual(Path(result["backup"]), backup)
            self.assertEqual(backup.read_bytes(), self.media)
            self.assertEqual(repair.packet_hash(backup), repair.packet_hash(p))
            self.assertRaises(FileExistsError, audio.library.link_or_copy, p, backup)
        self.assertRaisesRegex(Problem, "backup", repair.run, backup)

    def test_repair_after_download(self):
        from cli import save
        import wishlist
        wishlist.edit("add", title="Orbit", author=self.book.author)
        from contextlib import redirect_stdout
        from io import StringIO
        with redirect_stdout(StringIO()):
            save(self.client, ID, self.dest, repair=True)
        self.assertFalse(any(row["title"] == "Orbit" for row in wishlist.edit()))
        self.assertEqual((self.dest / "M4B Originals" / "Orbit.m4b").read_bytes(), self.media)
        self.assertEqual(repair.MP4(self.dest / "Orbit.m4b")["stik"], [2])

    def test_cli_download_defaults_to_library_and_protects_other_editions(self):
        import cli
        with patch.object(audio.library, "DESKTOP", self.dest), patch("cli.Client", return_value=self.client), \
             patch("sys.argv", ["m4b", "get", ID, "--repair"]), patch("builtins.print"):
            cli.main()
            path = self.dest / "Audiobooks" / "Zoë Quinn" / "Orbit.m4b"
            self.assertEqual(repair.MP4(path)["stik"], [2])
            self.assertEqual((self.dest / "M4B Originals" / "Zoë Quinn" / path.name).read_bytes(), self.media)
            before = path.read_bytes()
            with self.assertRaisesRegex(Problem, "Already exists"):
                audio.download(self.client, Book("Orbit (Unabridged)", "Zoë Quinn", soul="someone"))
            self.assertEqual(path.read_bytes(), before)

    def test_repair_aborts_on_packet_mismatch(self):
        self.dest.mkdir(exist_ok=True)
        p = self.dest / "Orbit.m4b"
        p.write_bytes(self.media)
        with patch("repair.packet_hash", side_effect=["one", "two"]):
            self.assertRaises(Problem, repair.run, p)
        self.assertEqual(p.read_bytes(), self.media)
        self.assertFalse((self.dest / "M4B Originals").exists())

    def test_safe_speech_inference(self):
        labels = [f"Chapter {i}" for i in range(1,7)]
        cues = ["Opening", "Chapter 1", "Chapter II", "Chapter 3", "Chapter 4", "Epilogue"]
        plan = infer_chapters(labels, cues)
        self.assertEqual(plan["count"],4)
        self.assertEqual(plan["after"], ["Epilogue"])
        self.assertIsNone(infer_chapters(labels, ["Opening"] + cues[1:3]+["noise"]+cues[4:]))
        self.assertIsNone(infer_chapters(["Introduction"]+labels[1:], cues))
        plan = infer_chapters([v.replace("Chapter", "Capítulo") for v in labels],
                              [v.replace("Chapter", "Capítulo").replace("Epilogue","Epílogo") for v in cues])
        self.assertEqual(plan["prefix"], "Capítulo")

    def test_chapter_copy(self):
        self.dest.mkdir(exist_ok=True)
        p = self.dest / "Orbit.m4b"
        p.write_bytes(self.media)
        rule = {"chapters": {"before": ["Opening"], "count": 1, "after": []},
                "tags": {"©nrt": "Sam Lee", "©pub": "Example Books"}, "language": "eng"}
        with patch.dict(repair.RECIPES, {repair.file_hash(p):rule}):
            self.assertEqual(repair.run(p)["status"], "verified")
        r = audio.inspect(p)
        self.assertEqual([c["title"] for c in r["chapters"]], ["Opening","Chapter 1"])
        self.assertEqual(r["metadata"]["language"], "eng")

    def test_bad_transfer(self):
        for mime, payload in [("text/html", self.media), ("audio/mp4", b"X"*len(self.media)),
                              ("audio/mp4", self.media[:1000])]:
            type(self).mime, type(self).payload = mime, payload
            self.assertRaises(Problem, audio.download, self.client, self.book, self.dest)
            self.assertFalse(list(self.dest.glob("*.part")) + list(self.dest.glob("*.m4b")))

    def test_dedicated_audiobook_tags(self):
        tags = {"Narrator": "Sam Lee", "Publisher": "Example Books"}
        with patch("audio.audiobook_tags", return_value=tags):
            report = audio.inspect(self.recording)
        self.assertEqual(report["metadata"]["narrator"], "Sam Lee")
        self.assertEqual(report["metadata"]["publisher"], "Example Books")
        self.assertNotIn("Unknown or missing narrator", report["warnings"])

    def test_truncation(self):
        cut = self.root / "cut.m4b"
        cut.write_bytes(self.media[:len(self.media)//2])
        self.assertRaises(Problem, audio.inspect, cut)

    def test_no_chapters(self):
        path = self.root / "bare.m4b"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.recording), "-map_chapters", "-1",
                        "-c", "copy", "-f", "ipod", str(path)], check=True)
        self.assertIn("No embedded chapters", audio.inspect(path)["warnings"])
