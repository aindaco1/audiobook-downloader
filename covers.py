"""Fetch original-size jackets and replace only weaker embedded art."""
import hashlib
import preferences
from io import BytesIO
import json
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

from mutagen.mp4 import MP4Cover
from PIL import Image
import requests

import chapters
import library
from select_books import Book, norm, author_matches, without_edition_label

KNOWN = json.loads(Path(__file__).with_name("covers.json").read_text(encoding="utf-8"))
LIMIT = 8 * 1024 * 1024
HOSTS = {"api.lib.harvard.edu", "m.media-amazon.com", "upload.wikimedia.org", "covers.openlibrary.org", "www.wikidata.org",
         "api.audnex.us", "openlibrary.org", "api.audible.com", "api.audible.co.uk"}
HEADERS = {"User-Agent": "M4BFinder/1.0 (personal audiobook catalog)"}
AUDIBLE_CATALOGS = {"US": "https://api.audible.com/1.0/catalog/products",
                    "UK": "https://api.audible.co.uk/1.0/catalog/products"}


def catalog_params(title, author, limit=5):
    return dict(title=title, author=author, num_results=limit,
                response_groups="contributors,media,product_attrs")


def read_limited(response, limit=LIMIT):
    data = bytearray()
    for block in response.iter_content(65536):
        if len(data) + len(block) > limit:
            return b""
        data.extend(block)
    return bytes(data)


def fetch(url, **params):
    # Open Library stores many of its covers on the Internet Archive.
    archive = urlsplit(url).netloc == "covers.openlibrary.org"
    for _ in range(4):
        u = urlsplit(url)
        storage = archive and (u.netloc == "archive.org" or u.netloc.endswith(".archive.org"))
        if u.scheme != "https" or not (u.netloc in HOSTS or storage):
            return b""
        with requests.get(url, params=params, headers=HEADERS, timeout=(4, 8),
                          allow_redirects=False, stream=True) as response:
            if archive and response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            if response.status_code != 200:
                return b""
            return read_limited(response)
    return b""


def picture(data):
    """Validate the actual image, without cropping, resampling or recompressing it."""
    if not data or len(data) > LIMIT:
        return
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG")) as im:
            if im.width * im.height > 20_000_000 or getattr(im, "is_animated", False):
                return
            im.load()
            fmt = MP4Cover.FORMAT_JPEG if im.format == "JPEG" else MP4Cover.FORMAT_PNG
            return MP4Cover(data, imageformat=fmt), im.size
    except (OSError, Image.DecompressionBombError, ValueError, SyntaxError):
        return


def upgrade(tags, seconds, progress=lambda line: None, *, jacket_asin=None):
    """Return a verified replacement or leave the original tag alone."""
    old = tags.get("covr", [])
    if len(old) > 1 or (old and len(old[0]) > LIMIT):
        return
    current = picture(old[0]) if old else None
    width, height = current[1] if current else (0, 0)
    if min(width, height) >= 1200:
        return
    def tag(k):
        return str((tags.get(k) or [""])[0])
    book = Book(tag("©nam") or tag("©alb"), tag("©ART") or tag("aART"), tag("©nrt"))
    if not norm(book.author) or not norm(book.title):
        return
    title, author = library.title_name(book), library.author_name(book.author)
    progress("Checking cover art for " + title + "…")
    try:
        choices = (catalog_jacket(jacket_asin, book.title, author) if jacket_asin
                   else options(tags, book, title, author, seconds))
        for url, expected in choices:
            if expected and old and hashlib.sha256(old[0]).hexdigest() == expected:
                return
            cached = preferences.CACHE / f"cover-{expected}.jpg"
            try:
                if (expected and cached.is_file() and not cached.is_symlink()
                        and cached.stat().st_size <= LIMIT):
                    data = cached.read_bytes()
                elif url:
                    data = fetch(url)
                else:
                    continue
            except (requests.RequestException, OSError):
                continue
            if expected and hashlib.sha256(data).hexdigest() != expected:
                continue
            result = picture(data)
            if result:
                cover, (w, h) = result
                if (min(w, h) >= (600 if old else 300) and max(w, h) >= 450
                        and .56 <= w/h <= 1.12 and w >= width and h >= height
                        and w*h > width*height*1.2):
                    progress(f"Matched cover · {w} × {h}")
                    return cover
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, OverflowError):
        pass  # Unavailable art must never prevent an audio repair.


def options(tags, book, title, author, seconds):
    from book_metadata import SHA256, text, work
    digest = text((work(book.title, book.author) or {}).get("cover_sha256"))
    if SHA256.fullmatch(digest):
        yield None, digest
    for ref in KNOWN:
        if (norm(ref["title"]) == norm(title) and norm(ref["author"]) == norm(author)
                and abs(ref["seconds"]-seconds) < ref.get("tolerance", 2)
                and (not book.narrator or norm(book.narrator) == norm(ref["narrator"]))):
            yield ref["url"], ref["sha256"]
            return
    yield from discover(tags, book, title, author, seconds)


def lookup(url, **params):
    try:
        result = json.loads(fetch(url, **params))
        if isinstance(result, dict):
            return result
    except (requests.RequestException, ValueError, RecursionError):
        pass
    return {}


def matches(row, title, author):
    name = row.get("title") or ""
    subtitle = row.get("subtitle") or ""
    return (norm(name) and norm(title) in (norm(name), norm(without_edition_label(name)), norm(f"{name} {subtitle}")) and
            any(author_matches(a["name"], author) for a in row.get("authors", [])))


def credited_reader(asin, title, author, publisher, reader):
    """Check one spoken spelling only. Never import the listing's other credits or timing."""
    if not asin or not title or not author or not reader:
        return False
    for url in AUDIBLE_CATALOGS.values():
        row = lookup(url + "/" + asin, response_groups=catalog_params(title, author)["response_groups"]).get("product")
        if not isinstance(row, dict) or row.get("asin") != asin:
            continue
        try:
            return bool(matches(row, title, author) and norm(row.get("publisher_name")) == norm(publisher)
                        and any(norm(r["name"]) == norm(reader) for r in row.get("narrators", [])))
        except (TypeError, KeyError, AttributeError):
            return False
    return False


def original_title(row):
    subtitle = row.get("subtitle")
    if not isinstance(subtitle, str):
        return ""
    match = re.fullmatch(r"Originally published as (.+)", subtitle, re.I)
    return match[1] if match else ""


def solo_credits(row, author, reader):
    return (norm(author) and norm(reader)
            and [norm(a["name"]) for a in row.get("authors", [])] == [norm(author)]
            and [norm(n["name"]) for n in row.get("narrators", [])] == [norm(reader)])


def reissue(row, title, author, reader):
    """Only an explicit original title and a confirmed solo reader link a retitled edition."""
    return (norm(row.get("title")) and norm(title) and norm(original_title(row)) == norm(title)
            and solo_credits(row, author, reader))


def catalog_rows(title, author, asin=None):
    for url in AUDIBLE_CATALOGS.values():
        params = catalog_params(title, author)
        params["response_groups"] += ",product_desc,product_extended_attrs,series"
        if asin:
            data = lookup(url + "/" + asin, response_groups=params["response_groups"])
            row = data.get("product")
            products = [row] if isinstance(row, dict) and row.get("asin") == asin else []
        else:
            products = lookup(url, **params).get("products", [])
        if isinstance(products, (list, tuple)):
            yield products


def performance_product(title, author, reader, year):
    """Corroborate both spoken notices against a single publisher credit, not an edition ID."""
    for products in catalog_rows(title, author):
        try:
            found = [r for r in products
                     if norm(r.get("title")) and norm(f"{r['title']} {r.get('subtitle') or ''}") == norm(title)
                     and solo_credits(r, author, reader)
                     and r.get("publisher_name")
                     and re.search(r"℗\s*" + re.escape(year) + r"\s+by\s+" +
                                   re.escape(r["publisher_name"]) + r"\b", r.get("publisher_summary", ""), re.I)]
        except (TypeError, KeyError, AttributeError):
            continue
        if found:
            return found[0] if len(found) == 1 else None


def catalog_product(title, author, seconds, narrator="", *, asin=None, composer=""):
    """An embedded ID selects the edition to check. Never substitute another recording."""
    if not title or not author or norm(author) == "unknown author":
        return
    for products in catalog_rows(title, author, asin):
        try:
            results = [r for r in products if r.get("runtime_length_min")
                       and abs(int(r["runtime_length_min"])*60-seconds) <= 90
                       and (matches(r, title, author) or reissue(r, title, author, narrator or composer))
                       and (not narrator or norm(narrator) ==
                            norm(", ".join(n["name"] for n in r.get("narrators", []))))]
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        if results:
            return results[0] if len(results) == 1 else None


def catalog_asin(title, author, seconds, narrator=""):
    return (catalog_product(title, author, seconds, narrator) or {}).get("asin")


def catalog_jacket(asin, title, author):
    if isinstance(asin, str) and re.fullmatch(r"[A-Z0-9]{10}", asin):
        data = lookup("https://api.audnex.us/books/" + asin)
        url = data.get("image", "")
        if (data.get("asin") == asin and matches(data, title, author)
                and url.startswith("https://m.media-amazon.com/images/I/")):
            yield url, None


def discover(tags, book, title, author, seconds):
    """Exact edition, then a matching public catalog recording, then a book jacket."""
    asin = chapters.identifier(tags) or catalog_asin(title, author, seconds, book.narrator)
    yield from catalog_jacket(asin, title, author)
    from book_metadata import work_author
    data = lookup("https://openlibrary.org/search.json", title=title, author=author,
                  fields="title,author_name,author_alternative_name,cover_i", limit=5)
    for row in data.get("docs", []):
        number = row.get("cover_i")
        if (type(number) is int and number > 0 and norm(row.get("title")) == norm(title)
                and (work_author(row, author) or any(author_matches(a, author) for a in row.get("author_name", [])))):
            yield f"https://covers.openlibrary.org/b/id/{number}-L.jpg", None
            break
