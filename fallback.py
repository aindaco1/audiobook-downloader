"""Bounded failover for one selected work. Never reuse bytes between sources."""
from dataclasses import replace
import hashlib
import re

import audio
import finder
import library
from network import AUTOMATIC
from net import Problem, Stalled
from select_books import Book, author_matches, language, norm, preferred_files, titles_for


def titles(book):
    name = library.title_name(book)
    name = re.sub(r"^Culture,? (?:Book )?#?4\s*[-–—]\s*"
                  r"|\s*[-–—]\s*(?:A Novel|Culture Series,? Book 4)$", "", name, flags=re.I)
    return titles_for(name, library.author_name(book.author))


def source(book):
    if book.archive:
        return finder.provider_name(book)
    if book.soul:
        return "Soulseek"
    if book.shelf:
        return "Shelf"
    return "Golden" if book.golden else "BitTorrent"


def routes(book):
    if book.archive:
        return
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
        if (not b.release or not b.single_m4b
                or b.chapters in ("none", "0", "1") or b.edition not in ("", "unabridged")
                or b.lang not in ("", "English", "Spanish") or (b.collection and not book.published)
                or not same_author(book, b.author) or not names.intersection(map(norm, titles(b)))):
            continue
        for route in routes(b):
            key = source(route), route.release
            if key not in seen:
                seen.add(key)
                options.append(route)
    return preferred_files(options)


class Mismatch(Problem):
    pass


def verify(book, path, report):
    """Check the actual file before audio.download can link it into the library."""
    m = report["metadata"]
    item = Book(audio.recording_title(m), m.get("author") or "")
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


def rejection_marker(client, book):
    """Remember rejected editions for this job without storing a peer path or URL."""
    if client.workspace:
        key = f"{source(book)}\0{book.release}\0{book.size}"
        return client.workspace / ("rejected-" + hashlib.sha256(key.encode()).hexdigest())


def alternatives(client, book, directory=None, progress=lambda line: None, *, rejected=None):
    if not book.author or (book.collection and not book.published):
        return
    author = library.author_name(book.author)
    offers = []
    previous = client.notify
    client.notify = lambda line: progress("Alternatives · " + line)
    try:
        for title in titles(book):
            client.peers.pop((author, title), None)
            groups, _, _ = finder.find(client, author=author, title=title,
                                       source=AUTOMATIC, show_all=True, literal=True)
            offers.extend(b for group in groups for b in group)
    finally:
        client.notify = previous
    choices = []
    for candidate in candidates(book, offers):
        marker = rejection_marker(client, candidate)
        if marker and marker.exists():
            if rejected is not None:
                rejected.append("Skipped a previously rejected edition.")
            continue
        choices.append(candidate)
        if len(choices) == 4:
            break
    for i, b in enumerate(choices, 1):
        progress(f"Alternative {i}/{len(choices)} · {source(b)} · {b.title}")
        try:
            # Use the selected work's clean name, even for a numbered peer file.
            name = library.title_name(b)
            title = next((t for t in titles(book) if norm(t) == norm(name)), titles(book)[0])
            choice = replace(b, title=title, author=book.author, inferred=False)
            return audio.download(client, choice, directory, progress, validate=lambda p, r: verify(book, p, r))
        except Stalled as exc:
            progress(f"{source(b)} · {exc}")
        except (Mismatch, audio.InvalidAudio) as exc:
            progress(f"{source(b)} · {exc}")
            if rejected is not None:
                rejected.append(str(exc))
            if marker := rejection_marker(client, b):
                marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                marker.touch(mode=0o600, exist_ok=False)
    progress("No suitable alternate M4B found")


def download(client, book, directory=None, progress=lambda line: None, *, auto=True, artwork=True, metadata=False, names=False):
    if book.parts:
        return audio.download(client, book, directory, progress, artwork=artwork, metadata=metadata, names=names)
    try:
        return audio.download(client, book, directory, progress)
    except Stalled as exc:
        if not auto or not book.author or book.archive:
            raise
        progress(f"{exc} Checking other sources…")
        rejected = []
        result = alternatives(client, book, directory, progress, rejected=rejected)
        if result:
            return result
        detail = f" {rejected[0]}" if rejected else ""
        raise type(exc)(f"{exc} No verified alternative available.{detail}") from None
