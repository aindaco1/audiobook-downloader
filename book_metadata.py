"""Work-level publication data and recording-specific credits for M4Bs."""
from datetime import date
import html
import re
import time

import chapters
import covers
import preferences
from select_books import norm

FREE = "----:com.apple.iTunes:"
WARNING = FREE + "SOURCE WARNING"
YEAR = FREE + "ORIGINAL YEAR"
PREVIOUS = FREE + "PREVIOUS DATE"
LOGLINE = FREE + "LOGLINE"


def text(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return " ".join(value.split()) if isinstance(value, str) and not re.search(r"[\ud800-\udfff]", value) else ""


def first(tags, key):
    return text((tags.get(key) or [""])[0])


def year(value):
    s = str(value)
    if re.fullmatch(r"[1-9]\d{3}", s) and int(s) <= date.today().year:
        return s


def synopsis(value):
    """One short, intact sentence. Skip reviews, links and download notices."""
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return ""
    clean = re.sub(r"<[^>]*>", " ", html.unescape(value[:8192]))
    for sentence in re.split(r"(?<!\bMr\.)(?<!Mrs\.)(?<!\bDr\.)(?<=[.!?])\s+(?=[A-ZÁÉÍÓÚÑ¿¡])|[\r\n]+", clean):
        line = text(sentence)
        if (35 <= len(line) <= 240 and line.isprintable() and line.endswith((".", "!", "?"))
                and not re.search(r"https?://|www\.|@|\[|\]|©|\b(?:download|audiobook|narrated|"
                                  r"unabridged|copyright|bestseller|praise for|read by|torrent|"
                                  r"first published|is an? (?:\d+ )?(?:\w+ )?novel|written by)\b", line, re.I)):
            return line
    return ""


def work(title, author):
    """A local catalog can resolve translations, collections and ambiguous dates."""
    try:
        rows = preferences.read(preferences.HOME / "book-metadata.json", [])
    except (OSError, RecursionError):
        return
    if isinstance(rows, list):
        matches = [r for r in rows if isinstance(r, dict) and norm(text(r.get("title"))) == norm(title)
                   and norm(text(r.get("author"))) == norm(author)]
        if len(matches) == 1:
            return matches[0]


def published_work(title, author):
    data = covers.lookup("https://openlibrary.org/search.json", title=title, author=author,
                         fields="key,title,author_name,first_publish_year", limit=8)
    rows = data.get("docs")
    if not isinstance(rows, list):
        return {}
    matches = [r for r in rows if isinstance(r, dict) and norm(text(r.get("title"))) == norm(title)
               and isinstance(r.get("author_name"), list)
               and any(norm(text(a)) == norm(author) for a in r["author_name"])]
    years = {year(r.get("first_publish_year")) for r in matches} - {None}
    if not matches or len(years) > 1:
        return {}
    info = {"year": next(iter(years), None)}
    key = text(matches[0].get("key"))
    if re.fullmatch(r"/works/OL\d+W", key):
        time.sleep(1)  # Open Library's anonymous request rate.
        record = covers.lookup("https://openlibrary.org" + key + ".json")
        if record.get("key") == key and norm(text(record.get("title"))) == norm(title):
            info["logline"] = synopsis(record.get("description"))
    return info


def apply(tags, seconds, *, online=False):
    """Enrich a normalized copy. Never derive a first publication from an audio release."""
    tags = dict(tags)
    title, author = first(tags, "©nam"), first(tags, "©ART")
    for key in list(tags):
        if key == "©cmt" or key.casefold() in ((FREE + "comment").casefold(), (FREE + "comments").casefold()):
            old = first(tags, key)
            if old.startswith("Source MP3s contain damaged frames."):
                tags[WARNING] = [old.encode()]
            del tags[key]
    known = norm(title) and norm(author) not in ("", "unknown author")
    info = work(title, author) if known else None
    local = info is not None
    edition = {}
    if known and online and not local:
        info = published_work(title, author)
        if not info.get("logline") or not first(tags, "©nrt") or not first(tags, "©pub"):
            edition = covers.catalog_product(title, author, seconds, first(tags, "©nrt")) or {}
            asin = chapters.identifier(tags)
            if any(tags.get(key) for key in chapters.ID_FIELDS) and (not asin or edition.get("asin") != asin):
                edition = {}
    info = info or {}
    published = year(info.get("year"))
    if published:
        previous = list(tags.get(PREVIOUS, []))
        for key in list(tags):
            if key == "©day" or key.casefold() == YEAR.casefold():
                for old in tags.pop(key):
                    if text(old) and text(old) != published:
                        previous.append(text(old).encode())
        if previous:
            tags[PREVIOUS] = list(dict.fromkeys(previous))
        tags["©day"] = [published]
        tags[YEAR] = [published.encode()]
    if text(info.get("series")):
        tags[FREE+"SERIES"] = [text(info["series"]).encode()]
        if str(info.get("position")).isdecimal():
            tags[FREE+"SERIES-PART"] = [str(info["position"]).encode()]
    readers = edition.get("narrators")
    if isinstance(readers, list) and not first(tags, "©nrt"):
        names = [text(r.get("name")) for r in readers if isinstance(r, dict)]
        if names and all(names):
            tags["©nrt"] = [", ".join(names)]
    if not first(tags, "©pub") and text(edition.get("publisher_name")):
        tags["©pub"] = [text(edition["publisher_name"])]
    line = text(info.get("logline")) or synopsis(edition.get("merchandising_summary"))
    # Keep our own short description across an offline repair. Never reuse a source comment.
    if not local:
        line = line or synopsis(first(tags, LOGLINE))
    for key in ("ldes", "desc", "©des"):
        line = line or synopsis(first(tags, key))
    if line:
        tags["©cmt"] = [line]
        if not local:
            tags[LOGLINE] = [line.encode()]
    return tags
