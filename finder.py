"""Combine free providers and inspect just the visible page of books."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import re
import time

import bay
import golden
import shelf
import soulseek
from net import Problem
from select_books import (Book, SAVED, author_matches, author_spelling, contains, grouped,
                          matches, merge, norm, rank, work_key)

PAGE_SIZE = 5


def remember(client, book):
    """Short-lived CLI selection. No account credentials or signed shelf URLs."""
    if book.magnet and re.fullmatch(r"[a-f0-9]{40}", book.release):
        client.store(client.cache / ("bay-" + book.release + ".json"),
                     asdict(replace(book, shelf="", direct="", soul="", golden="")))
    if book.soul or book.golden:
        client.store(client.cache / (book.release + ".json"), asdict(book))


def lookup(client, ident):
    if re.fullmatch(r"bay-[a-f0-9]{40}", ident):
        for b in bay.saved("", "")[0]:
            if b.release == ident[4:]:
                return b
    elif not re.fullmatch(r"(ss|ga)-[a-f0-9]{16}", ident):
        return shelf.lookup(client, ident)
    path = client.cache / (ident + ".json")
    try:
        if time.time() - path.stat().st_mtime < 3600:
            book = Book(**json.loads(path.read_text()))
            if ident == "bay-" + book.release and book.magnet:
                return book
            if book.release == ident and ((book.soul and ident.startswith("ss-")) or
                                          (book.golden and ident.startswith("ga-"))):
                return book
    except (OSError, ValueError, TypeError):
        pass
    raise Problem("This selection is missing or expired. Search again.")


def extra_sources(client, author, title, source):
    key = (author, title)
    search_peers = source == "soulseek" or (source == "all" and soulseek.ENABLED.is_file())
    books = []
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = None
        if search_peers and key not in client.peers:
            client.notify("Searching Soulseek for single M4Bs…")
            pending = worker.submit(lambda: asyncio.run(soulseek.collect(author, title)))
        if source in ("all", "golden"):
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
                    client.warnings.append("Soulseek: no matching unlocked M4B replies during this search.")
            except (Problem, OSError) as exc:
                client.warnings.append(f"Soulseek: {exc}")
        if search_peers:
            books.extend(client.peers.get(key, []))
    return books


def find(client, *, author="", title="", page=1, show_all=False, source="both"):
    if not (norm(author) or norm(title)) or page < 1:
        raise Problem("Enter an author or title and a positive page number.")
    books, more = [], False
    if source == "saved":
        books, date = bay.saved(author, title)
        client.warnings.append(f"Saved Bay listings from {date}.")
    elif source in ("both", "shelf", "all"):
        client.notify("Searching I Am Going To Read…")
        try:
            library = shelf.library(client)
        except Problem as exc:
            library = [Book(**row) for row in SAVED["shelf"]]
            client.warnings.append(f"Shelf: {exc} Checking saved shelf listings.")
        if author:
            names = {b.author for b in library} | {row[0] for row in client.skipped_audio}
            names.update(row["author"] for row in SAVED["editions"])
            corrected = author_spelling(author, names)
            if corrected != author:
                client.warnings.append(f"Searching for {corrected} (entered {author}).")
                author = corrected
        books = [b for b in library if matches(b, author, title)]
        if not books:
            skipped = [f"{name} ({kind})" for by, name, kind in client.skipped_audio
                       if (not author or author_matches(by, author)) and (not title or contains(name, title))]
            if skipped:
                client.warnings.append("Shelf matches outside the single-M4B filter · " + ", ".join(skipped[:3]))
    if source in ("all", "golden", "soulseek"):
        books.extend(extra_sources(client, author, title, source))
    # Freeze earlier work groups before expanding Bay pagination. Later results cannot
    # move an unseen title onto a page already passed.
    seen = set()
    for number in range(1, page + 1):
        if source in ("all", "both", "bay") and (number == 1 or more):
            client.notify(f"Searching AudioBook Bay…  ·  {len(books)} matches so far")
            extra, more = bay.search(client, author, title, number, show_all)
            books = merge(books + extra)
        hidden = sum(not b.visible(title) for b in books)
        groups = grouped([b for b in books if (show_all or b.visible(title)) and work_key(b) not in seen], title)
        current = groups[:PAGE_SIZE]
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
            for test in (lambda b: b.soul, lambda b: b.direct or b.parts):
                alternate = next((b for b in ordered if test(b)), None)
                if alternate and alternate not in shown:
                    shown.append(alternate)
            shown.sort(key=ordered.index)
        selections.append(shown)
    return selections, hidden, more or len(groups) > PAGE_SIZE
