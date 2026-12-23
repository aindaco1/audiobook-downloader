"""Optional local bibliographic evidence. Never a source of recording credits."""
from contextlib import closing
from datetime import date
import json
import re
import sqlite3
import unicodedata
from xml.etree import ElementTree as ET

import preferences
from net import Problem
from select_books import norm

DB = "library-records.sqlite3"


def many(value):
    return value if isinstance(value, list) else [value]


def clean(value):
    if isinstance(value, dict):
        value = value.get("#text")
    if not isinstance(value, str):
        return ""
    return unicodedata.normalize("NFC", " ".join(value.split())).rstrip(" /:,.;")[:400]


def author_name(name):
    surname, comma, rest = clean(name).partition(",")
    return (rest.strip()+" "+surname).strip() if comma else surname


def edition(value):
    match = re.fullmatch(r"[c©\[]?(\d{4})[\].]?", clean(value))
    return int(match[1]) if match and 1000 <= int(match[1]) <= date.today().year else None


def mods(payload):
    for row in many((payload.get("items") or {}).get("mods")):
        if not row or clean(row.get("typeOfResource")) not in ("", "text"):
            continue
        names = [n for n in many(row.get("name")) if isinstance(n, dict)
                 and n.get("@usage") == "primary" and n.get("@type") == "personal"]
        if len(names) != 1:
            continue
        author = author_name(" ".join(clean(p) for p in many(names[0].get("namePart"))
                                      if not isinstance(p, dict) or p.get("@type") != "date"))
        titles = [t for t in many(row.get("titleInfo")) if isinstance(t, dict)]
        titles = [clean(clean(t.get("nonSort"))+" "+clean(t.get("title"))) for t in titles
                  if t.get("@type") in (None, "uniform", "translated", "alternative")]
        years = {edition(d) for o in many(row.get("originInfo")) if isinstance(o, dict)
                 for d in many(o.get("dateIssued"))} - {None}
        ident = clean((row.get("recordInfo") or {}).get("recordIdentifier"))
        if ident and titles and author:
            yield "Harvard", ident, author, titles, years.pop() if len(years) == 1 else None


def marcxml(data):
    if b"<!DOCTYPE" in data.upper() or b"\0" in data:
        raise ValueError("Use UTF-8 MARCXML without a DTD")
    for row in ET.fromstring(data).iter("{http://www.loc.gov/MARC21/slim}record"):
        def fields(tag, code):
            return [clean(x.text) for x in row.findall(
                f"{{*}}datafield[@tag='{tag}']/{{*}}subfield[@code='{code}']") if clean(x.text)]
        ident = clean(row.findtext("{*}controlfield[@tag='001']"))
        names = fields("100", "a")
        main = fields("245", "a")
        if ident and len(names) == len(main) == 1:
            titles = main + fields("240", "a") + fields("246", "a")
            dates = fields("264", "c") or fields("260", "c")
            yield "LoC", ident, author_name(names[0]), titles, edition(dates[0]) if len(dates) == 1 else None


def harvard_search(title, author):
    """Network lookup only for a title and author explicitly supplied to this command."""
    import covers
    if not norm(title) or not norm(author):
        raise Problem("Supply a title and author.")
    result = covers.lookup("https://api.lib.harvard.edu/v2/items.json", title=title, name=author, limit=35)
    try:
        rows = [r for r in mods(result) if norm(r[2]) == norm(author) and any(norm(t) == norm(title) for t in r[3])]
    except (TypeError, AttributeError, ValueError):
        rows = []
    if not rows:
        raise Problem("No matching Harvard record returned. Check the catalog spelling and connection.")
    return save(rows)


def import_records(path):
    """Index a selected export atomically without copying catalog descriptions."""
    try:
        if not path.is_file() or path.stat().st_size > 16 * 1024**2:
            raise ValueError
        data = path.read_bytes()
        rows = list(mods(json.loads(data)) if path.suffix.lower() == ".json" else marcxml(data))
        if not rows:
            raise ValueError
        return save(rows)
    except (sqlite3.Error, ValueError, TypeError, AttributeError, RecursionError, OSError, ET.ParseError):
        raise Problem("Use a Harvard LibraryCloud JSON or Library of Congress MARCXML extract up to 16 MiB.") from None


def save(rows):
    try:
        preferences.HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(preferences.HOME / DB)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS editions (
                author TEXT, title TEXT, source TEXT, ident TEXT, main TEXT, alias TEXT, issued INTEGER,
                PRIMARY KEY(author,title,source,ident))""")
            db.execute("CREATE INDEX IF NOT EXISTS edition_ids ON editions(source,ident)")
            for source, ident, author, titles, issued in rows:
                db.execute("DELETE FROM editions WHERE source=? AND ident=?", (source, ident))
                for title in titles:
                    if norm(title) and norm(author):
                        other = next((v for v in titles if norm(v) != norm(title)), "")
                        db.execute("INSERT OR REPLACE INTO editions VALUES (?,?,?,?,?,?,?)",
                                   (norm(author), norm(title), source, ident, titles[0], other, issued))
        return len(rows)
    except (OSError, sqlite3.Error):
        raise Problem("Cannot update the local catalog index.") from None


def match(title, author):
    path = preferences.HOME / DB
    if not isinstance(title, str) or not isinstance(author, str) or not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, timeout=0.2)) as db:
            rows = db.execute("""SELECT source,ident,main,alias,issued FROM editions
                                 WHERE author=? AND title=? ORDER BY issued IS NULL,issued,source,ident LIMIT 1""",
                              (norm(author), norm(title))).fetchall()
    except (OSError, sqlite3.Error):
        return None
    return rows[0] if rows else None


def review(title, author, proposed=None):
    row = match(title, author)
    if not row:
        return None
    source, ident, main, alias, earliest = row
    note = f"{source} {ident} · "+("Title and author" if norm(main) == norm(title) else "Alternate title and author")
    if alias:
        note += " · "+alias[:95]
    if earliest:
        note += f" · Edition {earliest}"
    if earliest and edition(proposed) and edition(proposed) > earliest:
        note += f" · Review proposed year {proposed}"
    return note
