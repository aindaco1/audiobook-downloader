"""I Am Going To Read. Shelf reads and on-demand temporary links only."""
import re
from dataclasses import asdict
from pathlib import PurePosixPath
from urllib.parse import quote, urlsplit

from net import API, FILES, Expired, Problem, checked_audio
from select_books import Book, HASH, clean_title, language, norm


def rating(row):
    value, count = row.get("rating"), row.get("ratingCount")
    if type(value) in (int, float) and 0 < value <= 5 and type(count) is int and count > 0:
        return {"Shelf rating": f"{value:.2f} / 5 ({count:,})"}
    return {}


def parse_shelf(rows, skipped=None):
    for row in rows:
        ident = row.get("hash") if isinstance(row, dict) else None
        if not isinstance(ident, str) or not HASH.fullmatch(ident):
            continue
        audio = [f for f in (row.get("files") or []) if isinstance(f, dict) and f.get("kind") == "audio"]
        count = max(len(audio), row.get("audioCount") or 0)
        primary = row.get("primary") or next(iter(audio), {})
        if (2 <= count <= 255 and row.get("author") and row.get("title") and row.get("audioSize")
                and (primary.get("name") or "").lower().endswith(".mp3")):
            title = clean_title(row["title"], row["author"])
            title = re.sub(r"\s*\(\d{4}\)(?:\s+\d+k(?:bps)?\s+by chapter)?$", "", title, flags=re.I)
            book = Book(title, author=row["author"], release=ident.lower(), shelf=ident.lower(),
                        lang=row.get("language") or "", parts=count, size=int(row["audioSize"]), reported=rating(row))
            book.annotate(row["title"] + " " + primary["name"])
            if not book.collection:
                yield book
                continue
        if len(audio) != 1 or count > 1 or not (audio[0].get("name") or "").lower().endswith(".m4b"):
            if skipped is not None and count and row.get("title") and row.get("author"):
                kind = f"{count} files" if count > 1 else (
                    PurePosixPath(audio[0].get("name") or "").suffix[1:].upper() if audio else "")
                if kind:
                    label = clean_title(row["title"], row["author"])
                    skipped.append((row["author"], label, kind))
            continue
        f = audio[0]
        url = urlsplit(f.get("url") or "")
        if url.netloc and f"https://{url.netloc}" != FILES:
            continue
        path = f.get("path") or f["name"]
        if ".." in PurePosixPath(path).parts or path.startswith("/"):
            continue
        title = row.get("title") or PurePosixPath(f["name"]).stem
        raw = row.get("rawName") or ""
        author = (row.get("author") or "").strip()
        nar = re.search(r"\b(?:narrated|read) by (.+?)(?:\[|\.m4b|$)", raw, re.I)
        narrator = row.get("narrator") or (nar[1].strip() if nar else "")
        title = re.split(r"\s*[-–—]?\s*(?:narrated|read) by ", title, flags=re.I)[0]
        inferred = not author
        if not author:
            for s in (title, raw, f["name"]):
                match = re.search(r"(?<!read)(?<!narrated) by ([^\[\]()]+?)(?:\.m4b|$|\[)", s, re.I)
                if match:
                    author = match[1].strip()
                    break
        # Infer an author from an exact author–title filename pair only when one side
        # agrees with the shelf's independent title field.
        if not author:
            for value in (raw, f["name"]):
                parts = re.split(r"\s+[-–—]\s+", re.sub(r"\.m4b$", "", value, flags=re.I))
                if len(parts) == 2 and norm(title) in (norm(parts[0]), norm(parts[1])):
                    candidate = parts[1] if norm(title) == norm(parts[0]) else parts[0]
                    if not re.search(r"narrat|read by|chapter|part |vol\.|book \d", candidate, re.I):
                        author = candidate.strip()
                        break
        book = Book(clean_title(title, author), author=author, narrator=narrator,
                    release=ident.lower(), shelf=ident.lower(), lang=row.get("language") or "",
                    size=int(f.get("size") or 0), path=path, files=[f["name"]],
                    cover=bool(row.get("embeddedCover")), inferred=inferred, reported=rating(row))
        book.annotate(" ".join([title, raw, f["name"]]))
        yield book


def library(client):
    def load():
        data = client.read(API + "/library", as_json=True)
        if not isinstance(data.get("books"), list):
            raise Problem("Shelf response did not contain a book list.")
        skipped = []
        return [asdict(b) for b in parse_shelf(data["books"], skipped)], skipped
    rows, client.skipped_audio = client.cached("shelf-v4", load, search_source="shelf")
    return [Book(**item) for item in rows]


def lookup(client, prefix):
    if not re.fullmatch(r"[a-fA-F0-9]{8,40}", prefix):
        raise Problem("Use the shelf ID printed by find.")
    matches = [b for b in library(client) if b.shelf.startswith(prefix.lower())]
    if len(matches) != 1:
        raise Problem("Shelf ID is missing or ambiguous. Search again or use a longer ID.")
    return matches[0]


def chapters(client, book):
    def load():
        data = client.read(API + "/chapters?hash=" + book.shelf, as_json=True)
        rows = data.get("chapters")
        if not isinstance(rows, list):
            raise Problem("Chapter information unavailable.")
        named = any(re.search(r"[^\W\d_]", re.sub(r"^(chapter|track|part)\s*\d+$", "",
                                                  c.get("title") or "", flags=re.I)) for c in rows)
        return [str(len(rows)) if rows else "none", named]
    book.chapters, book.named = client.cached("chapters-" + book.shelf, load, 86400)


def open_file(client, book, method, *, part=False):
    ext = ".mp3" if part else ".m4b"
    if not book.path or ".." in book.path.split("/") or not book.path.lower().endswith(ext):
        raise Problem("Invalid shelf file path.")
    for attempt in range(2):
        if not client.key:
            client.key = client.read(API + "/stream-key", as_json=True).get("k")
            if not client.key:
                raise Problem("Shelf returned no temporary link.")
        url = FILES + "/" + quote(book.path, safe="/") + "?k=" + quote(client.key, safe="")
        try:
            response = client.request(url, method)
        except Expired:
            client.key = None
            if attempt:
                raise
            continue
        return checked_audio(response, book, part)


def narrator(client, book):
    def load():
        data = client.read(API + "/details?title=" + quote(book.title, safe=""), as_json=True)
        if norm(book.author) in {norm(name) for name in data.get("authors") or []}:
            return ", ".join(data.get("narrators") or [])
        return ""
    return client.cached("narrator-" + book.shelf, load, 86400)


def enrich(client, book):
    if book.parts:
        from join_audio import listing
        edition = listing(book)
        if edition:
            book.narrator = edition["narrator"]
            book.lang = language(edition["language"])
            book.chapters = str(len(edition["markers"]))
            book.named = any(" — " in row[2] for row in edition["markers"])
        return
    try:
        chapters(client, book)
    except Problem as exc:
        client.warnings.append(f"{book.title} (chapters): {exc}")
    try:
        with open_file(client, book, "HEAD") as response:
            book.direct = response.url
            book.size = int(response.headers["Content-Length"])
    except Problem as exc:
        client.warnings.append(f"{book.title} (link): {exc}")
    if not book.narrator and book.author:
        try:
            book.narrator = narrator(client, book)
        except Problem:
            pass  # optional catalog data
