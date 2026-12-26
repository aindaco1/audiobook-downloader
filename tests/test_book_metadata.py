import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import book_metadata as meta
import chapters
import covers
import preferences


LINE = "Two stranded pilots have one orbit to find their way home."


class Metadata(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.object(preferences, "HOME", self.home))
        self.tags = {"©nam": ["Orbit"], "©ART": ["Ann Li"], "©cmt": ["Old notes", "More notes"],
                     "©day": ["2020-01-02"], meta.FREE + "Comments": [b"More old notes"]}

    def test_private_catalog_preserves_dates_and_separates_damage_notice(self):
        (self.home/"book-metadata.json").write_text(json.dumps([
            dict(title="Orbit", author="Ann Li", year=1981, logline=LINE, series="Space", position=1)]))
        warning = "Source MP3s contain damaged frames. Some speech may be missing."
        original = {**self.tags, "©cmt": [warning], meta.FREE+"Original Year": [b"2019"],
                    "©nrt": ["Robin Day"], "©pub": ["Audio Press"]}
        with patch("covers.lookup") as lookup:
            tags = meta.apply(original, 3600, online=True)
            lookup.assert_not_called()
        self.assertEqual(tags["©cmt"], [LINE])
        self.assertNotIn(meta.FREE+"Comments", tags)
        self.assertEqual(tags[meta.WARNING], [warning.encode()])
        self.assertEqual(tags["©day"], ["1981"])
        self.assertEqual(tags[meta.YEAR], [b"1981"])
        self.assertEqual(tags[meta.PREVIOUS], [b"2020-01-02", b"2019"])
        self.assertEqual(tags[meta.FREE+"SERIES-PART"], [b"1"])
        self.assertEqual(original["©cmt"], [warning])
        self.assertEqual(tags, meta.apply(tags, 3600))
        self.assertIsNone(meta.work("Orbit", "Other Writer"))

    def test_online_work_and_exact_recording_have_separate_sources(self):
        work = dict(title="Orbit", key="/works/OL123W", author_name=["Ann Li"], first_publish_year=1981)
        record = dict(work, description={"value": "<p>Orbit is a 1981 novel by Ann Li.</p><p>"+LINE+"</p>"})
        edition = dict(asin="B123456789", title="Orbit", authors=[dict(name="Ann Li")],
                       narrators=[dict(name="Robin Day")], runtime_length_min=60, publisher_name="Audio Press")
        with patch("book_metadata.time.sleep"), patch("covers.lookup", side_effect=[
                {"docs": [work]}, record, {"products": [edition]}]):
            tags = meta.apply(self.tags, 3600, online=True)
        self.assertEqual(tags["©cmt"], [LINE])
        self.assertEqual(tags["©day"], ["1981"])
        self.assertEqual(tags["©nrt"], ["Robin Day"])
        self.assertEqual(tags["©pub"], ["Audio Press"])
        self.assertEqual(meta.apply(tags, 3600), tags)
        with patch("covers.lookup", return_value={"products": [edition]}):
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 7200))
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, "Other Reader"))
            other = meta.apply({**self.tags, "asin": ["B000000000"]}, 3600, online=True)
            self.assertNotIn("©pub", other)

    def test_dated_catalog_alias_matches_confirmed_album_without_losing_parentheticals(self):
        album = "Orbit (The Return)"
        entry = dict(title="Orbit", listed_title="1892 - " + album, author="Ann Li")
        catalog = self.home/"book-metadata.json"
        catalog.write_text(json.dumps([entry]))
        for title in (album, entry["listed_title"]):
            result = meta.apply({**self.tags, "©nam": [title]}, 3600)
            self.assertEqual(result["©nam"], ["Orbit"])
            self.assertEqual(result["©alb"], ["Orbit"])
        self.assertIsNone(meta.work(album, "Other Writer"))
        self.assertIsNone(meta.work("The Return", "Ann Li"))
        catalog.write_text(json.dumps([entry, dict(title=album, author="Ann Li")]))
        self.assertIsNone(meta.work(album, "Ann Li"))

    def test_private_alias_and_credits_require_independent_matches(self):
        import repair
        listed = "Voyages Series 02 - The Return"
        entry = dict(title="Orbit", listed_title=listed, author="Ann Li", series="Voyages", position=2,
                     year=1981, logline=LINE, narrator="Jo Day", publisher="Audio Press",
                     tracks_sha256="a"*64, packet_sha256="b"*64)
        catalog = self.home/"book-metadata.json"
        catalog.write_text(json.dumps([entry]))
        tags = repair.normalize({**self.tags, "sonm": ["Old"]}, title=listed)
        for key in ("", "a", "b"*64):
            result = meta.apply(tags, 3600, tracks_sha256=key)
            for field in ("©nam", "©alb", "sonm"):
                self.assertEqual(result[field], ["Orbit"])
            self.assertEqual(result[meta.FREE+"SERIES-PART"], [b"2"])
            self.assertNotIn("©nrt", result)
            self.assertNotIn("©pub", result)
        with patch("covers.lookup") as lookup:
            result = meta.apply(tags, 3600, online=True, tracks_sha256="a"*64)
            lookup.assert_not_called()
        self.assertEqual(result["©nrt"], ["Jo Day"])
        self.assertEqual(result["©wrt"], ["Jo Day"])
        self.assertEqual(result["©pub"], ["Audio Press"])
        self.assertEqual(meta.apply(repair.normalize(result, title=listed), 3600), result)
        report = dict(duration=3600)
        self.assertIsNone(repair.recording_credits(tags, report, lambda: "a"*64))
        match = repair.recording_credits(tags, report, lambda: "b"*64)
        self.assertEqual(meta.apply(tags, 3600, recording=match), result)
        catalog.write_text(json.dumps([dict(entry, alternative_packet_sha256="c"*64)]))
        self.assertEqual(repair.recording_credits(tags, report, lambda: "c"*64), match)
        self.assertNotIn("©nrt", meta.apply(tags, 3600, tracks_sha256="c"*64))
        self.assertNotIn("©nrt", meta.apply({**tags, "©pub": ["Other"]}, 3600, recording=match))
        self.assertIsNone(meta.work(listed, "Other Writer"))
        catalog.write_text(json.dumps([dict(entry, packet_sha256="bad")]))
        self.assertIsNone(repair.recording_credits(tags, report, self.fail))
        catalog.write_text(json.dumps([entry, dict(entry, title=listed)]))
        self.assertIsNone(meta.work(listed, "Ann Li"))

    def test_private_performances_do_not_share_credits_or_add_each_others_subtitles(self):
        first = dict(narrator="Jo Day", publisher="Audio Press", packet_sha256="a"*64, subtitle="A Space Story")
        second = dict(narrator="Robin Day", publisher="Other Press", packet_sha256="b"*64)
        entry = dict(title="Orbit?", author="Ann Li", listed_title="Orbit?: A Space Story",
                     recordings=[first, second], year=1981)
        with patch("book_metadata.work", return_value=entry):
            for key, title, reader in (("a", entry["listed_title"], "Jo Day"), ("b", "Orbit?", "Robin Day"),
                                       ("c", "Orbit?", "")):
                match = meta.private_credits(entry, "packet_sha256", lambda: key*64)
                result = meta.apply(self.tags, 3600, recording=match)
                self.assertEqual(result["©nam"], [title])
                self.assertEqual(meta.first(result, "©nrt"), reader)
                self.assertEqual(result, meta.apply(result, 3600, recording=match))
        entry["recordings"].append(dict(first, narrator="Other"))
        self.assertIsNone(meta.private_credits(entry, "packet_sha256", lambda: "a"*64))

    def test_wrong_length_listing_only_confirms_the_spoken_composer_spelling(self):
        row = dict(asin="B123456789", title="Orbit", authors=[dict(name="Ann Li")],
                   publisher_name="Random House Audio", runtime_length_min=100,
                   narrators=[dict(name="Anna Preston"), dict(name="Jo Day")])
        tags = dict(self.tags, asin=[row["asin"]], **{"©wrt": ["Anna Preston"]})
        credits = dict(narrator="Anna Preston", publisher="Random House Audio", confirm_reader=True)
        with patch("covers.lookup", return_value={"product": row}) as lookup:
            self.assertFalse(meta.apply_credits(tags, credits, online=False))
            self.assertFalse(meta.apply_credits(dict(tags, CDEK=["B999999999"]), credits, online=True))
            lookup.assert_not_called()
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, asin=row["asin"]))
            self.assertFalse(meta.apply_credits({**tags, "©nrt": ["Jo Day"]}, credits, online=True))
            self.assertTrue(meta.apply_credits(tags, credits, online=True))
            self.assertEqual(tags["©nrt"], ["Anna Preston"])
        for change in (dict(title="Other"), dict(asin="B999999999"), dict(narrators=[dict(name="Jo Day")]),
                       dict(authors=[]), dict(publisher_name="Other Press"), dict(narrators=None)):
            with patch("covers.lookup", return_value={"product": dict(row, **change)}):
                self.assertFalse(meta.apply_credits(tags, credits, online=True))

    def test_spoken_performance_can_confirm_a_different_cut_without_its_id(self):
        from speech_check import performance_credit
        title = "Orbit The Return"
        intro = ("Orbit. The Return by Ann Li. Copyright 1981 by Ann Li. "
                 "Read by Robin Day. Performance copyright 1998 by Audio Press.")
        def hear(end):
            return performance_credit(title, "Ann Li", intro, 4500, lambda *args: "Our production of " + end)
        proof = hear(intro)
        self.assertEqual(proof, dict(reader="robin day", year="1998"))
        for word in ("Orbit", "Ann", "Robin", "1998"):
            self.assertIsNone(hear(intro.replace(word, "Other")))
        row = dict(title="Orbit", subtitle="The Return", authors=[dict(name="Ann Li")],
                   narrators=[dict(name="Robin Day")], publisher_name="Audio Press",
                   runtime_length_min=70, asin="B012345678",
                   publisher_summary="It has been twenty years since its release. " + LINE + " ℗ 1998 by Audio Press.")
        source = {"©nam": [title], "©ART": ["Ann Li"]}
        with patch("covers.lookup", return_value={"products": [row]}), patch("covers.upgrade", return_value=b"art") as art:
            self.assertIsNone(covers.catalog_product(title, "Ann Li", 4500))
            for extra in ({"©nrt": ["Other"]}, {"©wrt": ["Other"]}, {"©pub": ["Other"]}, {"asin": ["B987654321"]}):
                tags = {**source, **extra}
                meta.apply_performance(tags, proof, 4500, True)
                self.assertEqual(tags, {**source, **extra})
            art.assert_not_called()
            tags = dict(source)
            meta.apply_performance(tags, proof, 4500, True)
            meta.audiobookshelf(tags)
            self.assertEqual(tags["©nam"], ["Orbit"])
            self.assertEqual(tags[meta.FREE+"SUBTITLE"], [b"The Return"])
            self.assertEqual(tags["©wrt"], tags["©nrt"])
            self.assertEqual(tags["©nrt"], ["Robin Day"])
            self.assertEqual(tags["©pub"], ["Audio Press"])
            self.assertEqual(tags["©cmt"], tags["desc"])
            self.assertEqual(tags["desc"], [LINE])
            self.assertEqual(tags["covr"], [b"art"])
            self.assertIsNone(chapters.identifier(tags))
            self.assertNotIn("©day", tags)
            private = {**source, "©cmt": ["A private synopsis."]}
            meta.apply_performance(private, proof, 4500, False)
            self.assertEqual(private["©cmt"], ["A private synopsis."])
            art.assert_called_once()
        for rows in ([row, row], [dict(row, publisher_name="Other")], [dict(row, subtitle="Other")],
                     [dict(row, authors=[])], [dict(row, narrators=[dict(name="Jo Day")])],
                     [dict(row, publisher_summary="℗ 2002 by Audio Press.")]):
            with patch("covers.lookup", return_value={"products": rows}):
                tags = dict(source)
                meta.apply_performance(tags, proof, 4500, False)
                self.assertEqual(tags, source)

    def test_translation_date_requires_independent_work_evidence_and_stays_fixed(self):
        row = dict(id="Q123", label="Orbit", description="novel by Ann Li")
        credits = dict(narrator="Anna Preston", publisher="Random House Audio",
                       original_year="1978", translation_year="1981")
        def claim(y):
            return dict(mainsnak=dict(datavalue=dict(value=dict(precision=9, time=f"+{y}-01-01T00:00:00Z"))))
        def check(rows, claims):
            tags = dict(self.tags)
            meta.set_publication(tags, "1981")
            with patch("covers.lookup", side_effect=[{"search": rows}, {"claims": {"P577": claims}}]):
                self.assertTrue(meta.apply_credits(tags, credits, online=True))
            return tags
        tags = check([row], [claim(1978)])
        self.assertEqual(tags["©day"], ["1978"])
        self.assertEqual(tags[meta.PREVIOUS], [b"2020-01-02", b"1981"])
        with patch("book_metadata.published_work", return_value=dict(year="1981", logline=LINE)):
            self.assertEqual(meta.apply(tags, 3600, online=True)["©day"], ["1978"])
        for claims in ([], [claim(1981)], [claim(1978), claim(1981)], [{}]):
            self.assertEqual(check([row], claims)["©day"], ["1981"])
        for rows in ([dict(row, description="film by Ann Li")], [row, dict(row, id="Q456")]):
            self.assertEqual(check(rows, [claim(1978)])["©day"], ["1981"])
        (self.home/"book-metadata.json").write_text(json.dumps([dict(title="Orbit", author="Ann Li", year=1981)]))
        self.assertEqual(check([row], [claim(1978)])["©day"], ["1981"])

    def test_managed_filename_label_does_not_hide_work_or_recording(self):
        import repair
        tags = repair.normalize(self.tags, title="Orbit (Novel)", author="Ann Li")
        work = dict(title="Orbit", author_name=["リ・アン"], author_alternative_name=["Ann Li"],
                    first_publish_year=1981, key="/works/OL123W")
        edition = dict(title="Orbit", authors=[dict(name="Ann Li")], runtime_length_min=60,
                       narrators=[dict(name="Jo Day")], publisher_name="Press", merchandising_summary=LINE)
        with patch("book_metadata.time.sleep"), patch("covers.lookup", side_effect=[
                {"docs":[work]}, dict(work, description="The novel was longlisted for a literary prize."),
                {"products":[edition]}]) as lookup:
            result = meta.apply(tags, 3600, online=True)
        query = lookup.call_args_list[0].kwargs
        self.assertIn("author_alternative_name", query["fields"].split(","))
        self.assertEqual(query["title"], "Orbit")
        self.assertEqual(result["©nam"], result["©alb"])
        self.assertEqual(result["©nam"], ["Orbit"])
        self.assertEqual(result["©day"], ["1981"])
        self.assertEqual(result["©nrt"], ["Jo Day"])
        self.assertEqual(result["©pub"], ["Press"])
        self.assertEqual(result["©cmt"], [LINE])
        for bad in (dict(work, author_name=[]), dict(work, author_name=["X", "Y"]),
                    dict(work, author_alternative_name="Ann Li"), dict(work, author_alternative_name=["Ann Lin"])):
            self.assertFalse(meta.work_author(bad, "Ann Li"))

    def test_reissue_needs_original_title_reader_author_and_runtime(self):
        row = dict(title="Voyage", subtitle="Originally published as Orbit?", authors=[dict(name="Ann Li")],
                   narrators=[dict(name="Jo Day")], runtime_length_min=60, publisher_name="Audio Press",
                   asin="B012345678")
        tags = {**self.tags, "©wrt": ["Jo Day"]}
        with patch("covers.lookup", return_value={"products": [row]}), \
                patch("book_metadata.published_work", return_value={"year": "1981", "logline": LINE}):
            result = meta.apply(tags, 3600, online=True)
            self.assertEqual(result["©nam"], ["Orbit?"])
            self.assertEqual(result["©pub"], ["Audio Press"])
            self.assertEqual(result["©nrt"], ["Jo Day"])
            self.assertEqual(result["©day"], ["1981"])
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600))
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, "Another Reader", composer="Jo Day"))
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3700, composer="Jo Day"))
        for other in (dict(subtitle="Based on Orbit"), dict(subtitle="Originally published as Orbit Two"),
                      dict(authors=[dict(name="Ann Li Jones")]), dict(narrators=[dict(name="Jo")]),
                      dict(narrators=row["narrators"] * 2), dict(subtitle=None)):
            with patch("covers.lookup", return_value={"products": [dict(row, **other)]}):
                self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, composer="Jo Day"))
        with patch("covers.lookup", return_value={"products": [row, row]}):
            self.assertIsNone(covers.catalog_product("Orbit", "Ann Li", 3600, composer="Jo Day"))

    def test_publisher_promotion_and_format_are_not_plot_or_genre(self):
        promo = "For more than seventy-five years, Orbit Press has been the leading publisher of books."
        self.assertEqual(meta.synopsis(promo+" "+LINE), LINE)
        self.assertEqual(meta.subjects(["Luisterboek", "Drama"]), ["Drama"])

    def test_play_without_a_print_match_needs_exact_work_and_byline(self):
        work = dict(label="Orbit", id="Q123", description="tragedy by Ann Łi")
        value = dict(time="+1620-00-00T00:00:00Z", precision=9)
        claims = {"P577": [dict(mainsnak=dict(datavalue=dict(value=value)))]}
        for author, expected in [("Ann Li", "1620"), ("Ann Li Jones", None)]:
            with patch("covers.lookup", side_effect=[dict(docs=[]), dict(search=[work]), dict(claims=claims)]):
                self.assertEqual(meta.published_work("Orbit", author)["year"], expected)

    def test_publication_claim_resolves_only_a_matching_conflict(self):
        rows = [{"title": "Orbit", "author_name": ["Ann Li"], "first_publish_year": y} for y in (1981, 2020)]
        work = dict(label="Orbit?", id="Q123", description="science fiction novel by Ann Li")
        for y, expected in [(1981, "1981"), (1972, None)]:
            value = dict(time=f"+{y}-00-00T00:00:00Z", precision=9)
            claims = {"P577": [dict(mainsnak=dict(datavalue=dict(value=value)))]}
            with patch("covers.lookup", side_effect=[dict(docs=rows), dict(search=[work]), dict(claims=claims)]):
                self.assertEqual(meta.published_work("Orbit", "Ann Li")["year"], expected)

    def test_series_filename_requires_a_single_matching_recording_and_position(self):
        import repair
        long = "Voyages Book 1 - Orbit"
        tags = repair.normalize({**self.tags, "©wrt": ["Jo Day"], "©pub": ["Audio Press"]}, title=long)
        row = dict(title="Orbit", authors=[dict(name="Ann Li")], narrators=[dict(name="Jo Day")],
                   runtime_length_min=60, asin="B123456789", publisher_name="Audio Press",
                   series=[dict(title="Voyages", sequence="1")])
        def check(*products, source=tags):
            with patch("covers.lookup", return_value={"products": products}), \
                    patch("book_metadata.published_work", return_value=dict(year="1981", logline=LINE)):
                return meta.apply(source, 3600, online=True)
        result = check(row)
        self.assertEqual(result["©nam"], ["Orbit"])
        self.assertEqual(result["©alb"], ["Orbit"])
        self.assertEqual(result[meta.FREE+"SERIES"], [b"Voyages"])
        self.assertEqual(result[meta.FREE+"SERIES-PART"], [b"1"])
        self.assertEqual(result["©nrt"], ["Jo Day"])
        self.assertEqual(chapters.identifier(result), row["asin"])
        self.assertEqual(meta.apply(repair.normalize(result, title=long), 3600), result)
        for change in (dict(series=[]), dict(series=[None]), dict(series=row["series"]*2),
                       dict(series=[dict(title="Voyages", sequence="2")]),
                       dict(series=[dict(title="Other", sequence="1")]),
                       dict(authors=[dict(name="Ann Li Jones")]), dict(runtime_length_min=65),
                       dict(narrators=[dict(name="Pat Day")]), dict(publisher_name="Other Press")):
            rejected = check(dict(row, **change))
            self.assertEqual(rejected["©nam"], [long])
            self.assertNotIn("©nrt", rejected)
        self.assertEqual(check(row, row)["©nam"], [long])
        for key, value in (("SERIES", b"Other"), ("SERIES-PART", b"2"), ("ASIN", b"invalid")):
            self.assertEqual(check(row, source={**tags, meta.FREE+key: [value]})["©nam"], [long])

    def test_only_a_cataloged_misattribution_replaces_paired_reader_fields(self):
        import repair
        from select_books import Book
        recording = dict(narrator="Jo Day", publisher="Audio Press", year="1981",
                         misattributed_reader="Pat Day", logline=LINE)
        def fix(initial, match=recording):
            tags = repair.normalize(initial)
            repair.reconcile_reader(tags, initial, match, Book("Orbit", "Ann Li", "Search Reader"))
            return meta.apply(tags, 3600, recording=match)
        self.assertEqual(fix(self.tags)["©nrt"], ["Jo Day"])
        self.assertEqual(fix(self.tags, None)["©nrt"], ["Search Reader"])
        old = "A story about a mission to rescue Captain J."
        tags = {**self.tags, "©nrt": ["Pat Day"], "©wrt": ["Pat Day"],
                "desc": [old], meta.LOGLINE: [old.encode()]}
        result = fix(tags)
        self.assertEqual(result["©nrt"], ["Jo Day"])
        self.assertEqual(result["©wrt"], ["Jo Day"])
        self.assertEqual(result["desc"], [LINE])
        self.assertEqual(result["©cmt"], [LINE])
        self.assertEqual(result[meta.LOGLINE], [LINE.encode()])
        self.assertEqual(fix(result), result)
        self.assertEqual(fix(tags, None)["©nrt"], ["Pat Day"])
        for key in ("©pub", "©wrt"):
            untouched = fix({**tags, key: ["Other"]})
            self.assertEqual(untouched["©nrt"], ["Pat Day"])
        self.assertEqual(fix({**tags, "desc": ["Longer text"]})["desc"], ["Longer text"])
        both = dict(recording, misattributed_publisher="Audio Prss")
        wrong = {**tags, "©pub": ["Audio Prss"]}
        self.assertEqual(fix(wrong, both)["©pub"], ["Audio Press"])
        self.assertEqual(fix({**wrong, "©wrt": ["Other"]}, both)["©pub"], ["Audio Prss"])
        right_reader = {**wrong, "©wrt": ["Jo Day"], "©nrt": ["Jo Day"]}
        self.assertEqual(fix(right_reader, both)["©pub"], ["Audio Press"])
        self.assertEqual(fix({**right_reader, "©pub": ["Other"]}, both)["©pub"], ["Other"])
        printed = {**self.tags, "©wrt": ["Jo Day"], meta.FREE+"publisher": [b"Audio Prss"]}
        corrected = fix(printed, both)
        self.assertEqual(corrected["©pub"], ["Audio Press"])
        self.assertEqual(corrected["©nrt"], ["Jo Day"])
        self.assertEqual(corrected[meta.FREE+"ORIGINAL PUBLISHER"], [b"Audio Prss"])
        self.assertEqual(fix({**printed, "©wrt": ["Other"]}, both)["©pub"], ["Audio Prss"])
        self.assertEqual(fix(printed, None)["©pub"], ["Audio Prss"])

    def test_synopsis_does_not_split_a_name_at_an_initial(self):
        line = "A story about a mission to rescue Captain J. Smith from an abandoned station."
        self.assertEqual(meta.synopsis(line+" Something else."), line)
        self.assertEqual(meta.synopsis(line.split(" Smith")[0]), "")

    def test_exact_edition_and_private_line_take_priority_over_a_translated_description(self):
        other = "Deux pilotes sont bloqués en orbite et cherchent à rentrer chez eux."
        with patch("book_metadata.published_work", return_value=dict(year=1981, logline=other)), \
                patch("covers.catalog_product", return_value=dict(publisher_summary=LINE)), \
                patch("library_records.match", return_value=None):
            self.assertEqual(meta.apply(self.tags, 3600, online=True)["©cmt"], [LINE])
        with patch("book_metadata.work", return_value=dict(logline=LINE)):
            old = {**self.tags, meta.LOGLINE: [other.encode()], "desc": [other]}
            updated = meta.apply(old, 3600)
            self.assertEqual(updated["desc"], [LINE])
            self.assertEqual(meta.apply(updated, 3600), updated)
            self.assertEqual(meta.apply({**old, "desc": [other + " More."]}, 3600)["desc"], [LINE])

    def test_english_descriptions_are_independent_of_the_recording_language(self):
        foreign = "Dos pilotos atrapados en el espacio buscan la manera de regresar a casa."
        source = {**self.tags, meta.LANGUAGE: [b"Spanish"], meta.LOGLINE: [foreign.encode()],
                  "desc": [foreign], "©des": ["."], meta.FREE+"DESCRIPTION": [foreign.encode()]}
        with patch("book_metadata.work", return_value=dict(year=1981, logline=foreign)), \
                patch("book_metadata.published_work", return_value={"logline": foreign}), \
                patch("covers.catalog_product", return_value=dict(publisher_summary=foreign,
                                                                   merchandising_summary=LINE)):
            tags = meta.apply(source, 3600, online=True)
        self.assertEqual(tags[meta.LANGUAGE], [b"Spanish"])
        self.assertEqual(tags["©cmt"], [LINE])
        self.assertEqual(tags["desc"], [LINE])
        self.assertEqual(tags[meta.LOGLINE], [LINE.encode()])
        self.assertNotIn("©des", tags)
        self.assertNotIn(meta.FREE+"DESCRIPTION", tags)
        self.assertEqual(meta.apply(tags, 3600), tags)
        missing = meta.apply(source, 3600)
        meta.audiobookshelf(missing)
        for field in ("©cmt", meta.LOGLINE, "desc", "©des", meta.FREE+"DESCRIPTION"):
            self.assertNotIn(field, missing)

    def test_mixed_text_yields_english_sentence_and_preserves_long_english_prose(self):
        foreign = "Deux pilotes sont bloqués en orbite et cherchent à rentrer chez eux."
        long = LINE + " A broken radio leaves them with no way to call for help."
        self.assertEqual(meta.synopsis(foreign + " " + LINE), LINE)
        for mixed in (foreign + " " + LINE, LINE + " " + foreign):
            tags = meta.apply({**self.tags, "desc": [mixed], "ldes": [long]}, 3600)
            self.assertEqual(tags["©cmt"], [LINE])
            self.assertEqual(tags["ldes"], [long])
            self.assertEqual(tags["desc"], [long])

    def test_recording_preserves_conflicting_credits_and_private_year(self):
        recording = dict(narrator="Jo Day", publisher="Audio Press", year="1981")
        tags = {**self.tags, "©wrt": ["Wrong Reader"]}
        result = meta.apply(tags, 3600, recording=recording)
        self.assertEqual(result["©nrt"], ["Jo Day"])
        self.assertEqual(result["©wrt"], ["Jo Day"])
        self.assertEqual(result[meta.YEAR], [b"1981"])
        for field in ("©pub", "©nrt"):
            result = meta.apply({**tags, field: ["Other"]}, 3600, recording=recording)
            self.assertEqual(result[field], ["Other"])
        with patch("book_metadata.work", return_value=dict(year="1967")):
            self.assertEqual(meta.apply(tags, 3600, recording=recording)["©day"], ["1967"])

    def test_conflicts_unavailable_service_and_unsafe_descriptions(self):
        work = dict(title="Orbit", author_name=["Ann Li"], first_publish_year=1981)
        for value in ({}, {"docs": "bad data"}, {"docs": [dict(work, title="Orbit Two")]},
                      {"docs": [work, dict(work, first_publish_year=1964)]}):
            with patch("covers.lookup", return_value=value):
                tags = meta.apply(self.tags, 3600, online=True)
            self.assertEqual(tags["©day"], self.tags["©day"])
            self.assertNotIn(meta.YEAR, tags)
            self.assertNotIn("©cmt", tags)
            self.assertNotIn(meta.FREE+"Comments", tags)
        self.assertFalse(meta.synopsis("Visit https://example.com for a free book."))
        self.assertFalse(meta.synopsis("A"*260+"."))
        self.assertFalse(meta.synopsis("Copyright and other notices for this audiobook."))
        self.assertFalse(meta.synopsis("A pair of pilots stranded just beyond the orbit of the..."))
        self.assertEqual(meta.synopsis("One of the most celebrated books of the century. "+LINE), LINE)
        self.assertEqual(meta.apply({**self.tags, "desc": [LINE]}, 3600)["©cmt"], [LINE])

    def test_description_ending_in_a_quote_keeps_the_complete_plot_sentence(self):
        for left, right in [('"', '"'), ("“", "”")]:
            line = f"The pilot learns the last message from the station was {left}turn back.{right}"
            self.assertEqual(meta.synopsis(line + " Another sentence follows."), line)
            self.assertFalse(meta.synopsis(left + "The most exciting story of the year." + right + " A review"))

    def test_year_conflict_does_not_block_synopsis_and_requires_corroboration(self):
        row = dict(title="Orbit", author_name=["Ann Li"], key="/works/OL123W")
        search = {"docs": [dict(row, first_publish_year=y) for y in (1981, 2019)]}
        other = [{"label": "Orbit", "description": desc} for desc in
                 ("1983 film by Ann Li", "2019 novel by Jane Doe")]
        novel = {"label": "Orbit", "description": "1981 novel by Ann Li"}
        for matches, expected in [(other, None), (other+[novel], "1981"),
                                  ([novel, dict(novel, description="2019 novel by Ann Li")], None)]:
            with patch("book_metadata.time.sleep"), patch("covers.lookup", side_effect=[
                    search, {"search": matches}, dict(row, description=LINE)]):
                self.assertEqual(meta.published_work("Orbit", "Ann Li"), {"year": expected, "logline": LINE})

    def test_partial_catalog_keeps_private_fields_and_looks_up_recording_by_id(self):
        (self.home/"book-metadata.json").write_text(json.dumps([
            dict(title="Orbit", author="Ann Li", logline=LINE)]))
        edition = dict(asin="B123456789", title="Orbit", authors=[dict(name="Ann Li")],
                       runtime_length_min=60, narrators=[dict(name="Jo Day")], publisher_name="Press")
        source = {**self.tags, "asin": [edition["asin"]]}
        with patch("book_metadata.published_work", return_value={"year":"1981", "logline":"Other"}), \
                patch("covers.lookup", return_value={"product":edition}) as lookup:
            tags = meta.apply(source, 3600, online=True)
            self.assertTrue(lookup.call_args.args[0].endswith("/"+edition["asin"]))
            self.assertEqual((tags["©day"], tags["©cmt"]), (["1981"], [LINE]))
            self.assertEqual((tags["©nrt"], tags["©pub"]), (["Jo Day"], ["Press"]))
            self.assertNotIn("©nrt", meta.apply(source, 7200, online=True))
            self.assertNotIn("©nrt", meta.apply({**source, "asin":["B000000000"]}, 3600, online=True))

    def test_full_publisher_summary_when_short_listing_only_has_praise(self):
        edition = dict(title="Orbit", authors=[dict(name="Ann Li")], runtime_length_min=60,
                       merchandising_summary="A bestseller from the author of the acclaimed series.",
                       publisher_summary="<b>NEW YORK TIMES BESTSELLER</b><br/>" + LINE)
        with patch("book_metadata.published_work", return_value={}), \
                patch("covers.lookup", return_value={"products": [edition]}) as lookup:
            self.assertEqual(meta.apply(self.tags, 3600, online=True)["©cmt"], [LINE])
            self.assertIn("product_extended_attrs", lookup.call_args.kwargs["response_groups"])
            self.assertNotIn("©cmt", meta.apply(self.tags, 7200, online=True))

    def test_catalog_can_list_the_subtitle_separately(self):
        edition = dict(title="Orbit", subtitle="The Return", authors=[dict(name="Ann Li")],
                       runtime_length_min=60, narrators=[dict(name="Jo Day")])
        with patch("covers.lookup", return_value={"products": [edition]}):
            self.assertEqual(covers.catalog_product("Orbit: The Return", "Ann Li", 3600), edition)
            self.assertIsNone(covers.catalog_product("Orbit: Another Story", "Ann Li", 3600))
            self.assertIsNone(covers.catalog_product("Orbit: The Return", "Ann Li", 7200))
        self.assertTrue(covers.matches(dict(edition, title="Orbit: A Novel"), "Orbit", "Ann Li"))
        self.assertFalse(covers.matches(dict(edition, title="Orbit: A Novel of Mars"), "Orbit", "Ann Li"))

    def test_verified_subtitle_can_link_to_the_original_work(self):
        edition = dict(title="Orbit", subtitle="The Return", authors=[dict(name="Ann Li")],
                       runtime_length_min=60, narrators=[dict(name="Jo Day")])
        search = {"search":[dict(label="Orbit", description="novella by Ann Li, first published in 1981")]}
        with patch("book_metadata.published_work", return_value={}), patch("covers.lookup", side_effect=[
                {"products":[edition]}, search]):
            tags = meta.apply({**self.tags, "©nam":["Orbit: The Return"]}, 3600, online=True)
            self.assertEqual(tags["©day"], ["1981"])
            self.assertEqual(tags["©nam"], ["Orbit: The Return"])

    def test_catalog_restores_only_a_missing_title_separator(self):
        edition = dict(title="Orbit", subtitle="The Return", authors=[dict(name="Ann Li")],
                       runtime_length_min=60, narrators=[dict(name="Jo Day")])
        with patch("book_metadata.published_work", return_value={"year": "1981"}), \
                patch("covers.lookup", return_value={"products": [edition]}):
            for title, expected in [("Orbit the Return", "Orbit: The Return"), ("Orbit", "Orbit"),
                                    ("Orbit! The Return", "Orbit! The Return")]:
                tags = meta.apply({**self.tags, "©nam": [title]}, 3600, online=True)
                self.assertEqual(tags["©nam"], [expected])

    def test_short_print_title_requires_matching_filename_and_recording(self):
        title = "Orbit: The Return"
        edition = dict(title=title, authors=[dict(name="Ann Li")], runtime_length_min=60,
                       narrators=[dict(name="Jo Day")], publisher_name="Orbit Press")
        def publication(name, author):
            return {"year": "1981"} if (name, author) == ("Orbit", "Ann Li") else {}
        with patch("book_metadata.time.sleep"), patch("book_metadata.published_work", side_effect=publication), \
                patch("covers.lookup", return_value={"products": [edition]}):
            source = {**self.tags, "©nam": [title]}
            tags = meta.apply(source, 3600, online=True, listed_title="Orbit")
            self.assertEqual((tags["©nam"], tags["©day"]), ([title], ["1981"]))
            self.assertEqual((tags["©nrt"], tags["©wrt"], tags["©pub"]), (["Jo Day"], ["Jo Day"], ["Orbit Press"]))
            self.assertNotIn(meta.YEAR, meta.apply(source, 3600, online=True, listed_title="Other"))
            self.assertNotIn(meta.YEAR, meta.apply(source, 7200, online=True, listed_title="Orbit"))

    def test_matched_names_need_whole_recording_and_preserve_existing_labels(self):
        local = [dict(start=i, end=i+1, title=s) for i,s in enumerate(
            ["Opening Credits", "Chapter 1", "Chapter 2", "Chapter 3: Home"])]
        rows = [dict(title=s, startOffsetMs=i*1000, lengthMs=1000) for i,s in enumerate(
            ["Intro", "Liftoff", "Chapter Two: The Moon", "Other"])]
        data = dict(asin="B123456789", isAccurate=True, runtimeLengthMs=4000, chapters=rows)
        with patch("covers.catalog_asin", return_value=data["asin"]), patch("chapters.table", return_value=data):
            rows[1]["startOffsetMs"] += 600
            self.assertIsNone(chapters.enrich(self.tags, local, 4))
            rows[1]["startOffsetMs"] -= 600
            chapters.enrich(self.tags, local, 4)
        self.assertEqual([m["title"] for m in local],
                         ["Opening Credits", "Chapter 1: Liftoff", "Chapter 2: The Moon", "Chapter 3: Home"])
        for label in ("Chapter One", "Chapter 3: Wrong", "é"*124):
            self.assertEqual(chapters.subtitle("Chapter 1", label), "Chapter 1")
        self.assertEqual(chapters.subtitle("Chapter 8", "Epilogue"), "Epilogue")
        self.assertEqual(chapters.subtitle("Chapter 2", "Chapter 02 – Dawn"), "Chapter 2: Dawn")
