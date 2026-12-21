"""Catch broken handoff links and app versions missing from the changelog."""
import plistlib
import re
from pathlib import Path
from unittest import TestCase
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTests(TestCase):
    def test_local_links_and_headings(self):
        for folder in (ROOT, ROOT / "docs"):
            for page in folder.glob("*.md"):
                for link in re.findall(r"\]\(([^)]+)\)", page.read_text()):
                    url = urlsplit(link)
                    if url.scheme:
                        continue
                    with self.subTest(page=page.name, link=link):
                        target = (page.parent / unquote(url.path)).resolve() if url.path else page
                        self.assertTrue(target.is_relative_to(ROOT) and target.exists())
                        if url.fragment:
                            headings = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                            ids = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                            self.assertIn(unquote(url.fragment), ids)

    def test_latest_changelog_matches_app(self):
        version = plistlib.loads((ROOT / "script/Info.plist").read_bytes())["CFBundleShortVersionString"]
        headings = re.findall(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(), re.M)
        self.assertEqual(headings[0], version)
