import hashlib
from io import BytesIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from mutagen.mp4 import MP4
import requests

import audio
import covers
import repair


def jpeg(size):
    stream = BytesIO()
    Image.new("RGB", size, "navy").save(stream, "JPEG")
    return stream.getvalue()


class Covers(unittest.TestCase):
    def setUp(self):
        self.tags = {"©nam": ["Orbit"], "©ART": ["Zoë Quinn"], "©nrt": ["Sam Lee"]}
        self.pic = jpeg((1250,1250))

    def test_large_or_multiple_pictures_are_kept(self):
        with patch("covers.fetch") as get:
            for images in [[self.pic], [jpeg((360,360))]*2]:
                self.assertIsNone(covers.upgrade(dict(self.tags, covr=images), 6000))
            get.assert_not_called()

    def test_size_quality_and_digest(self):
        old = jpeg((500,500))
        row = dict(title="Orbit", author="Zoë Quinn", narrator="Sam Lee", seconds=6000,
                   url="https://m.media-amazon.com/images/I/x.jpg", sha256=hashlib.sha256(self.pic).hexdigest())
        with patch("covers.KNOWN", [row]), patch("covers.fetch",return_value=self.pic) as get:
            self.assertEqual(covers.upgrade(dict(self.tags,covr=[old]),6000),self.pic)
            get.assert_called_once_with(row["url"])
            get.return_value = jpeg((1350,1350))
            self.assertIsNone(covers.upgrade(self.tags,6000))
        with patch("covers.options",return_value=[("url", None)]):
            for data in (b"<html>", jpeg((500,500)), jpeg((500,1350)), self.pic[:200]):
                with patch("covers.fetch",return_value=data):
                    self.assertIsNone(covers.upgrade(dict(self.tags,covr=[old]),6000))

    def test_private_jacket_is_local_and_hash_checked(self):
        digest = hashlib.sha256(self.pic).hexdigest()
        with tempfile.TemporaryDirectory() as tmp, patch("preferences.CACHE", Path(tmp)), \
                patch("book_metadata.work", return_value=dict(cover_sha256=digest)), \
                patch("covers.discover", return_value=[]), patch("covers.fetch") as fetch:
            path = Path(tmp)/f"cover-{digest}.jpg"
            self.assertIsNone(covers.upgrade(self.tags, 6000))
            path.write_bytes(jpeg((1100, 1100)))
            self.assertIsNone(covers.upgrade(self.tags, 6000))
            path.write_bytes(self.pic)
            self.assertEqual(covers.upgrade(self.tags, 6000), self.pic)
            fetch.assert_not_called()

    def test_edition_search_checks_narrator_timing_and_tags(self):
        art = "https://m.media-amazon.com/images/I/x.jpg"
        row = dict(title="Orbit", authors=[dict(name="Zoë Quinn")], asin="B012345678",
                   runtime_length_min=100, narrators=[dict(name="Sam Lee")], image=art)
        def query(url,**kwargs):
            if "audible." in url:return {"products":[row]}
            if "audnex." in url:return row
            return {}
        with patch("covers.lookup", side_effect=query), patch("covers.fetch",return_value=self.pic):
            self.assertEqual(covers.upgrade(self.tags,6000),self.pic)
            self.assertIsNone(covers.upgrade(self.tags,6500))
            self.assertIsNone(covers.upgrade({**self.tags,"©nrt":["Don Ray"]},6000))
            self.assertIsNone(covers.upgrade({**self.tags,"©ART":["Wrong"]},6000))

    def test_open_library_and_transient_error(self):
        data = dict(docs=[dict(title="Orbit",author_name=["Someone Else"],cover_i=5),
                          dict(title="Orbit",author_name=["Zoe Quinn"],cover_i=7)])
        with patch("covers.lookup",return_value=data),patch("covers.fetch",return_value=self.pic) as get:
            self.assertEqual(covers.upgrade(self.tags,6000),self.pic)
            get.assert_called_once_with("https://covers.openlibrary.org/b/id/7-L.jpg")
        with patch("covers.fetch", side_effect=requests.Timeout):
            self.assertIsNone(covers.upgrade(self.tags,6000))

    def test_jacket_alias_must_belong_to_a_single_author(self):
        row = dict(title="Orbit", author_name=["Z. Quinn"], author_alternative_name=["Zoë Quinn"], cover_i=7)
        with patch("covers.lookup", return_value={"docs": [row]}), patch("covers.fetch", return_value=self.pic):
            self.assertEqual(covers.upgrade(self.tags, 6000), self.pic)
            row["author_name"].append("A. Lee")
            self.assertIsNone(covers.upgrade(self.tags, 6000))

    def test_redirect_limit_and_untrusted_hosts(self):
        with patch("covers.requests.get") as get:
            self.assertFalse(covers.fetch("https://example.com/cover"))
            get.assert_not_called()
            resp = get.return_value.__enter__.return_value
            resp.is_redirect = True
            resp.headers = {"Location":"https://example.com/art.jpg"}
            self.assertFalse(covers.fetch("https://covers.openlibrary.org/b/id/7-L.jpg"))
            get.assert_called_once()

    def test_existing_backup_and_audio_survive_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"Orbit.m4b"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","sine=duration=1",
                            "-metadata","title=Orbit","-metadata","artist=Zoe Quinn",
                            "-f","ipod",str(p)],check=True)
            repair.run(p)
            original = p.parent/"M4B Originals"/p.name
            old = original.read_bytes()
            before = p.read_bytes()
            with patch("covers.options",return_value=[("url", None)]),patch("covers.fetch",return_value=self.pic):
                result = repair.run(p,artwork=True)
                self.assertEqual(repair.run(p,artwork=True)["status"],"unchanged")
            self.assertEqual(result["tags"],["covr"])
            self.assertEqual(before, Path(result["backup"]).read_bytes())
            self.assertEqual(original.read_bytes(),old)
            self.assertEqual(MP4(p).tags["covr"][0], self.pic)
            self.assertTrue(audio.inspect(p)["metadata"]["cover"])
            self.assertEqual(repair.packet_hash(original),repair.packet_hash(p))
