"""A private list of works, independent of provider listings and download jobs."""
import fcntl
import hashlib
import json
from contextlib import contextmanager

import book_actions
import library
import preferences
from net import Client, Problem
from select_books import Book, norm, preferred_files


def key(value):
    return norm(value).replace(" ", "")


def entry(title, author=""):
    title, author = (" ".join(s.split()) for s in (title, author))
    if not key(title) or (author and not key(author)) or max(len(title), len(author)) > 400:
        raise Problem("Enter a book title and, optionally, its author. Use up to 400 characters per field.")
    ident = hashlib.sha256(f"{key(title)}\0{key(author)}".encode()).hexdigest()[:16]
    return dict(id=ident, title=title, author=author)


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
            items = {r["id"]: entry(r["title"], r["author"]) for r in rows}
            if not isinstance(rows, list) or any(k != v["id"] for k, v in items.items()):
                raise ValueError
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            raise Problem("Cannot read the wishlist. The original list was left untouched.") from exc
        original = items.copy()
        yield items
        if items != original or not path.exists():
            Client(home).store(path, list(items.values()))


def _remove_matches(items, book, metadata):
    title = key(library.title_name(book))
    author = book.author
    if not author or book.inferred:
        author = metadata.get("author") or author
    by = key(library.author_name(author)) if author else ""
    removed = [ident for ident, row in items.items() if key(row["title"]) == title
               and (not row["author"] or key(library.author_name(row["author"])) == by)]
    for ident in removed:
        del items[ident]
    return removed


def fulfill(book, report):
    """Only call after the requested transfer and final verification succeeded."""
    try:
        with _locked(book_actions.shortlist()) as items:
            return _remove_matches(items, book, report["metadata"])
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
                _remove_matches(items, book, {})


def edit(command="list", *, title="", author="", ident=""):
    seeds = book_actions.shortlist()
    saved = {edition_entry(b)["id"] for b in seeds}
    with _locked(seeds) as items:
        if command == "list":
            _completed_batch(items, seeds)
        elif command == "add":
            row = entry(title, author)
            items.setdefault(row["id"], row)
        elif command == "remove":
            if not items.pop(ident, None):
                raise Problem("This wishlist item no longer exists. Refresh the list.")
        elif command == "clear":
            items.clear()
        else:
            raise Problem("Unknown wishlist action.")
    for row in items.values():
        row["cached"] = row["id"] in saved
        row["owned"] = library.destination(Book(row["title"], row["author"])).is_file()
    return sorted(items.values(), key=lambda row: (row["owned"], norm(row["title"]), norm(row["author"])))


def recommend(books, rows, title, author):
    """Only select an unambiguous, exact, single-file match on explicit request."""
    matches = [b for b in books if key(library.title_name(b)) == key(title) and b.author
               and (not author or key(library.author_name(b.author)) == key(author))]
    if len({key(library.author_name(b.author)) for b in matches}) != 1:
        return
    candidates = []
    for b, row in zip(books, rows):
        if b not in matches:
            continue
        if row["route"] in ("Active", "Saved"):
            return
        if (row["route"] in ("Direct", "Soulseek", "P2P", "Resume") and not b.collection
                and (row["route"] != "Direct" or b.direct)
                and len(b.files) == 1 and b.files[0].lower().endswith(".m4b")
                and b.lang in ("English", "Spanish") and b.edition in ("", "unabridged")
                and b.chapters not in ("0", "1", "none")):
            candidates.append(b)
    if candidates:
        return books.index(preferred_files(candidates)[0])
