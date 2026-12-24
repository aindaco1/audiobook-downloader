"""Golden Audiobooks. Only the article's own audio players are media sources."""
import hashlib
import io
import re
import time
from pathlib import PurePosixPath
from urllib.parse import unquote, urlencode, urlsplit

from bs4 import BeautifulSoup
from mutagen import MutagenError
from mutagen.mp3 import MPEGInfo
from requests import RequestException

from net import GOLDEN, MEDIA, Problem, checked_audio
from select_books import Book, clean_title, language, matches, norm

POST = re.compile(re.escape(GOLDEN) + r"/[a-zA-Z0-9_%.-]+/")


def listing(html):
    doc = BeautifulSoup(html, "html.parser")
    links = doc.select("article h2.title-post a[href]")
    if not links and "nothing matched your search" not in doc.get_text().lower():
        raise Problem("Unrecognized search page.")
    return [(a.get_text(" ", strip=True), a["href"]) for a in links if POST.fullmatch(a["href"])]


def search(client, author, title):
    url = GOLDEN + "/?" + urlencode({"s": norm(title or author)})
    rows = client.cached("golden-search-" + url, lambda: listing(client.read(url)), search_source="golden")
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


PREFIX = 16384


def track_info(client, url):
    """Read just the beginning of an MP3. A partial response's length is not its size."""
    media_path(url, ".mp3")
    with checked_audio(client.request(url, prefix=PREFIX), Book(""), True) as response:
        length = int(response.headers["Content-Length"])
        size = length
        if response.status_code == 206:
            match = re.fullmatch(r"bytes 0-(\d{1,11})/(\d{1,11})", response.headers.get("Content-Range", ""))
            if not match or int(match[1])+1 != length or length != min(PREFIX, int(match[2])):
                raise Problem("Incomplete media headers.")
            size = int(match[2])
        if not 0 < size <= 12_000_000_000:
            raise Problem("Invalid track size.")
        try:
            data = next(response.iter_content(min(length, PREFIX)), b"")
            info = MPEGInfo(io.BytesIO(data))
            if info.sketchy or info.layer != 3 or not info.bitrate:
                return dict(size=size)
            # Xing/VBRI includes full duration. Untagged MP3s give a prefix-only
            # duration, so extrapolate their bitrate and label it an estimate.
            seconds = info.length
            if length < size or len(data) < size:
                if seconds <= len(data)*8/info.bitrate:
                    seconds = (size - info.frame_offset)*8/info.bitrate
            if 0 < seconds < 7*86400:
                return dict(size=size, seconds=seconds, rate=info.sample_rate,
                            channels=info.channels, kbps=round(info.bitrate/1000))
        except (MutagenError, ValueError, OSError, ZeroDivisionError, RequestException):
            pass
        return dict(size=size)


def media_facts(client, book, urls):
    """A short budget and per-track cache keep broad searches responsive."""
    if len(urls) == 1:
        with open_file(client, book, "HEAD") as response:
            book.size = int(response.headers["Content-Length"])
            book.reported["Size"] = f"{book.size / 1e6:.1f} MB"
        return
    start = time.monotonic()
    rows = []
    for url in urls:
        if time.monotonic() - start > 8:
            return
        rows.append(client.cached("golden-track-v2-" + url, lambda: track_info(client, url), 86400))
    book.reported["Source size"] = f'{sum(r["size"] for r in rows)/1e6:.1f} MB'
    if any("seconds" not in r for r in rows):
        return
    book.seconds = round(sum(r["seconds"] for r in rows))
    book.codec = "MP3"
    for key in ("channels", "kbps"):
        if len({r[key] for r in rows}) == 1:
            setattr(book, key, rows[0][key])
    rates = sorted({r["rate"] for r in rows})
    book.reported["Sample rate"] = " / ".join(f"{n/1000:g}" for n in rates) + " kHz"


def enrich(client, book):
    urls = tracks(client, book)
    if len(urls) > 1:
        book.parts = len(urls)
        from join_audio import listing
        if rule := listing(book):
            book.lang = language(rule.get("language")) or book.lang
            book.narrator = rule.get("narrator", "")
            book.reported.update(Publisher=rule.get("publisher"), Released=rule.get("year"))
    else:
        book.path = book.direct = urls[0]
        book.files = [media_path(book.path, ".m4b").name]
        book.annotate(book.files[0])
    try:
        media_facts(client, book, urls)
    except Problem:
        pass  # Optional observations never block a verified transfer.


def open_file(client, book, method, *, part=False):
    media_path(book.path, ".mp3" if part else ".m4b")
    return checked_audio(client.request(book.path, method), book, part)
