"""A private list of works, independent of provider listings and download jobs."""
import fcntl
import hashlib
import json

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


def edit(command="list", *, title="", author="", ident=""):
    home = preferences.HOME
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "wishlist.json"
    seeds = [edition_entry(b) for b in book_actions.shortlist()]
    saved = {row["id"] for row in seeds}
    with (home / "wishlist.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = json.loads(path.read_text()) if path.exists() else seeds
            items = {r["id"]: entry(r["title"], r["author"]) for r in rows}
            if not isinstance(rows, list) or any(k != v["id"] for k, v in items.items()):
                raise ValueError
        except (ValueError, TypeError, AttributeError, KeyError) as exc:
            raise Problem("Cannot read the wishlist. The original list was left untouched.") from exc
        if command == "add":
            row = entry(title, author)
            items.setdefault(row["id"], row)
        elif command == "remove":
            if not items.pop(ident, None):
                raise Problem("This wishlist item no longer exists. Refresh the list.")
        elif command == "clear":
            items.clear()
        elif command != "list":
            raise Problem("Unknown wishlist action.")
        if command != "list" or not path.exists():
            Client(home).store(path, list(items.values()))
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
