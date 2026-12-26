"""Archive discovery and transfer guardrails, using local fixtures only."""
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

import archive_org as archive
import audio
import engine
import fallback
import finder
import net
import network
import preferences
import wishlist
from select_books import Book


def item(ident="orbit", title="Orbit", payload=b"audio"):
    return dict(metadata=dict(identifier=ident, title=title, creator="A. Writer", language="eng",
                mediatype="audio", collection=["librivoxaudio"], date="2025-03-03",
                licenseurl="http://creativecommons.org/publicdomain/mark/1.0/"),
                files=[dict(name="Orbit.M4B", size=str(len(payload)), format="Audiobook",
                            sha1=hashlib.sha1(payload).hexdigest()), dict(name="track.mp3")])


def response(code, body=b"", **headers):
    r = requests.Response()
    r.status_code = code
    r._content, r._content_consumed = body, True
    r.headers.update({"Content-Length": str(len(body)), "Content-Type": "application/octet-stream",
                      "ETag": '"original"', **headers})
    return r


class Archive(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.multiple(preferences, HOME=self.home, CACHE=self.home / "cache"))
        self.enterContext(patch("engine.progress"))
        self.enterContext(patch("book_actions.shortlist", return_value=[]))
        preferences.save_json(self.home / "settings.json", dict(download=str(self.home / "Books")))
        self.client = net.Client()
        self.book = archive.edition("orbit", item())

    def test_one_recording_per_item_and_recording_choice(self):
        rows = [item(), item("second", "Orbit (version 2)"), item("extra", "Orbit: Return")]
        hits = [row["metadata"] for row in rows]
        results = dict(response=dict(numFound=5, docs=[hits[0], *hits, item("skip", "Orbit Collection")["metadata"]]))
        with patch.object(self.client, "read", side_effect=[results, *rows]) as read:
            for _ in range(2):
                groups, hidden, more = finder.find(self.client, title="Orbit NOT collection",
                    author="Writer", source="archive", show_all=True)
                self.assertEqual((len(groups), hidden, more), (2, 0, False))
                self.assertEqual([b.title for b in groups[0]], ["Orbit", "Orbit"])
                self.assertEqual(groups[1][0].title, "Orbit: Return")
                self.assertEqual({b.edition for b in groups[0]}, {"", "version 2"})
                self.assertEqual(len({b.release for b in groups[0]}), 2)
                self.assertEqual(len({b.path for b in groups[0]}), 2)
            self.assertEqual(read.call_count, 4)
            params = parse_qs(urlsplit(read.call_args_list[0].args[0]).query)
            self.assertEqual(params["rows"], ["10"])
            self.assertIn('creator:("Writer")', params["q"][0])
            self.assertNotIn("NOT", params["q"][0])
        for b in groups[0]:
            self.assertTrue(b.single_m4b and b.release.startswith("ia-"))
            self.assertEqual((b.lang, finder.provider_id(b)), ("English", "archive"))
            self.assertNotIn("2025", str(b.reported))
            finder.remember(self.client, b)
            self.assertEqual(finder.lookup(self.client, b.release), b)
        self.assertFalse(Book(title="Legacy").archive)

    def test_bounded_lookups_and_source_failure(self):
        rows = [item(f"v{i}") for i in range(11)]
        hits = dict(response=dict(numFound=11, docs=[r["metadata"] for r in rows]))
        with patch.object(self.client, "read", side_effect=[hits, *rows]) as read:
            groups, _, more = finder.find(self.client, source="archive", title="Orbit", show_all=True)
            self.assertEqual((read.call_count, len(groups[0]), more), (6, 5, True))
        other = Book("Orbit", shelf="other", direct="direct")
        with patch("archive_org.search", side_effect=net.Problem("offline")) as search, \
                patch("shelf.library", return_value=[other]), patch("shelf.enrich"):
            finder.find(self.client, source="shelf", title="Orbit")
            search.assert_not_called()
            groups, _, _ = finder.find(self.client, source=["archive", "shelf"], title="Orbit")
            self.assertEqual(groups, [[other]])
            self.assertEqual(self.client.unavailable, {"archive": "offline"})
        self.assertNotIn('OR *:*', archive.query([("", 'Orbit" OR *:*')]))

    def test_require_public_audio_and_one_safe_file(self):
        for fields in (dict(licenseurl=None), dict(licenseurl="https://example.org/publicdomain/"),
                       dict(rights="All rights reserved"), dict(mediatype="texts"), dict(collection="other"),
                       dict(identifier="wrong"), {"access-restricted-item": "true"}):
            record = item()
            record["metadata"].update(fields)
            self.assertIsNone(archive.edition("orbit", record))
        for fields in (dict(private="true"), dict(size="0"), dict(size=""), dict(sha1="bad"),
                       dict(name="../x.m4b"), dict(name="a%2fb.m4b"), dict(name="sub/f.m4b"),
                       dict(name="bad\\name.m4b"), dict(name="track.mp3"), dict(license="unknown")):
            record = item()
            record["files"][0].update(fields)
            self.assertIsNone(archive.edition("orbit", record))
        self.assertIsNone(archive.edition("orbit", dict(item(), is_dark=True)))
        record = item()
        record["files"].append(dict(name="another.m4b", size=55))
        self.assertIsNone(archive.edition("orbit", record))
        record = item()
        record["metadata"]["licenseurl"] = "https://creativecommons.org/licenses/publicdomain/"
        self.assertTrue(archive.edition("orbit", record))

    def test_redirects_preserve_the_selected_file_and_range(self):
        url = "https://ia601234.us.archive.org/12/items/orbit/Orbit.M4B"
        self.client.media_range = (2, '"original"')
        with patch.object(self.client.session, "request", side_effect=[
                response(302, Location=url), response(206, b"dio")]) as get:
            with archive.open_file(self.client, self.book, "GET") as r:
                self.assertEqual(r.status_code, 206)
            self.assertEqual(get.call_args.args[1], url)
            for call in get.call_args_list:
                self.assertFalse(call.kwargs["allow_redirects"])
                self.assertEqual(call.kwargs["headers"]["Range"], "bytes=2-")
                self.assertEqual(call.kwargs["headers"]["If-Range"], '"original"')
        for target in (url.replace("https:", "http:"), url.replace(".org", ".org.evil.test"),
                       url.replace("orbit/", "other/"), url + "?token=x", "https://archive.org/login"):
            with patch.object(self.client.session, "request", return_value=response(302, Location=target)) as get:
                self.assertRaises(net.Problem, archive.open_file, self.client, self.book, "GET")
                get.assert_called_once()
        with patch.object(self.client.session, "request", return_value=response(302, Location=url)) as get:
            self.assertRaises(net.Problem, archive.open_file, self.client, self.book, "GET")
            self.assertEqual(get.call_count, 4)

    def test_cooldown_survives_restart_and_does_not_block_bay(self):
        limited = response(429, **{"Retry-After": "42"})
        with patch.object(self.client.session, "request", return_value=limited):
            self.assertRaisesRegex(net.Problem, "429", self.client.request, self.book.direct)
        with patch("requests.Session.request") as get:
            self.assertEqual(network.probe("Internet Archive")["state"], "Waiting")
            self.assertRaisesRegex(net.Problem, "429", net.Client().request, self.book.direct)
            get.assert_not_called()
            self.assertIsNone(net.Client().cooldown("bay"))

    def test_interruption_resumes_only_with_a_matching_validator(self):
        self.client.workspace = self.home / "job"
        tmp = self.home / "target"
        first = response(200, b"audio")
        first.iter_content = lambda _: iter([b"au", b"dio"])

        def interrupt(_):
            raise InterruptedError

        wrong = response(206, b"dio", **{"Content-Range": "bytes 2-4/5", "ETag": '"changed"'})
        right = response(206, b"dio", **{"Content-Range": "bytes 2-4/5"})
        with patch.object(self.client, "read", return_value=item()), \
             patch.object(self.client.session, "request", side_effect=[first, wrong, right]) as get:
            self.assertRaises(InterruptedError, audio.receive, self.client, self.book, tmp, interrupt)
            with self.assertRaisesRegex(net.Problem, "changed during resume"):
                audio.receive(self.client, self.book, tmp, lambda _: None)
            self.assertFalse(tmp.exists())
            audio.receive(self.client, self.book, tmp, lambda _: None)
            self.assertEqual(get.call_args.kwargs["headers"]["Range"], "bytes=2-")
            self.assertEqual(tmp.read_bytes(), b"audio")

    def test_recheck_rights_and_reset_invalid_checkpoint(self):
        self.client.workspace = self.home / "job"
        tmp = self.home / "target"

        def receive(b):
            audio.receive(self.client, b, tmp, lambda _: None)

        with patch.object(self.client, "read", return_value=item()) as meta, \
                patch.object(self.client.session, "request", return_value=response(200, b"other")) as get:
            self.assertRaisesRegex(net.Problem, "checksum", receive, self.book)
            self.assertFalse(tmp.exists())
            meta.return_value = dict(item(), is_dark=True)
            self.assertRaisesRegex(net.Problem, "changed", receive, self.book)
            meta.return_value = item(payload=b"other")
            self.assertRaisesRegex(net.Problem, "changed", receive, self.book)
            get.assert_called_once()
            meta.return_value = item()
            get.return_value = response(200, b"audio")
            receive(self.book)
            self.assertEqual(tmp.read_bytes(), b"audio")
            tmp.unlink()
            meta.return_value = item("other")
            receive(archive.edition("other", meta.return_value))
            self.assertEqual(len(list(self.client.workspace.glob("*.part"))), 2)
            self.assertEqual(get.call_count, 3)

    def test_manual_only_even_with_exact_titles(self):
        row = engine.offer(self.book, 0)
        self.assertIsNone(wishlist.recommend([self.book], [row], "Orbit", "A. Writer"))
        self.assertEqual(list(fallback.routes(self.book)), [])
        with patch("audio.download", side_effect=net.Stalled("timeout")), patch("finder.find") as search:
            self.assertRaises(net.Stalled, fallback.download, self.client, self.book)
            search.assert_not_called()
        wish, = wishlist.edit("add", title="Orbit", author="A. Writer")
        with patch("archive_org.search") as search:
            result = engine.run(dict(action="find", query="Orbit", field="title", expanded=True,
                                     queue=True, wishID=wish["id"], author="A. Writer", sources=["archive"]))
            self.assertFalse(result["books"])
            search.assert_not_called()
        for title in ("Other", "Orbit_librivox", ""):
            report = dict(metadata=dict(title=title, author="A. Writer"), warnings=[])
            self.assertFalse(wishlist.fulfill(self.book, report))
            self.assertTrue(report["warnings"])
        self.assertEqual(wishlist.edit()[0]["id"], wish["id"])
