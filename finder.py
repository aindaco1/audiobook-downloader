"""Combine selected providers and rank editions by work."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import re
import time

import archive_org
import bay
import golden
import shelf
import search_query
import soulseek
from net import Problem, Stalled
from network import SOURCES
from select_books import (Book, SAVED, author_spelling, grouped,
                          merge, norm, rank, work_key)

PAGE_SIZE = 5
ORDERS = {"preferred": "Preferred", "size": "Completed size ↑", "size-desc": "Completed size ↓",
          "network": "Network A–Z", "network-desc": "Network Z–A"}


def provider_id(b):
    if b.archive:
        return "archive"
    return "soulseek" if b.soul else "golden" if b.golden else "shelf" if b.shelf else "bay"


def provider_name(b):
    return SOURCES[provider_id(b)]


def completed_size(b):
    """For display and ranking. Never verify bytes against a rounded listing or join estimate."""
    if b.parts:
        if 60 <= b.seconds <= 7 * 86400:
            # 128 kb/s AAC plus four bytes per frame in the MP4 sample table.
            rate = 48000 if "48 kHz" in b.reported.get("Sample rate", "") else 44100
            return round(b.seconds * (16_000 + rate * 4 / 1024))
    elif 0 < b.size < 2**63:
        return b.size
    elif size := bay.amount(b.reported.get("Size", "").lstrip("≈")):
        # Golden formats Content-Length in decimal MB. Bay uses powers of 1024.
        total = bay.size_bytes(*size, base=1000 if b.golden else 1024)
        if 0 < total < 2**63:
            return total


def display_books(books, order, m4b_only):
    if m4b_only:
        books = [b for b in books if b.single_m4b]
    if order == "preferred":
        return books
    if order.startswith("network"):
        return sorted(books, key=provider_name, reverse=order == "network-desc")

    def by_size(b):
        size = completed_size(b)
        return (size is None, (size or 0) * (-1 if order == "size-desc" else 1))

    return sorted(books, key=by_size)


def remember(client, book):
    """Short-lived CLI selection. No account credentials or signed shelf URLs."""
    if book.magnet and re.fullmatch(r"[a-f0-9]{40}", book.release):
        client.store(client.cache / ("bay-" + book.release + ".json"),
                     asdict(replace(book, shelf="", direct="", soul="", golden="")))
    if book.soul or book.golden or book.archive:
        client.store(client.cache / (book.release + ".json"), asdict(book))


def lookup(client, ident):
    if re.fullmatch(r"bay-[a-f0-9]{40}", ident):
        for b in bay.saved("", "")[0]:
            if b.release == ident[4:]:
                return b
    elif not re.fullmatch(r"(ss|ga|ia)-[a-f0-9]{16}", ident):
        return shelf.lookup(client, ident)
    path = client.cache / (ident + ".json")
    try:
        if time.time() - path.stat().st_mtime < 3600:
            book = Book(**json.loads(path.read_text()))
            if ident == "bay-" + book.release and book.magnet:
                return book
            if book.release == ident and ((book.soul and ident.startswith("ss-")) or
                                          (book.archive and ident.startswith("ia-")) or
                                          (book.golden and ident.startswith("ga-"))):
                return book
    except (OSError, ValueError, TypeError):
        pass
    raise Problem("This selection is missing or expired. Search again.")


def extra_sources(client, author, title, sources):
    key = (author, title)
    search_peers = "soulseek" in sources
    books = []
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = None
        if search_peers and key not in client.peers:
            client.notify("Searching Soulseek for single M4Bs…")
            pending = worker.submit(lambda: asyncio.run(soulseek.collect(author, title)))
        if "golden" in sources:
            client.notify("Searching Golden Audiobooks…")
            try:
                books.extend(golden.search(client, author, title))
            except Problem as exc:
                client.warnings.append(f"Golden Audiobooks: {exc}")
        if pending:
            started = time.monotonic()
            try:
                while not pending.done():
                    client.notify(f"Waiting for Soulseek replies · {int(time.monotonic()-started)}s")
                    time.sleep(.3)
                client.peers[key] = pending.result()
                if not client.peers[key]:
                    client.warnings.append("Soulseek: No public M4Bs or ordered tracks matched this search.")
            except (Problem, OSError) as exc:
                if isinstance(exc, (Stalled, OSError)):
                    client.unavailable["soulseek"] = str(exc)
                client.warnings.append(f"Soulseek: {exc}")
        if search_peers:
            books.extend(client.peers.get(key, []))
    return books


def find(client, *, author="", title="", page=1, show_all=False, source="both", literal=False):
    """Omit pagination with page=None. Keep numbered pages for terminal callers."""
    author, title = author.strip(), title.strip()
    if not (author or title) or any(value and not norm(value) for value in (author, title)):
        raise Problem("Enter an author or title.")
    if page is not None and (type(page) is not int or page < 1):
        raise Problem("Enter a positive page number.")
    if isinstance(source, str):
        source = {"both": ("shelf", "bay"), "all": SOURCES}.get(source, [source])
    sources = set(source)
    if "soulseek" in sources and not soulseek.ENABLED.is_file():
        sources.discard("soulseek")
    if not sources:
        raise Problem("Select at least one available search network.")
    searches = [((author, title), [], [])] if literal else search_query.plans(author, title)
    if "saved" in sources:
        library, date = bay.saved("", "")
        client.warnings.append(f"Saved Bay listings from {date}.")
    elif "shelf" in sources:
        client.notify("Searching I Am Going To Read…")
        try:
            library = shelf.library(client)
        except Problem as exc:
            client.unavailable["shelf"] = str(exc)
            library = [Book(**row) for row in SAVED["shelf"]]
            client.warnings.append(f"Shelf: {exc} Checking saved shelf listings.")
        if author and not literal and len(searches) == 1 and searches[0][0][0] == author:
            names = {b.author for b in library} | {row[0] for row in client.skipped_audio}
            names.update(row["author"] for row in SAVED["editions"])
            corrected = author_spelling(author, names)
            if corrected != author:
                client.warnings.append(f"Searching for {corrected} (entered {author}).")
                searches = search_query.plans(corrected, title)
    else:
        library = []

    def wanted(book):
        return any(search_query.accepts(book, plan) for plan in searches)

    books = [b for b in library if wanted(b)]
    if not books:
        skipped = [f"{name} ({kind})" for by, name, kind in client.skipped_audio if wanted(Book(name, by))]
        if skipped:
            client.warnings.append("Shelf matches outside the single-M4B filter · " + ", ".join(skipped[:3]))
    terms = list(dict.fromkeys(plan[0] for plan in searches))
    if sources & {"golden", "soulseek"}:
        for by, name in terms:
            books.extend(b for b in extra_sources(client, by, name, sources) if wanted(b))
        books = merge(books)
    # Keep earlier groups stable when expanding provider pagination.
    seen = set()
    more_bay = "bay" in sources
    more_archive = "archive" in sources
    title = terms[0][1]
    pages = [None] if page is None else range(1, page + 1)
    for number in pages:
        if more_archive:
            client.notify("Searching Internet Archive…")
            try:
                extra, more_archive = archive_org.search(client, terms, wanted, number or 1)
                books = merge(books + extra)
            except Problem as exc:
                more_archive = False
                client.unavailable["archive"] = str(exc)
                client.warnings.append(f"Internet Archive: {exc}")
        if more_bay:
            more_bay = False
            for by, name in terms:
                client.notify(f"Searching AudioBook Bay…  ·  {len(books)} matches so far")
                extra, next_page = bay.search(client, by, name, number, show_all)
                more_bay |= next_page
                books = merge(books + [b for b in extra if wanted(b)])
        visible = books if show_all else [b for b in books if b.visible(title)]
        hidden = len(books) - len(visible)
        if seen:
            visible = [b for b in visible if work_key(b) not in seen]
        groups = grouped(visible, title)
        current = groups if page is None else groups[:PAGE_SIZE]
        if number != page:
            seen.update(work_key(group[0]) for group in current)
    selections = []
    for group in current:
        for b in group:
            if b.shelf:
                client.notify(("Checking MP3 edition · " if b.parts else "Checking direct link · ") + b.title)
                shelf.enrich(client, b)
            elif b.golden:
                client.notify("Checking Golden Audiobooks · " + b.title)
                try:
                    golden.enrich(client, b)
                except Problem as exc:
                    client.warnings.append(f"Golden Audiobooks · {b.title}: {exc}")
        ordered = rank(group)
        shown = ordered if show_all else ordered[:1]
        if not show_all:
            for test in (lambda b: b.soul, lambda b: b.direct or b.parts,
                         lambda b: b.soul and b.parts, lambda b: b.archive):
                alternate = next((b for b in ordered if test(b)), None)
                if alternate and alternate not in shown:
                    shown.append(alternate)
            shown.sort(key=ordered.index)
        selections.append(shown)
    return selections, hidden, more_bay or more_archive or len(groups) > len(current)
