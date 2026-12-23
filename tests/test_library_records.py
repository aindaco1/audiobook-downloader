import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import library_records as records
import preferences
from net import Problem


class LibraryEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        home = patch.object(preferences, "HOME", self.root)
        home.start()
        self.addCleanup(home.stop)
        self.row = {
            "recordInfo": {"recordIdentifier": {"#text": "1001"}},
            "name": [{"@usage":"primary", "@type":"personal", "namePart":["Li, Ann,", {"@type":"date","#text":"1900-"}]},
                     {"namePart":"Someone, Else", "@type":"personal"}],
            "titleInfo":[{"title":"La luna"}, {"@type":"uniform","title":"The Moon"}],
            "originInfo":{"dateIssued":{"#text":"2012"}}}

    def test_translated_title_and_dates_are_evidence_only(self):
        p = self.root / "items.json"
        p.write_text(json.dumps({"items":{"mods":[self.row]}}))
        for _ in range(2):
            self.assertEqual(records.import_records(p), 1)
        self.assertIn("Review proposed year 2018", records.review("La luna","Ann Li","2018"))
        self.assertIn("Alternate title", records.review("The Moon","Ann Li"))
        self.assertIsNone(records.review("La luna","Else Someone"))
        self.assertIsNone(records.review("Luna","Ann Li"))
        self.assertNotIn("Review",records.review("La luna","Ann Li",1990))

    def test_selected_marcxml_record(self):
        p = self.root / "sample.xml"
        p.write_text('''<collection xmlns="http://www.loc.gov/MARC21/slim"><record>
        <controlfield tag="001">77</controlfield>
        <datafield tag="100"><subfield code="a">Li, Ann</subfield></datafield>
        <datafield tag="245"><subfield code="a">Sound /</subfield></datafield>
        <datafield tag="260"><subfield code="c">c2009.</subfield></datafield>
        </record></collection>''')
        self.assertEqual(records.import_records(p),1)
        self.assertEqual(records.review("Sound","Ann Li"),"LoC 77 · Title and author · Edition 2009")
        p.write_text('<!DOCTYPE bad><record/>')
        with self.assertRaises(Problem):
            records.import_records(p)
        self.assertIn("LoC 77",records.review("Sound","Ann Li"))

    def test_no_silent_network_or_write_on_miss(self):
        with patch("covers.lookup",return_value={"items":{"mods":[self.row]}}) as lookup:
            self.assertIsNone(records.review("La luna","Ann Li"))
            lookup.assert_not_called()
            with self.assertRaises(Problem):
                records.harvard_search("Wrong title","Ann Li")
            self.assertFalse((self.root/records.DB).exists())
            self.assertEqual(records.harvard_search("La luna","Ann Li"),1)
            self.assertIn("Harvard",records.review("La luna","Ann Li"))

    def test_edition_can_block_a_later_lookup_but_never_replace_an_original_year(self):
        import book_metadata as meta
        records.save(list(records.mods({"items":{"mods":[self.row]}})))
        original = {"©nam":["La luna"], "©ART":["Ann Li"], "©day":["2024"], "©nrt":["Sam Day"]}
        with patch.object(meta, "published_work", return_value={"year": "2020"}), patch("covers.catalog_product",return_value={}):
            result = meta.apply(original, 300, online=True)
        self.assertEqual(result["©day"],["2024"])
        self.assertNotIn(meta.YEAR,result)
        self.assertEqual(result["©nrt"],["Sam Day"])
        with patch.object(meta, "work",return_value={"year":"2018"}):
            self.assertEqual(meta.apply(original,300)["©day"],["2018"])
