import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import cli
import engine
import finder
import library
import preferences
import search_query
import tui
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

    def test_only_matching_work_and_title_only_wishes_leave_the_list(self):
        wishlist.edit("add", title="Orbit")
        wishlist.edit("add", title="Orbit", author="Another Writer")
        wishlist.edit("add", title="Orbit II", author="A Writer")
        book = replace(self.book, title="05 Órbit (read by Jo)")
        self.assertEqual(len(wishlist.fulfill(book, {"metadata": {}})), 2)
        self.assertEqual(wishlist.fulfill(book, {"metadata": {}}), [])
        self.assertEqual([(w["title"], w["author"]) for w in wishlist.edit()],
                         [("Orbit", "Another Writer"), ("Orbit II", "A Writer")])

    def test_simultaneous_completions_do_not_restore_or_drop_other_wishes(self):
        books = [Book(f"Book {i}", "Writer") for i in range(8)]
        for book in books:
            wishlist.edit("add", title=book.title)
        with ThreadPoolExecutor(max_workers=4) as pool:
            removed = list(pool.map(lambda b: wishlist.fulfill(b, {"metadata": {}}), books))
        self.assertEqual([len(ids) for ids in removed], [1] * len(books))
        self.assertEqual([w["title"] for w in wishlist.edit()], ["Orbit"])

    def test_batch_needs_verified_release_and_matching_library_file(self):
        book = replace(self.book, release="c"*40)
        path = library.destination(book)
        queue = self.home/"queue.json"
        item = dict(stage="completed", id=book.release, path=str(path), status="Saved and verified")
        with patch("book_actions.shortlist", return_value=[book]):
            queue.write_text(json.dumps(dict(items=[item])))
            self.assertTrue(wishlist.edit())
            path.parent.mkdir(parents=True)
            path.write_bytes(b"existing")
            for change in (dict(stage="failed"), dict(id="different"), dict(path="other"), dict(status="Saved")):
                queue.write_text(json.dumps(dict(items=[dict(item, **change)])))
                self.assertTrue(wishlist.edit())
            queue.write_text(json.dumps(dict(items=[item])))
            self.assertEqual(wishlist.edit(), [])
            self.assertEqual(path.read_bytes(), b"existing")

    def test_wishlist_error_does_not_fail_verified_download(self):
        path = self.home/"wishlist.json"
        path.write_text("{")
        report = dict(metadata={}, warnings=[])
        self.assertEqual(wishlist.fulfill(self.book, report), [])
        self.assertIn("wishlist", report["warnings"][0])
        self.assertEqual(path.read_text(), "{")

    def test_verified_engine_transfer_only_after_final_inspection(self):
        item, = wishlist.edit()
        path = self.home/"Orbit.m4b"
        path.write_bytes(b"file")
        report = dict(metadata={"author": self.book.author, "narrator": None}, warnings=[],
                      chapters=[], duration=50, codec="aac", kbps=128)
        request = dict(action="get", id=0, ticket=self.page([self.book])["ticket"])
        with patch("fallback.download", return_value=(path, report)), patch("book_actions.fix") as fix:
            fix.side_effect = Problem("repair skipped")
            self.assertFalse(engine.run(request)["removedWishIDs"])
            self.assertTrue(wishlist.edit())
            fix.side_effect = None
            with patch("audio.inspect", side_effect=Problem("incomplete")):
                self.assertRaises(Problem, engine.run, request)
            self.assertTrue(wishlist.edit())
            with patch("audio.inspect", return_value=report):
                self.assertFalse(engine.run(dict(action="check", path=str(path)))["removedWishIDs"])
                self.assertTrue(wishlist.edit())
                self.assertEqual(engine.run(request)["removedWishIDs"], [item["id"]])
        self.assertFalse(wishlist.edit())

    def test_cli_join_and_tui_reinspection(self):
        joined = replace(self.book, parts=3)
        path = self.home/"Orbit.m4b"
        info = dict(metadata={"author": "A. Writer", "narrator": None, "language": "eng"}, codec="aac", kbps=128, chapters=[], warnings=[])
        with patch("cli.lookup", return_value=joined), patch("fallback.download", return_value=(path, info)), \
             patch("cli.print_report"), patch("builtins.print"):
            cli.save(Client(), "id", self.home)
        self.assertFalse(wishlist.edit())
        wishlist.edit("add", title="Orbit")
        with patch("tui.message"), patch("audio.inspect", return_value=info):
            tui.process(None, path, False)
            self.assertTrue(wishlist.edit())
            tui.process(None, path, False, joined=info, downloaded=joined)
            self.assertFalse(wishlist.edit())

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

    def test_queue_checks_for_conflicting_authors_beyond_five_works(self):
        unknowns = [replace(self.book, author="", release=str(i)) for i in range(4)]
        listings = [self.book, *unknowns, replace(self.book, author="B. Writer")]
        request = dict(action="find", query="Orbit", field="title", sources=["shelf"],
                       expanded=False, queue=True, literal=True)
        with patch("shelf.library", return_value=listings), patch("engine.progress"):
            result = engine.run(request)
        self.assertEqual(len(result["books"]), 6)
        self.assertIsNone(result["recommendedID"])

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
