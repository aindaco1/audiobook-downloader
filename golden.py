"""Golden Audiobooks. Only the article's own audio players are media sources."""
import hashlib
import re
import time
from pathlib import PurePosixPath
from urllib.parse import unquote, urlencode, urlsplit

from bs4 import BeautifulSoup

from net import GOLDEN, MEDIA, Problem, checked_audio
from select_books import Book, clean_title, matches

POST = re.compile(re.escape(GOLDEN) + r"/[a-zA-Z0-9_%.-]+/")


def listing(html):
    doc = BeautifulSoup(html, "html.parser")
    links = doc.select("article h2.title-post a[href]")
    if not links and "nothing matched your search" not in doc.get_text().lower():
        raise Problem("Unrecognized search page.")
    return [(a.get_text(" ", strip=True), a["href"]) for a in links if POST.fullmatch(a["href"])]


def search(client, author, title):
    url = GOLDEN + "/?" + urlencode({"s": title or author})
    rows = client.cached("golden-search-" + url, lambda: listing(client.read(url)))
    books = []
    for label, page in rows:
        fields = re.split(r"\s+[-–—]\s+", label, maxsplit=1)
        by, name = fields if len(fields) == 2 else ("", label)
        name = re.sub(r"\s+audio\s*book\b.*$", "", name, flags=re.I)
        b = Book(clean_title(name, by), by, golden=page, release="ga-" + hashlib.sha256(page.encode()).hexdigest()[:16])
        b.annotate(label)
        if matches(b, author, title):
            books.append(b)
    return books


def media_path(url, extension):
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise Problem("Invalid embedded audio URL.") from None
    raw = unquote(parsed.path)
    if (not url.startswith((MEDIA + "/wp-content/uploads/", GOLDEN + "/wp-content/uploads/"))
            or not raw.lower().endswith(extension) or ".." in raw.split("/") or "\\" in raw
            or not raw.isprintable() or parsed.fragment or (parsed.query and not re.fullmatch(r"_=\d+", parsed.query))):
        raise Problem("Unsupported embedded audio URL. Use the listening page.")
    return PurePosixPath(raw)


def tracks(client, book):
    if not POST.fullmatch(book.golden):
        raise Problem("Invalid Golden Audiobooks page.")
    def load():
        doc = BeautifulSoup(client.read(book.golden), "html.parser")
        urls = []
        for player in doc.select("article .post-single audio"):
            source = player.select_one("source[src]")
            urls.append(player.get("src") or (source["src"] if source else ""))
        return urls
    urls = client.cached("golden-audio-" + book.golden, load)
    if len(urls) == 1:
        media_path(urls[0], ".m4b")
    elif 2 <= len(urls) <= 255 and not book.collection:
        paths = [media_path(u, ".mp3") for u in urls]
        from join_audio import check_order
        check_order(paths)
    else:
        raise Problem("No single M4B or ordered MP3 set. Use the listening page.")
    return urls


def media_size(client, urls):
    """Count only validated headers. Skip large sets and incomplete totals."""
    if not urls or len(urls) > 16:
        return 0

    def load():
        total = 0
        start = time.monotonic()
        part = len(urls) > 1
        for url in urls:
            if time.monotonic() - start > 6:
                raise Problem("Incomplete header check.")
            with checked_audio(client.request(url, "HEAD"), Book(""), part) as response:
                if response.status_code != 200:
                    raise Problem("No complete media headers.")
                total += int(response.headers["Content-Length"])
        return total

    try:
        return client.cached("golden-size-v1-" + "\n".join(urls), load, 86400)
    except Problem:
        return 0


def enrich(client, book):
    urls = tracks(client, book)
    if len(urls) > 1:
        book.parts = len(urls)
    else:
        book.path = book.direct = urls[0]
        book.files = [media_path(book.path, ".m4b").name]
    size = media_size(client, urls)
    if size:
        # Header observations can expire. Verify each file again when downloading.
        book.reported["Size"] = f"{size / 1e6:.1f} MB"


def open_file(client, book, method, *, part=False):
    media_path(book.path, ".mp3" if part else ".m4b")
    return checked_audio(client.request(book.path, method), book, part)
