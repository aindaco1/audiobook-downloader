import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import engine
import finder
import preferences
import search_query
import wishlist
from net import Client, Problem, Stalled
from select_books import Book, matches


class Searches(unittest.TestCase):
    def setUp(self):
        self.library = [Book("Crime and Punishment", "Fyodor Dostoevsky"), Book("True Crime", "Joe"),
                        Book("The Old Man and the Sea", "Ernest Hemingway"), Book("Crime Scene", "Mollie Hemingway")]
        self.enterContext(patch("shelf.library", return_value=self.library))

    def results(self, title="", author=""):
        groups, _, _ = finder.find(Client(), title=title, author=author, source="shelf")
        return {b.title for group in groups for b in group}

    def test_discovery_normalizes_case_spacing_and_accents(self):
        self.assertEqual(self.results("crÍme...   PUnishment"), {"Crime and Punishment"})
        self.assertEqual(len(self.results(author="   hÉmINGway  ")), 2)
        self.assertEqual(self.results(author="ErneStHEMINGWAY"), {"The Old Man and the Sea"})
        self.assertEqual(self.results(author="Ern. Hem"), {"The Old Man and the Sea"})
        self.assertEqual(self.results("crimeandpunishment"), {"Crime and Punishment"})
        self.assertEqual(self.results("crimepunishment"), {"Crime and Punishment"})
        self.assertEqual(self.results("C R I M E"), {"Crime Scene", "Crime and Punishment", "True Crime"})
        self.assertFalse(self.results("it"))
        self.assertFalse(matches(Book("Hemingway", "Joe"), "Hemingway", ""))

    def test_grouping_quotes_and_negation(self):
        self.assertEqual(self.results('(crime OR "old man") NOT (true OR scene)'), {"Crime and Punishment", "The Old Man and the Sea"})
        self.assertEqual(self.results('true OR crime AND punishment'), {"True Crime", "Crime and Punishment"})
        self.assertFalse(self.results('"crime punishment"'))
        self.assertEqual(self.results('"Crime and Punishment"'), {"Crime and Punishment"})
        self.assertEqual(self.results(author="HEMINGWAY not mollie"), {"The Old Man and the Sea"})
        self.assertEqual(self.results(author="(dostoevsky OR Hemingway) AND NOT Ernest"), {"Crime Scene", "Crime and Punishment"})

    def test_providers_never_receive_operator_syntax(self):
        with patch("bay.search", return_value=(self.library, False)) as bay:
            groups, _, _ = finder.find(Client(), source="bay", title='(crime OR "old man") NOT true')
            self.assertEqual(len(groups), 3)
            self.assertEqual([call.args[2] for call in bay.call_args_list], ["crime", "old man"])

    def test_invalid_queries_do_not_send_requests(self):
        for title in ('"open', "crime AND", "NOT thriller", "crime OR NOT cat", "crime OR (cat", "a OR b OR c OR d OR e OR f OR g"):
            with self.subTest(title=title), self.assertRaises(Problem):
                search_query.plans("", title)


class Wishlist(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(preferences, "HOME", self.home))
        self.enterContext(patch.object(preferences, "CACHE", self.home/"cache"))
        self.book = Book("Orbit", "A. Writer", lang="English", files=["Orbit.m4b"], direct="https://example.org/")
        self.enterContext(patch("book_actions.shortlist", return_value=[self.book, replace(self.book, author="A Writer")]))
        (self.home/"settings.json").write_text(json.dumps({"download": str(self.home)}))

    def test_first_use_deduplicates_without_losing_editions_and_clear_stays_empty(self):
        item, = wishlist.edit()
        self.assertTrue(item["cached"])
        self.assertEqual(len(engine.run(dict(action="saved", wish=item["id"]))["books"]), 2)
        self.assertEqual(len(wishlist.edit("add", title=" órbit ", author="a writer")), 1)
        self.assertEqual(len(wishlist.edit("add", title="Next")), 2)
        self.assertEqual(wishlist.edit("remove", ident=item["id"])[0]["title"], "Next")
        self.assertNotIn("example.org", (self.home/"wishlist.json").read_text())
        self.assertEqual(wishlist.edit("clear"), [])
        self.assertEqual(wishlist.edit(), [])
        self.assertRaises(Problem, wishlist.edit, "add", title="...")

    def test_bad_list_is_not_overwritten(self):
        path = self.home/"wishlist.json"
        path.write_text("{")
        self.assertRaises(Problem, wishlist.edit, "add", title="Book")
        self.assertEqual(path.read_text(), "{")

    def page(self, books, **kwargs):
        request = dict(action="find", query="Orbit", page=1, expanded=False, queue=True, field="title")
        with patch("finder.find", return_value=([books], 0, False)):
            return engine.run(dict(request, **kwargs))

    def test_queue_requires_unambiguous_exact_single_book_and_prefers_english(self):
        es = replace(self.book, lang="Spanish", chapters="12", named=True)
        named = replace(self.book, chapters="8", named=True)
        other = replace(named, author="B. Writer")
        self.assertEqual(self.page([es, self.book, named])["recommendedID"], 2)
        self.assertEqual(self.page([es])["recommendedID"], 0)
        self.assertEqual(self.page([named, other], author="B Writer")["recommendedID"], 1)
        self.assertIsNone(self.page([named, other])["recommendedID"])
        self.assertIsNone(self.page([named], queue=False)["recommendedID"])
        for fields in (dict(title="Orbit Stories"), dict(bundle=True), dict(chapters="0"), dict(parts=4),
                       dict(lang="German"), dict(files=["1.m4b", "2.m4b"])):
            self.assertIsNone(self.page([replace(self.book, **fields)])["recommendedID"])

    def test_only_soulseek_transfer_stalls_are_retryable(self):
        book = replace(self.book, soul="peer", path="Orbit.m4b", direct="")
        for b in (book, self.book):
            page = self.page([b])
            request = dict(action="get", id=0, ticket=page["ticket"])
            with patch("fallback.download", side_effect=Problem("Bad credentials")):
                self.assertRaises(Problem, engine.run, request)
            with patch("fallback.download", side_effect=Stalled("Timed out")):
                if b.soul:
                    self.assertTrue(engine.run(request)["networkStall"])
                else:
                    self.assertRaises(Stalled, engine.run, request)
