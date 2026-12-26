import csv
import json
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from mutagen.mp4 import MP4

import book_metadata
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
        self.book = Book("Orbit", "A. Writer", lang="English", files=["Orbit.m4b"], size=100, direct="https://example.org/")
        self.enterContext(patch("book_actions.shortlist", return_value=[self.book, replace(self.book, author="A Writer")]))
        (self.home/"settings.json").write_text(json.dumps({"download": str(self.home)}))

    def test_first_use_deduplicates_without_losing_editions_and_clear_stays_empty(self):
        item, = wishlist.edit()
        self.assertTrue(item["cached"])
        self.assertEqual(len(engine.run(dict(action="saved", wish=item["id"]))["books"]), 2)
        self.assertEqual(len(wishlist.edit("add", title=" órbit ", author="a writer")), 1)
        self.assertEqual(len(wishlist.edit("add", title="Next", author="Writer")), 2)
        self.assertEqual(wishlist.edit("remove", ident=item["id"])[0]["title"], "Next")
        self.assertNotIn("example.org", (self.home/"wishlist.json").read_text())
        self.assertEqual(wishlist.edit("clear"), [])
        self.assertEqual(wishlist.edit(), [])
        self.assertRaises(Problem, wishlist.edit, "add", title="...", author="Writer")

    def test_author_alias_shares_folder_and_wish_without_invalidating_saved_ids(self):
        name, alias = "Fyodor Dostoevsky", "Fyodor Dostoyevsky"
        title = "The Brothers Karamazov"
        old = wishlist.entry(title, alias)
        preferences.save_json(self.home/"wishlist.json", [old])
        wish, = wishlist.edit("add", title=title, author=name)
        self.assertEqual(wish["id"], old["id"])
        self.assertTrue(wishlist.pending(old["id"], title, alias))
        book = Book(title, name)
        self.assertEqual(wishlist.fulfill(book, {"metadata": {}}), [old["id"]])
        for byline in (name, alias, "Dostoyevsky, Fyodor"):
            self.assertEqual(library.destination(replace(book, author=byline)), self.home/name/(title+".m4b"))
        wish, = wishlist.edit("add", title="Demons", author=alias)
        self.assertEqual(wish["author"], name)
        self.assertEqual(library.author_name("Alex Dostoyevsky"), "Alex Dostoyevsky")

    def test_bad_list_is_not_overwritten(self):
        path = self.home/"wishlist.json"
        path.write_text("{")
        self.assertRaises(Problem, wishlist.edit, "add", title="Book", author="Writer")
        self.assertEqual(path.read_text(), "{")

    def test_template_creates_only_headers_and_never_replaces_a_file(self):
        path = self.home / "Wishlist Template.csv"
        request = dict(action="wishlist", command="template", path=str(path))
        self.assertNotIn("wishes", engine.run(request))
        self.assertEqual(path.read_text(), "title,author\n")
        self.assertFalse((self.home / "wishlist.json").exists())
        self.assertEqual(engine.run(dict(request, command="import"))["addedWishIDs"], [])
        path.write_text("mine")
        self.assertRaises(Problem, engine.run, request)
        self.assertEqual(path.read_text(), "mine")

    def test_cli_add_and_remove_use_separate_title_and_id(self):
        with patch("sys.argv", ["m4b", "wishlist", "add", "Next", "--author", "Writer"]), patch("builtins.print"):
            cli.main()
        ident = wishlist.work_id("Next", "Writer")
        self.assertIn(ident, [row["id"] for row in wishlist.edit()])
        with patch("sys.argv", ["m4b", "wishlist", "remove", ident]), patch("builtins.print"):
            cli.main()
        self.assertEqual([row["title"] for row in wishlist.edit()], ["Orbit"])

    def test_author_required_and_legacy_wishes_can_be_corrected(self):
        state = self.home / "wishlist.json"
        ident = wishlist.work_id("Orbit", "")
        state.write_text(json.dumps([dict(id=ident, title="Orbit", author="")]))
        for author in ("", "  ", "Unknown author", "?"):
            with self.assertRaisesRegex(Problem, "author"):
                wishlist.update("add", title="Orbit", author=author)
        self.assertEqual(wishlist.edit()[0]["author"], "")
        self.assertFalse(wishlist.fulfill(self.book, {"metadata": {}}))
        request = dict(action="wishlist", command="add", title="Orbit", author=self.book.author, wish=ident)
        self.assertRaises(Problem, engine.run, dict(request, title="Elsewhere"))
        result = engine.run(request)
        new = wishlist.edition_entry(self.book)["id"]
        self.assertEqual(result["addedWishIDs"], [new])
        self.assertEqual([w["id"] for w in result["wishes"]], [new])
        self.assertRaises(Problem, engine.run, request)
        self.assertEqual(wishlist.update("add", title="Orbit", author=self.book.author)["addedWishIDs"], [])
        self.assertEqual(wishlist.fulfill(self.book, {"metadata": {}}), [new])
        self.assertEqual(wishlist.update("add", title="Orbit", author=self.book.author)["addedWishIDs"], [new])

    def test_csv_round_trip_and_completed_rows_are_not_imported_again(self):
        source = self.home / "input.csv"
        source.write_text('\ufefftitle,author\r\n\n"First, ""Last""",Zoë Quinn\r\nOrbit,A Writer\n'
                          'First Last,Zoe Quinn\nAnother,Writer\n')
        request = dict(action="wishlist", command="import", path=str(source))
        result = engine.run(request)
        self.assertEqual(result["message"], "Added 2 · Skipped 2 duplicates")
        self.assertEqual(len(result["wishes"]), 3)
        self.assertCountEqual(result["addedWishIDs"], [w["id"] for w in result["wishes"] if w["title"] != "Orbit"])
        self.assertEqual(engine.run(request)["addedWishIDs"], [])
        self.assertEqual(engine.run(request)["wishes"], result["wishes"])
        item = wishlist.edition_entry(self.book)
        with patch("wishlist.time.time", return_value=100):
            self.assertEqual(wishlist.fulfill(self.book, {"metadata": {}}), [item["id"]])
        self.assertFalse(wishlist.fulfill(self.book, {"metadata": {}}))
        result = engine.run(request)
        self.assertEqual(result["message"], "Added 0 · Skipped 4 duplicates")
        self.assertEqual(result["completedWishes"][0]["completedAt"], 100)
        self.assertEqual(result["completedWishes"][0]["author"], "A. Writer")
        output = self.home / "active.csv"
        with patch("sys.argv", ["m4b", "wishlist", "export", str(output)]), patch("builtins.print"):
            cli.main()
        with output.open(newline="") as stream:
            self.assertEqual(list(csv.reader(stream)), [["title", "author"], ["Another", "Writer"],
                                                        ['First, "Last"', "Zoë Quinn"]])
        original = output.read_bytes()
        self.assertRaises(Problem, wishlist.update, "export", path=output)
        self.assertEqual(output.read_bytes(), original)
        self.assertEqual(wishlist.edit("clear"), [])
        self.assertEqual(wishlist.update()["completedWishes"], result["completedWishes"])
        with patch("sys.argv", ["m4b", "wishlist", "import", str(output)]), patch("builtins.print"):
            cli.main()
        self.assertEqual(wishlist.edit(), result["wishes"])
        self.assertEqual(engine.run(dict(action="wishlist", command="clearCompleted"))["completedWishes"], [])
        self.assertEqual(wishlist.edit(), result["wishes"])
        self.assertFalse(wishlist.update()["completedWishes"])

    def test_long_csv_title_keeps_the_list_readable_and_exportable(self):
        (self.home / "Writer").mkdir()
        title = "A" * 400
        source = self.home / "input.csv"
        source.write_text(f"title,author\n{title},Writer\n")
        rows = wishlist.edit("import", path=source)
        self.assertEqual(len(rows), 2)
        self.assertEqual(wishlist.edit(), rows)
        output = self.home / "export.csv"
        wishlist.update("export", path=output)
        self.assertIn(title, output.read_text())

    def test_csv_is_validated_before_merge_and_bad_history_is_preserved(self):
        wishlist.edit()
        state = self.home / "wishlist.json"
        old = state.read_bytes()
        path = self.home / "input.csv"
        for bad in (',Writer', 'Book,', 'Book,  ', 'Book,Unknown author', 'Incomplete', 'Too,many,columns',
                    '"unclosed,quote', 'x'*401 + ',Writer'):
            path.write_text("title,author\nGood,Writer\n" + bad)
            with self.subTest(row=bad), self.assertRaisesRegex(Problem, "line 3"):
                wishlist.update("import", path=path)
            self.assertEqual(state.read_bytes(), old)
        for bad in (b"author,title\nWriter,Title", b"title,author\nA,\xff", b""):
            path.write_bytes(bad)
            self.assertRaises(Problem, wishlist.update, "import", path=path)
            self.assertEqual(state.read_bytes(), old)
        bad = json.dumps([dict(wishlist.edition_entry(self.book), completedAt="no")])
        state.write_text(bad)
        self.assertRaises(Problem, wishlist.edit, "clearCompleted")
        self.assertEqual(state.read_text(), bad)

    def test_newest_first_and_concurrent_import_never_reactivates_a_completion(self):
        source = self.home / "wishes.csv"
        source.write_text("title,author\nOrbit,A Writer\nExtra,Writer\n")
        wishlist.edit("add", title="Next", author="Writer")
        with patch("wishlist.time.time", return_value=50):
            wishlist.fulfill(Book("Next", "Writer"), {"metadata": {}})
        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = pool.submit(wishlist.update, "import", path=source)
            wishlist.fulfill(self.book, {"metadata": {}})
            pending.result()
        self.assertEqual([r["title"] for r in wishlist.edit()], ["Extra"])
        self.assertEqual([r["title"] for r in wishlist.update()["completedWishes"]], ["Orbit", "Next"])
        self.assertEqual(len(wishlist.edit("add", title="Orbit", author="A. Writer")), 2)
        self.assertEqual(len(wishlist.update()["completedWishes"]), 1)

    def test_only_matching_work_leaves_the_list(self):
        wishlist.edit("add", title="Orbit", author="Another Writer")
        wishlist.edit("add", title="Orbit II", author="A Writer")
        book = replace(self.book, title="05 Órbit (read by Jo)")
        self.assertEqual(len(wishlist.fulfill(book, {"metadata": {}})), 1)
        self.assertEqual(wishlist.fulfill(book, {"metadata": {}}), [])
        self.assertEqual([(w["title"], w["author"]) for w in wishlist.edit()],
                         [("Orbit", "Another Writer"), ("Orbit II", "A Writer")])

    def tagged_file(self, name="Series Book 2 - Old Title.m4b"):
        path = self.home / self.book.author / name
        path.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1",
                        "-metadata", "title=Orbit", "-metadata", "artist=A. Writer",
                        "-f", "ipod", path], check=True)
        return path

    def test_saved_title_fulfills_a_series_listing_and_respects_author_and_subtitle(self):
        wishlist.edit("add", title="Orbit", author="Other")
        wishlist.edit("add", title="Orbit: Second Flight", author=self.book.author)
        selected = replace(self.book, title="Series Book 2 - Old Title")
        report = dict(metadata=dict(title="Orbit", author="A Writer"), warnings=[])
        self.assertEqual(wishlist.fulfill(selected, report), [wishlist.edition_entry(self.book)["id"]])
        self.assertEqual(wishlist.fulfill(selected, report), [])
        self.assertEqual(len(wishlist.edit()), 2)

    def test_history_needs_an_existing_verified_file_and_matches_its_tags(self):
        path = self.tagged_file()
        record = engine.report(path)
        self.assertEqual(record["verifiedBytes"], 0)
        job = dict(record, stage="completed", edition=dict(title="Old Title", author=self.book.author))
        def apply(**fields):
            (self.home/"downloads.json").write_text(json.dumps([dict(job, **fields)]))
            return wishlist.update()
        active, = apply()["wishes"]
        self.assertTrue(active["owned"])
        self.assertFalse(wishlist.pending(active["id"], active["title"], active["author"]))
        size = path.stat().st_size
        for change in (dict(stage="failed"), dict(stage="running", fraction=1), dict(verifiedBytes=size+1),
                       dict(warnings=["Repair skipped. Test"]), dict(path=str(path.parent/"missing.m4b")),
                       dict(facts=dict(job["facts"], Title="Elsewhere")), dict(edition=dict(author="Other")),
                       dict(recovery="verify"), dict(edition=dict(author=None))):
            self.assertEqual(apply(**dict({"verifiedBytes": size}, **change))["wishes"], [active])
        wishlist.edit("add", title="Orbit", author="Someone Else")
        result = apply(verifiedBytes=size)
        self.assertEqual([w["author"] for w in result["wishes"]], ["Someone Else"])
        self.assertEqual(len(result["completedWishes"]), 1)
        self.assertEqual(wishlist.update(), result)
        wishlist.edit("add", title="Orbit", author=self.book.author)
        self.assertEqual(len(wishlist.edit()), 2)  # Reopening survives the next history refresh.
        self.assertEqual(len(wishlist.fulfill(self.book, {"metadata": {}})), 1)

    def test_old_join_after_inspect_and_separate_subtitle(self):
        path = self.tagged_file()
        tag = MP4(path)
        tag[book_metadata.FREE+"SUBTITLE"] = [b"The Return"]
        tag.save()
        wishlist.edit("add", title="Orbit: The Return", author=self.book.author)
        event = engine.report(path)
        job = dict(stage="completed", path=str(path), facts=event["facts"], message=event["detail"],
                   edition=dict(author=self.book.author, route="Join", singleM4B=False))
        history = self.home/"downloads.json"
        for fields in ({}, dict(provider="Soulseek", verifiedBytes=0),
                       dict(provider="Soulseek", message="Checked"), dict(provider="Soulseek", stage="failed")):
            history.write_text(json.dumps([dict(job, **fields)]))
            self.assertEqual(len(wishlist.edit()), 2)
        history.write_text(json.dumps([dict(job, provider="Soulseek")]))
        result = wishlist.update()
        self.assertEqual([w["title"] for w in result["wishes"]], ["Orbit"])
        self.assertEqual(result["completedWishes"][0]["title"], "Orbit: The Return")

    def test_history_skips_temporary_symlinked_and_unreadable_files(self):
        path = self.tagged_file("Orbit.partial.m4b")
        link = path.with_name("link.m4b")
        link.symlink_to(path)
        bad = path.with_name("broken.m4b")
        bad.write_bytes(b"bad")
        job = dict(stage="completed", edition=dict(author=self.book.author), facts=engine.report(path)["facts"],
                   message="Saved and verified · Orbit")
        history = self.home/"downloads.json"
        history.write_text(json.dumps([dict(job, path=str(p)) for p in (path, link, bad)]))
        self.assertFalse(wishlist.edit()[0]["owned"])
        file = path.rename(path.with_name("book.m4b"))
        history.write_text(json.dumps([dict(job, path=str(file))]))
        self.assertEqual(wishlist.edit(), [])

    def test_simultaneous_completions_do_not_restore_or_drop_other_wishes(self):
        books = [Book(f"Book {i}", "Writer") for i in range(8)]
        for book in books:
            wishlist.edit("add", title=book.title, author=book.author)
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
            self.assertEqual(len(wishlist.update()["completedWishes"]), 1)
            wishlist.edit("clearCompleted")
            self.assertEqual(wishlist.update()["completedWishes"], [])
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
            skipped = engine.run(request)
            self.assertFalse(skipped["removedWishIDs"])
            self.assertEqual(skipped["verifiedBytes"], 0)
            self.assertTrue(wishlist.edit())
            fix.side_effect = None
            with patch("audio.inspect", side_effect=Problem("incomplete")):
                self.assertRaises(Problem, engine.run, request)
            self.assertTrue(wishlist.edit())
            with patch("audio.inspect", return_value=report):
                self.assertFalse(engine.run(dict(action="check", path=str(path)))["removedWishIDs"])
                self.assertTrue(wishlist.edit())
                verified = engine.run(request)
                self.assertEqual(verified["removedWishIDs"], [item["id"]])
                self.assertEqual(verified["verifiedBytes"], path.stat().st_size)
        self.assertFalse(wishlist.edit())

    def test_retry_repairs_only_the_saved_transfer_and_never_uses_a_replacement(self):
        item, = wishlist.edit()
        path = self.home / "Orbit.m4b"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2",
                        "-metadata", "title=Orbit", "-metadata", "artist=A. Writer", "-f", "ipod", path], check=True)
        saved = path.read_bytes()
        client = Client()
        client.workspace = self.home / "transfer"
        report = engine.audio.inspect(path)
        with patch("book_actions.fix", side_effect=Problem("repair skipped")):
            result = engine.finish_download(client, self.book, path, report, lambda _: None, True)
            other = replace(self.book, author="Another Author")
            self.assertNotIn("pendingRepairSHA256", engine.finish_download(client, other, path, report, print, True))
        self.assertEqual(result["verifiedBytes"], 0)
        self.assertEqual(result["removedWishIDs"], [])
        self.assertEqual(len(result["pendingRepairSHA256"]), 64)
        row = dict(result, id=str(uuid.uuid4()), stage="completed",
                   edition=dict(title=self.book.title, author=self.book.author))
        request = dict(action="repair", path=str(path), repairID=row["id"])
        queue = self.home / "downloads.json"
        for change in (dict(pendingRepairSHA256=None), dict(stage="failed"), dict(path="other"),
                       dict(verifiedBytes=len(saved)), dict(id=str(uuid.uuid4()))):
            queue.write_text(json.dumps([dict(row, **change)]))
            with self.assertRaisesRegex(Problem, "saved transfer"):
                engine.run(request)
        queue.write_text(json.dumps([row]))
        self.assertFalse(engine.run(dict(request, action="check"))["removedWishIDs"])
        path.write_bytes(saved[:-1] + bytes([saved[-1] ^ 1]))
        with self.assertRaisesRegex(Problem, "downloaded file changed"):
            engine.run(request)
        self.assertTrue(wishlist.edit())
        path.write_bytes(saved)
        prefs = dict(preferences.settings(), names=False, artwork=False, trashOriginals=False, trimSilence=False)
        with patch("preferences.settings", return_value=prefs), patch("book_metadata.published_work", return_value={}), \
                patch("covers.catalog_product", return_value={}), patch("book_actions.BUNDLED", True):
            repaired = engine.run(request)
        self.assertEqual(repaired["verifiedBytes"], path.stat().st_size)
        self.assertEqual(repaired["removedWishIDs"], [item["id"]])
        self.assertFalse(wishlist.edit())
        wishlist.edit("add", title=self.book.title, author=self.book.author)
        self.assertFalse(wishlist.fulfill(self.book, report, history=True))
        self.assertTrue(wishlist.edit())

    def test_cli_join_and_tui_reinspection(self):
        joined = replace(self.book, parts=3)
        path = self.home/"Orbit.m4b"
        info = dict(metadata={"author": "A. Writer", "narrator": None, "language": "eng"}, codec="aac", kbps=128, chapters=[], warnings=[])
        with patch("cli.lookup", return_value=joined), patch("fallback.download", return_value=(path, info)), \
             patch("cli.print_report"), patch("builtins.print"):
            cli.save(Client(), "id", self.home)
        self.assertFalse(wishlist.edit())
        wishlist.edit("add", title="Orbit", author=self.book.author)
        with patch("tui.message"), patch("audio.inspect", return_value=info):
            tui.process(None, path, False)
            self.assertTrue(wishlist.edit())
            tui.process(None, path, False, joined=info, downloaded=joined)
            self.assertFalse(wishlist.edit())

    def page(self, books, **kwargs):
        request = dict(action="find", query="Orbit", author=self.book.author, page=1, expanded=False, queue=True, field="title")
        with patch("finder.find", return_value=([books], 0, False)):
            return engine.run(dict(request, **kwargs))

    def test_queue_requires_unambiguous_exact_single_book_and_prefers_english(self):
        es = replace(self.book, lang="Spanish", chapters="12", named=True)
        named = replace(self.book, chapters="8", named=True)
        other = replace(named, author="B. Writer")
        self.assertEqual(self.page([es, self.book, named])["recommendedID"], 2)
        self.assertEqual(self.page([es])["recommendedID"], 0)
        self.assertEqual(self.page([named, other], author="B Writer")["recommendedID"], 1)
        self.assertIsNone(self.page([named, other], author="")["recommendedID"])
        self.assertIsNone(self.page([named], author="")["recommendedID"])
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

    def test_language_chapters_metadata_and_comparable_bitrate_before_size(self):
        rich = replace(self.book, chapters="12", named=True, tags=True, cover=True, narrator="Jo", seconds=300)
        big = replace(self.book, size=101, lang="Spanish")
        bad = [replace(rich, size=900, **kw) for kw in (
            dict(title="Orbit: A Return"), dict(edition="abridged"), dict(edition="dramatized"),
            dict(chapters="1"), dict(parts=2), dict(files=[]), dict(files=["a.m4b", "b.wav"]),
            dict(lang=""), dict(lang="French"), dict(author="Another Writer"))]
        def choice(*books):
            return self.page(list(books), author="A Writer")["recommendedID"]
        self.assertEqual(choice(rich, big, *bad), 0)
        self.assertEqual(choice(rich, replace(rich, size=900, lang="Spanish")), 0)
        self.assertEqual(choice(replace(rich, size=900, cover=False), rich), 1)
        lower = replace(rich, size=200, codec="aac", channels=2, kbps=64)
        higher = replace(lower, size=100, kbps=128)
        self.assertEqual(choice(lower, higher), 1)
        self.assertEqual(choice(lower, replace(higher, channels=1)), 0)
        self.assertEqual(choice(lower, replace(higher, codec="mp3")), 0)
        self.assertEqual(choice(rich, replace(rich, size=200)), 1)
        self.assertEqual(choice(replace(rich, named=False, chapters="50"), replace(self.book, chapters="named")), 1)
        self.assertEqual(choice(replace(rich, narrator="", chapters="60"), rich), 1)
        self.assertEqual(choice(replace(rich, release="z"), replace(rich, release="a")), 1)
        self.assertIsNone(choice(replace(rich, size=0, reported={"Torrent total": "2 GB"})))
        self.assertEqual(choice(rich, replace(self.book, size=0, reported={"Size": "2 MB"})), 0)
        self.assertEqual(choice(big, replace(rich, size=0)), 0)
        self.assertIsNone(wishlist.recommend([rich], [engine.offer(rich, 0)], "Orbit", rich.author, {"bay": "offline"}))

    def test_removed_wish_cannot_queue_on_late_search_result(self):
        wish, = wishlist.edit()
        request = dict(action="find", field="title", query="Orbit", author="A. Writer",
                       expanded=False, queue=True, literal=True, wishID=wish["id"])
        def remove(*args, **kwargs):
            wishlist.edit("remove", ident=wish["id"])
            return [[self.book]], 0, False
        with patch("finder.find", side_effect=remove) as find:
            self.assertIsNone(engine.run(request)["recommendedID"])
            self.assertEqual(engine.run(request)["books"], [])
            find.assert_called_once()

    def test_wishlist_get_stays_on_selected_file_and_skips_both_fallbacks(self):
        wish, = wishlist.edit()
        book = replace(self.book, direct="", magnet="magnet:test", release="a"*40)
        page = self.page([book, replace(book, size=10, release="b"*40)], wishID=wish["id"], author=wish["author"])
        get = dict(action="get", job=str(uuid.uuid4()), ticket=page["ticket"], id=0, wishID=wish["id"])
        with patch("peer.probe", return_value=Mock(ready=False, lines=lambda: ["No peers"])), \
             patch("fallback.alternatives") as alternate, patch("audio.download", side_effect=Stalled("Idle")) as transfer:
            self.assertIn("prompt", engine.run(get))
            self.assertRaises(Problem, engine.run, dict(get, id=1))
            transfer.assert_not_called()
            self.assertRaises(Stalled, engine.run, dict(get, force=True))
            alternate.assert_not_called()
        self.assertTrue(wishlist.edit())

    def test_interval_and_switch_validate_independently(self):
        path = self.home / "settings.json"
        for hours in (None, 0, -1, False, 1.25, "abc"):
            path.write_text(json.dumps(dict(wishlistIntervalHours=hours, wishlistAutoCheck="true")))
            opts = preferences.settings()
            self.assertEqual(opts["wishlistIntervalHours"], 12)
            self.assertFalse(opts["wishlistAutoCheck"])
        path.write_text(json.dumps(dict(wishlistIntervalHours=3, wishlistAutoCheck=True, wishlistNextCheck=123.5)))
        opts = preferences.settings()
        self.assertTrue(opts["wishlistAutoCheck"])
        self.assertEqual(opts["wishlistIntervalHours"], 3)
        self.assertEqual(opts["wishlistNextCheck"], 123.5)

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
