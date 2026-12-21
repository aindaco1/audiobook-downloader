"""AudioBook Bay listing and detail pages. No intermediary download buttons."""
import re
from dataclasses import asdict
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup

from net import BAY, Problem
from select_books import Book, HASH, SAVED, author_matches, clean_title, contains, language, matches, norm, titles_for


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


def detail(html, url, title, byline, lang_hint):
    doc = BeautifulSoup(html, "html.parser")
    content = doc.select_one(".postContent")
    if not content:
        raise Problem("Unrecognized book page.")
    info = content.get_text(" ", strip=True).split("Announce URL")[0]
    file_rows = [td.get_text(" ", strip=True) for td in doc.select("table td")]
    audio = [re.match(r"(.+?\.(m4b|mp3|m4a|ogg|flac|opus|aac))(?=\s|$)", row, re.I)
             for row in file_rows]
    files = [f[1] for f in audio if f and f[2].lower() == "m4b"]
    fmt = text(content, ".format") or info.partition("Format:")[2][:12]
    if not files and (any(audio) or "m4b" not in fmt.lower()):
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
    if len(files) > 1:
        # Multiple chapters, parts or readings of the same work are not author packs.
        stem = re.split(r"\s+[\[(]|:", title)[0]
        shared = all(contains(f, stem) or re.search(r"^(?:\d+|chapter|part|disc|cd)\b", f, re.I)
                     for f in files)
        book.bundle |= not shared
    book.bundle |= bool(re.search(r"\b(?:anthology of|collection of (?:short |.{1,40}short )?(?:stories|fiction|novels|tales))\b", info, re.I))
    return book


def search(client, author, title, page, show_all):
    # Follow public pagination. Keep each search bounded even on frequent names.
    seen = set()
    results = []
    before = len(client.warnings)
    more = False
    terms = titles_for(title, author) if title else [author]
    for term in terms:
        url = BAY + "/?" + urlencode({"s": norm(term)})
        for number in range(1, 2 * page + 1):
            if not url:
                break
            try:
                cards, url = client.cached("search-v1-" + url,
                                           lambda: listing(client.read(url), url, number))
            except Problem as exc:
                url = ""
                client.warnings.append(f"AudioBook Bay: {exc}")
                break
            for href, label, byline, language_hint in cards:
                if href in seen or (not show_all and language_hint not in ("English", "Spanish", "")):
                    continue
                if author and byline and not author_matches(byline, author):
                    continue
                if title and not contains(label, term):
                    continue
                seen.add(href)

                def load():
                    client.notify("Checking AudioBook Bay · " + label)
                    item = detail(client.read(href), href, label, byline, language_hint)
                    return asdict(item) if item else None
                try:
                    row = client.cached("book-v1-" + href, load, 86400)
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
            results.extend(missing)
            plural = "s" if len(missing) > 1 else ""
            client.warnings.append(f"Including {len(missing)} saved Bay listing{plural} from {date}.")
    return results, more
