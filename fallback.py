"""Bounded failover for one selected work. Never reuse bytes between sources."""
from dataclasses import replace
import re

import audio
import finder
import library
from net import Problem, Stalled
from select_books import Book, author_matches, language, norm, rank, titles_for


def titles(book):
    name = library.title_name(book)
    name = re.sub(r"^(?:0\d+\s+|Culture,? (?:Book )?#?4\s*[-–—]\s*)"
                  r"|\s*[-–—]\s*(?:A Novel|Culture Series,? Book 4)$", "", name, flags=re.I)
    return titles_for(name, library.author_name(book.author))


def source(book):
    if book.soul:
        return "Soulseek"
    if book.shelf:
        return "Shelf"
    return "Golden" if book.golden else "BitTorrent"


def routes(book):
    if book.soul or (book.direct and (book.shelf or book.golden)):
        yield book
    if book.magnet and book.release:
        yield replace(book, shelf="", golden="", direct="", soul="")


def same_author(book, author):
    return bool(author and author_matches(author, library.author_name(book.author)))


def candidates(book, offers):
    """Keep precise matches. The same hash on a different transport can still work."""
    if not book.author or (book.collection and not book.published):
        return []
    names = {norm(t) for t in titles(book)}
    seen = {(source(book), book.release)}
    options = []
    for b in [book, *offers]:
        if (not b.release or b.parts or len(b.files) != 1 or not b.files[0].lower().endswith(".m4b")
                or b.chapters in ("none", "0", "1") or b.edition not in ("", "unabridged")
                or b.lang not in ("", "English", "Spanish") or (b.collection and not book.published)
                or not same_author(book, b.author) or not names.intersection(map(norm, titles(b)))):
            continue
        for route in routes(b):
            key = source(route), route.release
            if key not in seen:
                seen.add(key)
                options.append(route)
    # Stable sort retains the usual quality and queue tie breakers.
    return sorted(rank(options), key=lambda b: (
        {"English": 0, "": 1, "Spanish": 2}[b.lang],
        not b.named, not b.chapters, not b.direct))


class Mismatch(Problem):
    pass


def verify(book, path, report):
    """Check the actual file before audio.download can link it into the library."""
    m = report["metadata"]
    item = Book(m.get("title") or m.get("album") or "", m.get("author") or "")
    if (not item.title or not same_author(book, item.author)
            or not set(map(norm, titles(book))).intersection(map(norm, titles(item)))
            or re.search(r"\b(?:abridged|dramatized|dramatised)\b", item.title, re.I)):
        raise Mismatch("Title or author could not be confirmed.")
    if len(report["chapters"]) < 2 or any(
            w.startswith(("Gap before", "Unmarked tail")) or "invalid timing" in w for w in report["warnings"]):
        raise Mismatch("Missing or invalid chapters.")
    lang = language(m.get("language") or "")
    if not lang:
        from speech_check import suggest
        try:
            lang = language(suggest(path, report, check_numbers=False).get("language", ""))
        except Problem:
            pass
    if lang not in ("English", "Spanish"):
        raise Mismatch("Could not confirm English or Spanish.")


def alternatives(client, book, directory=None, progress=lambda line: None):
    if not book.author or (book.collection and not book.published):
        return
    author = library.author_name(book.author)
    offers = []
    previous = client.notify
    client.notify = lambda line: progress("Alternatives · " + line)
    try:
        for title in titles(book):
            client.peers.pop((author, title), None)
            groups, _, _ = finder.find(client, author=author, title=title, source="all", show_all=True)
            offers.extend(b for group in groups for b in group)
    finally:
        client.notify = previous
    choices = candidates(book, offers)[:4]
    for i, b in enumerate(choices, 1):
        progress(f"Alternative {i}/{len(choices)} · {source(b)} · {b.title}")
        try:
            # Use the selected work's clean name, even for a numbered peer file.
            name = library.title_name(b)
            title = next((t for t in titles(book) if norm(t) == norm(name)), titles(book)[0])
            choice = replace(b, title=title, author=book.author, inferred=False)
            return audio.download(client, choice, directory, progress, validate=lambda p, r: verify(book, p, r))
        except (Stalled, Mismatch, audio.InvalidAudio) as exc:
            progress(f"{source(b)} · {exc}")
    progress("No suitable alternate M4B found")


def download(client, book, directory=None, progress=lambda line: None, *, auto=True, artwork=True):
    if book.parts:
        return audio.download(client, book, directory, progress, artwork=artwork)
    try:
        return audio.download(client, book, directory, progress)
    except Stalled as exc:
        if not auto or not book.author:
            raise
        progress(f"{exc} Checking other sources…")
        result = alternatives(client, book, directory, progress)
        if result:
            return result
        raise Stalled(f"{exc} No verified alternative available.") from None
