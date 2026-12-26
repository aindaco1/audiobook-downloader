"""Manual, public-domain LibriVox downloads from the Internet Archive."""
from dataclasses import asdict
import hashlib
import re
from urllib.parse import quote, urlencode

from net import ARCHIVE, MAX_AUDIO_BYTES, Problem, checked_audio
from select_books import Book, nfc

IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")
PUBLIC = re.compile(r"https?://creativecommons\.org/(?:publicdomain/(?:mark|zero)/1\.0|licenses/publicdomain)/?")
LIMIT = 5
DIGESTS = {64: "sha256", 40: "sha1", 32: "md5"}


def text(value):
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else None
    return nfc(" ".join(value.split())) if isinstance(value, str) else ""


def listing(row):
    title, author = text(row.get("title")), text(row.get("creator"))
    if not title or not author:
        return
    version = re.fullmatch(r"(.+) \((version \d+)\)", title, re.I)
    return Book(version[1] if version else title, author, edition=version[2].lower() if version else "",
                lang=text(row.get("language")))


def restricted(row):
    return any(row.get(key) not in (None, False, "false", "0", "")
               for key in ("is_dark", "dark", "private", "access-restricted-item", "restricted"))


def edition(ident, data):
    """The item record, not the search snippet or its format names, authorizes a file."""
    meta, files = data.get("metadata"), data.get("files")
    if not IDENTIFIER.fullmatch(ident) or not isinstance(meta, dict) or not isinstance(files, list):
        return
    collections = meta.get("collection")
    if isinstance(collections, str):
        collections = [collections]
    if (meta.get("identifier") != ident or meta.get("mediatype") != "audio"
            or not isinstance(collections, list) or "librivoxaudio" not in collections
            or restricted(data) or restricted(meta) or not PUBLIC.fullmatch(text(meta.get("licenseurl")))):
        return
    candidates = [row for row in files if isinstance(row, dict) and isinstance(row.get("name"), str)
                  and row["name"].lower().endswith(".m4b")]
    if len(candidates) != 1:
        return
    row = candidates[0]
    for record in (data, meta, row):
        for key in ("rights", "licenseurl", "license"):
            value = text(record.get(key))
            if record.get(key) and not PUBLIC.fullmatch(value) and value.casefold() not in (
                    "public domain", "public domain mark 1.0"):
                return
    name, size = row["name"], str(row.get("size"))
    if (restricted(row) or not name.isprintable() or name.startswith(".") or name != name.strip()
            or any(c in name for c in "/\\%?#:") or not re.fullmatch(r"[0-9]{1,11}", size)
            or not 0 < int(size) <= MAX_AUDIO_BYTES):
        return
    book = listing(meta)
    if not book:
        return
    book.archive = ident
    book.files = [name]
    book.path = ident + "/" + name
    book.size = int(size)
    book.direct = ARCHIVE + "/download/" + quote(book.path)
    book.release = "ia-" + hashlib.sha256(book.path.encode()).hexdigest()[:16]
    for length, key in DIGESTS.items():
        if row.get(key):
            digest = str(row[key]).lower()
            if len(digest) != length or not re.fullmatch("[0-9a-f]+", digest):
                return
            book.checksum = digest
            break
    return book


def query(terms):
    # Quote tokens independently so missing words and punctuation don't force a phrase.
    branches = []
    for author, title in terms:
        fields = []
        for field, value in (("creator", author), ("title", title)):
            words = re.findall(r"[^\W_]+", value)
            if words:
                fields.append(field + ":(" + " AND ".join(f'"{word}"' for word in words) + ")")
        if fields:
            branches.append("(" + " AND ".join(fields) + ")")
    if not branches:
        raise Problem("Enter an author or title.")
    return "collection:librivoxaudio AND mediatype:audio AND (" + " OR ".join(branches) + ")"


def item(client, ident):
    if not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident):
        raise Problem("Invalid Internet Archive item.")
    return edition(ident, client.read(ARCHIVE + "/metadata/" + ident, as_json=True))


def search(client, terms, wanted, page):
    url = ARCHIVE + "/advancedsearch.php?" + urlencode(
        {"q": query(terms), "fl[]": ["identifier", "title", "creator"], "rows": 10,
         "page": page, "output": "json"}, doseq=True)
    data = client.cached(url, lambda: client.read(url, as_json=True), search_source="archive")
    result = data.get("response")
    if not isinstance(result, dict) or not isinstance(result.get("docs"), list):
        raise Problem("Unrecognized Internet Archive search response.")

    def load(ident):
        # Store the selected fields only. Whole item records include unrelated files and user data.
        book = item(client, ident)
        return asdict(book) if book else None

    seen, books = set(), []
    for row in result["docs"][:10]:
        if not isinstance(row, dict):
            continue
        ident = row.get("identifier")
        if not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident) or ident in seen:
            continue
        preview = listing(row)
        if not preview or not wanted(preview):
            continue
        seen.add(ident)
        try:
            record = client.cached("archive-item-" + ident, lambda: load(ident))
        except Problem as exc:
            client.warnings.append(f"Internet Archive: {exc}")
            if client.cooldown("archive") or "archive.org" in client.blocked:
                client.unavailable["archive"] = str(exc)
                break
        else:
            book = Book(**record) if record else None
            if book and wanted(book):
                books.append(book)
        if len(seen) == LIMIT:
            break
    total = result.get("numFound")
    return books, isinstance(total, int) and total > page * 10


def refresh(client, book):
    """Recheck rights and identity even when resuming a previously complete checkpoint."""
    current = item(client, book.archive)
    if not current or any(getattr(current, k) != getattr(book, k)
                          for k in ("release", "path", "size", "checksum", "title", "author", "edition")):
        raise Problem("Internet Archive item changed or is no longer available. Search again.")
    return current


def open_file(client, book, method, *, part=False):
    return checked_audio(client.request(book.direct, method), book, part)


def verify(book, path):
    if book.checksum:
        algorithm = DIGESTS[len(book.checksum)]
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, algorithm).hexdigest() != book.checksum:
                raise Problem("Internet Archive file checksum mismatch. Download again.")
