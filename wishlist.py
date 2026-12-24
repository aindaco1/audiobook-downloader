"""A private list of works, independent of provider listings and download jobs."""
import csv
import errno
import fcntl
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path
import re
import time

import book_actions
import finder
import library
import preferences
from net import Client, Problem
from select_books import Book, norm, preferred_files


def key(value):
    return norm(value).replace(" ", "")


def work_id(title, author):
    return hashlib.sha256(f"{key(title)}\0{key(author)}".encode()).hexdigest()[:16]


def entry(title, author=""):
    title, author = (" ".join(s.split()) for s in (title, author))
    if not key(title) or (author and not key(author)) or max(len(title), len(author)) > 400:
        raise Problem("Enter a book title and, optionally, its author. Use up to 400 characters per field.")
    return dict(id=work_id(title, author), title=title, author=author)


def edition_entry(book):
    return entry(library.title_name(book), library.author_name(book.author) if book.author else "")


@contextmanager
def _locked(seeds):
    home = preferences.HOME
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "wishlist.json"
    with (home / "wishlist.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = json.loads(path.read_text()) if path.exists() else [edition_entry(b) for b in seeds]
            if not isinstance(rows, list):
                raise ValueError
            items = {}
            for row in rows:
                item = entry(row["title"], row["author"])
                if row["id"] != item["id"]:
                    raise ValueError
                if "completedAt" in row:
                    stamp = row["completedAt"]
                    if type(stamp) not in (int, float) or not 0 < stamp < 253402300800:
                        raise ValueError
                    item["completedAt"] = stamp
                items.setdefault(item["id"], item)
        except (ValueError, TypeError, AttributeError, KeyError, Problem) as exc:
            raise Problem("Cannot read the wishlist. The original list was left untouched.") from exc
        original = items.copy()
        yield items
        if items != original or not path.exists():
            Client(home).store(path, list(items.values()))


def _complete_matches(items, book, metadata):
    title = key(library.title_name(book))
    author = book.author
    if not author or book.inferred:
        author = metadata.get("author") or author
    by = key(library.author_name(author)) if author else ""
    matched = [ident for ident, row in items.items() if "completedAt" not in row and key(row["title"]) == title
               and (not row["author"] or key(library.author_name(row["author"])) == by)]
    now = time.time()
    for ident in matched:
        items[ident] = dict(items[ident], completedAt=now)
    return matched


def fulfill(book, report):
    """Only call after the requested transfer and final verification succeeded."""
    try:
        with _locked(book_actions.shortlist()) as items:
            return _complete_matches(items, book, report["metadata"])
    except (OSError, Problem):
        # A list write failure must never turn a verified transfer into a retry.
        report["warnings"].append("Book verified. Could not update the wishlist. Check the list and remove it manually.")
        return []


def _completed_batch(items, seeds):
    # The independent batch runner emits this state only after final verification.
    queue = preferences.read(preferences.HOME / "queue.json", {})
    if not isinstance(queue, dict) or not isinstance(queue.get("items"), list):
        return
    verified = {row["id"]: row.get("path") for row in queue["items"] if isinstance(row, dict)
                and isinstance(row.get("id"), str) and row.get("stage") == "completed"
                and row.get("status") == "Saved and verified"}
    for book in seeds:
        if book.release and book.release in verified:
            path = library.destination(book)
            if verified[book.release] == str(path) and not path.is_symlink() and path.is_file():
                _complete_matches(items, book, {})


def _read_csv(path):
    rows = []
    with Path(path).expanduser().open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            header = False
            for fields in reader:
                if not fields or (len(fields) == 1 and not fields[0].strip()):
                    continue
                if not header:
                    if [s.strip().lower() for s in fields] != ["title", "author"]:
                        raise Problem("Expected the header title,author.")
                    header = True
                elif len(fields) != 2 or any("\0" in s for s in fields):
                    raise Problem("Expected two fields, title and author.")
                else:
                    rows.append(entry(*fields))
            if not header:
                raise Problem("Missing the header title,author.")
        except UnicodeDecodeError as exc:
            raise Problem("Save the CSV as UTF-8 and try again.") from exc
        except (Problem, csv.Error) as exc:
            raise Problem(f"CSV line {reader.line_num or 1}: {exc}") from exc
    return rows


def _export(path, rows):
    try:
        with Path(path).expanduser().open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("title", "author"))
            writer.writerows((row["title"], row["author"]) for row in rows)
    except FileExistsError as exc:
        raise Problem("Choose a new CSV filename. The existing file was left untouched.") from exc


def update(command="list", *, title="", author="", ident="", path=""):
    incoming = _read_csv(path) if command == "import" else []
    seeds = book_actions.shortlist()
    saved = {edition_entry(b)["id"] for b in seeds}
    result = {}
    with _locked(seeds) as items:
        if command in ("list", "export"):
            _completed_batch(items, seeds)
        elif command == "add":
            row = entry(title, author)
            # An explicit add can reopen a wish. Bulk imports never do.
            if row["id"] not in items or "completedAt" in items[row["id"]]:
                items[row["id"]] = row
        elif command == "import":
            before = len(items)
            for row in incoming:
                items.setdefault(row["id"], row)
            added = len(items) - before
            result["message"] = f"Added {added} · Skipped {len(incoming) - added} duplicates"
        elif command == "remove":
            if ident not in items or "completedAt" in items[ident]:
                raise Problem("This wishlist item no longer exists. Refresh the list.")
            del items[ident]
        elif command in ("clear", "clearCompleted"):
            for k, row in list(items.items()):
                if ("completedAt" in row) == (command == "clearCompleted"):
                    del items[k]
        else:
            raise Problem("Unknown wishlist action.")
    active, completed = [], []
    for row in items.values():
        done = "completedAt" in row
        try:
            owned = not done and library.destination(Book(row["title"], row["author"])).is_file()
        except OSError as exc:
            # A valid CSV title can exceed the filesystem's limit for a single filename.
            if exc.errno != errno.ENAMETOOLONG:
                raise
            owned = False
        (completed if done else active).append(dict(row, cached=row["id"] in saved, owned=owned))
    active.sort(key=lambda row: (row["owned"], norm(row["title"]), norm(row["author"])))
    completed.sort(key=lambda row: row["completedAt"], reverse=True)
    if command == "export":
        _export(path, active)
        result["message"] = f"Exported {len(active)} active wishes"
    return dict(result, wishes=active, completedWishes=completed)


def edit(command="list", **kwargs):
    """Terminal views only show active wishes."""
    return update(command, **kwargs)["wishes"]


def pending(ident, title, author):
    """Recheck a specific wish without holding the lock during a provider search."""
    if ident != entry(title, author)["id"]:
        return False
    with _locked(book_actions.shortlist()) as items:
        return ident in items and "completedAt" not in items[ident] and not library.destination(Book(title, author)).exists()


def check_recording(book, info):
    """Reject contradictory embedded credits before publishing a Wishlist selection."""
    metadata = info["metadata"]
    title = metadata.get("title") or metadata.get("album")
    author = metadata.get("author")
    if author and key(library.author_name(author)) != key(library.author_name(book.author)):
        raise Problem("The embedded author differs from the Wishlist match. Review the edition.")
    if title and (key(library.title_name(Book(title, book.author, book.narrator))) != key(library.title_name(book))
                  or re.search(r"\b(?:abridged|dramati[sz]ed)\b", title, re.I)):
        raise Problem("The embedded title or edition differs from the Wishlist match. Review the edition.")


def recommend(books, rows, title, author, unavailable=()):
    """Keep the ticket index. Only rank exact, eligible single-file recordings."""
    matches = [(b, row) for b, row in zip(books, rows) if key(library.title_name(b)) == key(title) and b.author
               and (not author or key(library.author_name(b.author)) == key(library.author_name(author)))]
    if len({key(library.author_name(b.author)) for b, _ in matches}) != 1:
        return
    candidates = []
    for b, row in matches:
        if row["route"] in ("Active", "Saved"):
            return
        if (row["route"] in ("Direct", "Soulseek", "P2P", "Resume") and not b.collection
                and (row["route"] != "Direct" or b.direct)
                and b.single_m4b and finder.provider_id(b) not in unavailable
                and b.lang in ("English", "Spanish") and b.edition in ("", "unabridged")
                and b.chapters not in ("0", "1", "none") and (row.get("completedBytes") or 0) > 0):
            chapter = 2 if b.named or b.chapters == "named" else int(bool(b.chapters))
            evidence = sum(map(bool, (b.narrator, b.tags, b.cover, b.seconds, b.edition == "unabridged")))
            candidates.append(((row["completedBytes"], chapter, evidence), b))
    if candidates:
        best = max(score for score, _ in candidates)
        tied = sorted((b for score, b in candidates if score == best), key=lambda b: b.release)
        return books.index(preferred_files(tied)[0])
