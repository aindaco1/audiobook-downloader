"""AudioBook Bay listing and detail pages. No intermediary download buttons."""
import re
from decimal import Decimal
from email.utils import parsedate_to_datetime
from dataclasses import asdict
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from net import BAY, Problem
from select_books import Book, HASH, SAVED, clean_title, contains, language, matches, norm, titles_for


def text(node, selector):
    return " ".join(e.get_text(" ", strip=True) for e in node.select(selector))


def lang(node):
    m = re.search(r"Language:\s*(.*?)\s*(?:Keywords:|$)", text(node, ".postInfo"), re.I)
    return language(m[1]) if m else ""


def listing(html, url, number):
    doc = BeautifulSoup(html, "html.parser")
    cards = []
    for post in doc.select(".post"):
        link = post.select_one(".postTitle a[href]")
        if not link:
            continue
        href = urljoin(url, link["href"])
        if not href.startswith(BAY + "/abss/"):
            continue
        label = link.get_text(" ", strip=True)
        title, _, author = label.rpartition(" - ")
        fmt = re.search(r"Format:\s*([^/]+)", text(post, ".postContent"))
        if fmt and re.fullmatch(r"(?:MP3|M4A|FLAC|OGG|AAC|OPUS)", fmt[1].strip(), re.I):
            continue
        cards.append([href, title.strip() or label, author.strip() if title else "", lang(post)])
    next_link = doc.select_one(f'a[title="{number+1}"][href*="/page/"]')
    nxt = urljoin(url, next_link["href"]) if next_link else ""
    if not nxt.startswith(BAY + "/page/"):
        nxt = ""
    if not doc.select_one(".postTitle, #searchform") and not cards:
        raise Problem("Unrecognized search response.")
    return cards, nxt


def magnet_link(ref, title):
    return "magnet:?xt=urn:btih:" + ref + "&dn=" + quote(title, safe="") if HASH.fullmatch(ref) else ""


def saved(author, title):
    books = [Book(**row) for row in SAVED["editions"]]
    for book in books:
        book.magnet = magnet_link(book.release, book.title)
    return [book for book in books if matches(book, author, title)], SAVED["date"]


SIZE = re.compile(r"([\d,]+(?:\.\d+)?)\s*([KMGT]?i?B)s?\s*$", re.I)


def amount(text):
    match = SIZE.fullmatch(text.strip())
    if match and re.fullmatch(r"(?:\d{1,9}|\d{1,3}(?:,\d{3})+)(?:\.\d{1,4})?", match[1]):
        unit = match[2].upper().replace("I", "i")
        value = Decimal(match[1].replace(",", ""))
        if value:
            return value, unit


def size_bytes(value, unit, base=1024):
    return round(value * base**("B", "KB", "MB", "GB", "TB").index(unit.replace("i", "")))


def sizes(book, rows):
    """Prefer the selected audio. Keep ancillary files out of its size."""
    items = []
    combined = None
    for row in rows:
        cells = [td.get_text(" ", strip=True) for td in row.select("td")]
        if not cells:
            continue
        if len(cells) > 1 and norm(cells[0]) == "combined file size":
            combined = amount(cells[1])
        elif len(cells) > 1 and norm(cells[0]) == "creation date":
            try:
                book.reported["Torrent created"] = parsedate_to_datetime(cells[1]).date().isoformat()
            except (ValueError, TypeError, OverflowError):
                pass
        else:
            match = re.match(r"^.+?\.m4b\s+(.+)$", " ".join(cells), re.I)
            if match and (size := amount(match[1])):
                items.append(size)
    if items and len(items) == len(book.files):
        units = {unit for _, unit in items}
        if len(units) == 1:
            book.reported["Size"] = f"{sum(v for v, _ in items)} {items[0][1]}"
        elif all(unit in ("B", "KB", "MB", "GB", "TB") for unit in units):
            total = sum(size_bytes(v, unit) for v, unit in items)
            book.reported["Size"] = f"≈{total/1024**2:.2f} MB"
    if combined:
        total = f"{combined[0]} {combined[1]}"
        if total != book.reported.get("Size"):
            book.reported["Torrent total"] = total


def listing_facts(book, doc, info):
    sizes(book, doc.select("table tr"))
    categories = [a.get_text(" ", strip=True) for a in doc.select('.postInfo a[rel~="category"]')]
    if categories:
        book.reported["Category"] = ", ".join(dict.fromkeys(categories[:4]))[:120]
    if len(book.files) <= 1:
        duration = re.search(r"\b(?:length|duration|run\s*time)\s*[:–-]\s*(\d{1,3}):([0-5]\d):([0-5]\d)\b", info, re.I)
        if duration:
            h, m, s = map(int, duration.groups())
            book.seconds = h*3600 + m*60 + s
        else:
            duration = re.search(r"\b(\d{1,3})\s*(?:hours?|hrs?|h)\s*(?:and|,)?\s*(\d{1,2})\s*(?:minutes?|mins?|m)\b", info, re.I)
            if duration and int(duration[2]) < 60:
                book.seconds = int(duration[1])*3600 + int(duration[2])*60
        count = re.search(r"\b(?:chapters\s*:\s*(\d{1,3})|(\d{1,3})\s+(?:named |embedded )?chapters)\b", info, re.I)
        if count and not book.chapters.isdecimal():
            book.chapters = str(int(count[1] or count[2]))


def detail(html, url, title, byline, lang_hint):
    doc = BeautifulSoup(html, "html.parser")
    content = doc.select_one(".postContent")
    if not content:
        raise Problem("Unrecognized book page.")
    info = content.get_text(" ", strip=True).split("Announce URL")[0]
    file_rows = [td.get_text(" ", strip=True) for td in doc.select("table td")]
    audio = [re.match(r"(.+?\.(m4b|mp3|m4a|ogg|flac|opus|aac|wav))(?=\s|$)", row, re.I)
             for row in file_rows]
    files = [f[1] for f in audio if f]
    fmt = text(content, ".format") or info.partition("Format:")[2][:12]
    if not any(f.lower().endswith(".m4b") for f in files) and (files or "m4b" not in fmt.lower()):
        return None
    author = ", ".join(a.get_text(" ", strip=True) for a in content.select(".author")) or byline
    narrator = ", ".join(a.get_text(" ", strip=True) for a in content.select(".narrator"))
    ref = ""
    for label, value in zip(file_rows, file_rows[1:]):
        if norm(label) == "info hash" and HASH.fullmatch(value):
            ref = value.lower()
            break
    magnet = ""
    for a in doc.select('a[href^="magnet:?"]'):
        xt = parse_qs(urlsplit(a["href"]).query).get("xt", [""])[0]
        if xt.startswith("urn:btih:") and HASH.fullmatch(xt[9:]) and (not ref or xt[9:].lower() == ref):
            ref, magnet = xt[9:].lower(), a["href"]
            break
    if ref and not magnet:
        magnet = magnet_link(ref, title)
    book = Book(clean_title(title, author), author, narrator, lang(doc) or lang_hint,
                release=ref, bay=url, magnet=magnet, files=files)
    book.annotate(title + " " + info)
    listing_facts(book, doc, info)
    if len(files) > 1:
        # Multiple chapters, parts or readings of the same work are not author packs.
        stem = re.split(r"\s+[\[(]|:", title)[0]
        shared = all(contains(f, stem) or re.search(r"^(?:\d+|chapter|part|disc|cd)\b", f, re.I)
                     for f in files)
        book.bundle |= not shared
    book.bundle |= bool(re.search(r"\b(?:anthology of|collection of (?:short |.{1,40}short )?(?:stories|fiction|novels|tales))\b", info, re.I))
    return book


def search(client, author, title, page, show_all):
    # A numbered terminal page requests two more listing pages per term.
    seen = set()
    results = []
    before = len(client.warnings)
    more = False
    terms = titles_for(title, author) if title else [author]
    for term in terms:
        url = BAY + "/?" + urlencode({"s": norm(term)})
        visited = set()
        while url and (page is None or len(visited) < 2 * page):
            if url in visited:
                client.warnings.append("AudioBook Bay: Repeated page. Results may be incomplete.")
                url = ""
                break
            visited.add(url)
            try:
                cards, url = client.cached("search-v1-" + url, lambda: listing(client.read(url), url, len(visited)),
                                           search_source="bay")
            except Problem as exc:
                url = ""
                client.warnings.append(f"AudioBook Bay: {exc}")
                break
            for href, label, byline, language_hint in cards:
                if href in seen or (not show_all and language_hint not in ("English", "Spanish", "")):
                    continue
                if not matches(Book(label, byline), author if byline else "", term if title else ""):
                    continue
                seen.add(href)

                def load():
                    client.notify("Checking AudioBook Bay · " + label)
                    item = detail(client.read(href), href, label, byline, language_hint)
                    return asdict(item) if item else None
                try:
                    row = client.cached("book-v3-" + href, load, 86400, search_source="bay")
                except Problem as exc:
                    client.warnings.append(f"AudioBook Bay: {exc}")
                    continue
                if row:
                    book = Book(**row)
                    if matches(book, author, title):
                        results.append(book)
        more |= bool(url)
    if len(client.warnings) != before:
        fallback, date = saved(author, title)
        found = {r.bay for r in results}
        missing = [b for b in fallback if b.bay not in found]
        if missing:
            client.unavailable.setdefault("bay", "Only saved listings available for some matches.")
            results.extend(missing)
            plural = "s" if len(missing) > 1 else ""
            client.warnings.append(f"Including {len(missing)} saved Bay listing{plural} from {date}.")
    return results, more
