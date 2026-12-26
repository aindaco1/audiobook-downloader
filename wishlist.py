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

import audio
import book_actions
import finder
import library
import preferences
from net import Client, Problem
from select_books import Book, canonical_author, full_title, norm, rank_by

CSV_FIELDS = ("title", "author")


def key(value):
    return norm(value).replace(" ", "")


def _by(author):
    name = key(library.author_name(author)) if isinstance(author, str) and author else ""
    return "" if name == "unknownauthor" else name


def work_id(title, author):
    return hashlib.sha256(f"{key(title)}\0{key(author)}".encode()).hexdigest()[:16]


def entry(title, author="", *, legacy=False):
    title, author = (" ".join(s.split()) for s in (title, author))
    if not legacy and not _by(author):
        raise Problem("Enter the book’s author.")
    if not key(title) or (author and not key(author)) or max(len(title), len(author)) > 400:
        raise Problem("Enter a book title and author. Use up to 400 characters per field.")
    return dict(id=work_id(title, author), title=title, author=author)


def edition_entry(book):
    return entry(library.title_name(book), library.author_name(book.author) if book.author else "", legacy=True)


@contextmanager
def _locked(seeds):
    home = preferences.HOME
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "wishlist.json"
    with (home / "wishlist.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = json.loads(path.read_text()) if path.exists() else [edition_entry(b) for b in seeds if _by(b.author)]
            if not isinstance(rows, list):
                raise ValueError
            items = {}
            for row in rows:
                item = entry(row["title"], row["author"], legacy=True)
                if row["id"] != item["id"]:
                    raise ValueError
                if "completedAt" in row:
                    stamp = row["completedAt"]
                    if type(stamp) not in (int, float) or not 0 < stamp < 253402300800:
                        raise ValueError
                    item["completedAt"] = stamp
                elif row.get("reopened") is True:
                    item["reopened"] = True
                items.setdefault(item["id"], item)
        except (ValueError, TypeError, AttributeError, KeyError, Problem) as exc:
            raise Problem("Cannot read the wishlist. The original list was left untouched.") from exc
        original = items.copy()
        yield items
        if items != original or not path.exists():
            Client(home).store(path, list(items.values()))


def _complete_matches(items, book, metadata, *, history=False):
    titles = {key(library.title_name(book))}
    author = book.author
    if not author or book.inferred:
        author = metadata.get("author") or author
    by = _by(author)
    if not by:
        return []
    # A verified recording can have a corrected title after catalog matching.
    if _by(metadata.get("author")) == by and metadata.get("title") and not book.collection:
        titles.add(key(audio.recording_title(metadata)))
    matched = [ident for ident, row in items.items() if "completedAt" not in row
               and not (history and row.get("reopened")) and key(row["title"]) in titles
               and _by(row["author"]) == by]
    now = time.time()
    for ident in matched:
        items[ident] = dict(items[ident], completedAt=now)
    return matched


def fulfill(book, report, *, history=False):
    """Only call after the requested transfer and final verification succeeded."""
    if book.archive:
        try:
            check_recording(book, report)
        except Problem as exc:
            report["warnings"].append(str(exc))
            return []
    try:
        with _locked(book_actions.shortlist()) as items:
            return _complete_matches(items, book, report["metadata"], history=history)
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
                _complete_matches(items, book, {}, history=True)


def _verified_download(job, book, size):
    """A completed row can also be a local check or a skipped repair."""
    facts, edition = job.get("facts"), job.get("edition")
    if (job.get("stage") != "completed" or job.get("recovery") or job.get("error") or not isinstance(facts, dict)
            or not isinstance(edition, dict) or edition.get("collection") or not size):
        return False
    warnings = job.get("warnings", [])
    if not isinstance(warnings, list) or any(str(w).startswith("Repair skipped") for w in warnings):
        return False
    title, subtitle, author = (facts.get(k, "") for k in ("Title", "Subtitle", "Author"))
    if (not all(isinstance(s, str) for s in (title, subtitle, author)) or not title or not author
            or key(full_title(title, subtitle)) != key(book.title) or _by(author) != _by(book.author)
            or _by(edition.get("author")) != _by(book.author)):
        return False
    if "verifiedBytes" in job:
        return type(job["verifiedBytes"]) is int and job["verifiedBytes"] == size
    # Older versions lost the success message on Inspect. A provider-backed
    # join only published a path after verifying the assembled recording.
    message = job.get("message")
    if not isinstance(message, str) or facts.get("Size") != f"{size / 1e6:.1f} MB":
        return False
    if message.partition(" · ")[0] == "Saved and verified":
        return True
    duration = facts.get("Duration")
    return (edition.get("route") == "Join" and edition.get("singleM4B") is False
            and job.get("provider") in finder.SOURCES.values() and isinstance(duration, str)
            and bool(duration) and message.startswith(f"{duration} · {facts['Size']} · "))


def _library_matches(items, *, reconcile=False):
    """Match tagged files for ownership. Only verified jobs can move history."""
    wanted = {(key(r["title"]), _by(r["author"])): r["id"] for r in items.values()
              if "completedAt" not in r and r["author"]}
    owned, verified = set(), []
    if not wanted:
        return owned, verified
    authors = {author for _, author in wanted}
    rows = preferences.read(preferences.HOME / "downloads.json", []) if reconcile else []
    if not isinstance(rows, list):
        rows = []
    jobs = {r["path"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("path"), str)}
    for path, stamp, book in library.tagged_books(lambda name: _by(name) in authors):
        ident = wanted.get((key(library.title_name(book)), _by(book.author)))
        if not ident:
            continue
        owned.add(ident)
        if _verified_download(jobs.get(str(path), {}), book, stamp[2]):
            verified.append((path, stamp, book))
    return owned, verified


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
                    if tuple(s.strip().lower() for s in fields) != CSV_FIELDS:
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
            writer.writerow(CSV_FIELDS)
            writer.writerows((row["title"], row["author"]) for row in rows)
    except FileExistsError as exc:
        raise Problem("Choose a new CSV filename. The existing file was left untouched.") from exc


def update(command="list", *, title="", author="", ident="", path=""):
    if command == "template":
        _export(path, [])
        return dict(message="Saved a blank wishlist template")
    incoming = _read_csv(path) if command == "import" else []
    seeds = book_actions.shortlist()
    saved = {edition_entry(b)["id"] for b in seeds}
    result = {}
    with _locked(seeds) as items:
        if command in ("list", "export"):
            _completed_batch(items, seeds)
        elif command in ("add", "import"):
            if command == "add":
                incoming = [entry(title, author)]
                if ident:  # Fill in the author on a legacy title-only wish.
                    previous = items.get(ident)
                    if not previous or previous["author"] or "completedAt" in previous or previous["title"] != title:
                        raise Problem("This wishlist item changed. Refresh the list.")
                    del items[ident]
            added = result["addedWishIDs"] = []
            # Keep existing IDs valid for saved jobs under an older byline.
            known = {work_id(r["title"], canonical_author(r["author"])): r for r in items.values()}
            for row in incoming:
                row = entry(row["title"], canonical_author(row["author"]))
                work = row["id"]
                if work in known:
                    # Only explicit individual additions can reopen a completed wish.
                    if command == "import" or "completedAt" not in known[work]:
                        continue
                    row = dict(known[work], reopened=True)
                    del row["completedAt"]
                known[work] = row
                items[row["id"]] = row
                added.append(row["id"])
            if command == "import":
                result["message"] = f"Added {len(added)} · Skipped {len(incoming) - len(added)} duplicates"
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
    # Read tags outside the lock. Re-read the list and recheck the file before
    # applying history so a simultaneous edit or transfer cannot be lost.
    in_library, verified = _library_matches(items, reconcile=command in ("list", "export", "add", "import"))
    if verified:
        with _locked(seeds) as items:
            for file, stamp, book in verified:
                try:
                    if library.media_stamp(file) == stamp:
                        _complete_matches(items, book, {}, history=True)
                except OSError:
                    continue
    active, completed = [], []
    for row in items.values():
        done = "completedAt" in row
        row.pop("reopened", None)
        try:
            owned = not done and bool(row["author"]) and (
                row["id"] in in_library or library.destination(Book(row["title"], row["author"])).is_file())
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
    wish = entry(title, author)
    if ident != wish["id"] or library.destination(Book(title, author)).exists():
        return False
    if _library_matches({ident: wish})[0]:
        return False
    with _locked(book_actions.shortlist()) as items:
        return ident in items and "completedAt" not in items[ident]


def check_recording(book, info):
    """Reject contradictory embedded credits before publishing a Wishlist selection."""
    metadata = info["metadata"]
    title = audio.recording_title(metadata)
    author = metadata.get("author")
    if book.archive and (not title or not author):
        raise Problem("Missing embedded title or author. Review this Archive recording.")
    if author and key(library.author_name(author)) != key(library.author_name(book.author)):
        raise Problem("The embedded author differs from the Wishlist match. Review the edition.")
    if title and (key(library.title_name(Book(title, book.author, book.narrator))) != key(library.title_name(book))
                  or re.search(r"\b(?:abridged|dramati[sz]ed)\b", title, re.I)):
        raise Problem("The embedded title or edition differs from the Wishlist match. Review the edition.")


def recommend(books, rows, title, author, unavailable=()):
    """Keep the ticket index. Only rank exact, eligible single-file recordings."""
    by, wanted = _by(author), key(title)
    if not by:
        return
    candidates = []
    for b, row in zip(books, rows):
        if b.archive or key(library.title_name(b)) != wanted or _by(b.author) != by:
            continue
        if row["route"] in ("Active", "Saved"):
            return
        if (row["route"] in ("Direct", "Soulseek", "P2P", "Resume") and not b.collection
                and (row["route"] != "Direct" or b.direct)
                and b.single_m4b and finder.provider_id(b) not in unavailable
                and b.lang in ("English", "Spanish") and b.edition in ("", "unabridged")
                and b.chapters not in ("0", "1", "none") and (row.get("completedBytes") or 0) > 0):
            candidates.append(b)

    def quality(b):
        chapter = 2 if b.named or b.chapters == "named" else int(bool(b.chapters))
        evidence = sum(map(bool, (b.narrator, b.tags, b.cover, b.seconds, b.edition == "unabridged")))
        return b.lang == "English", chapter, evidence

    if candidates:
        candidates.sort(key=lambda b: b.release)
        return books.index(rank_by(candidates, quality, finder.completed_size)[0])
