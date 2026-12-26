"""M4B Finder. Command-line and double-click entry points share the same commands."""
import argparse
import getpass
import json
import re
import sys
import warnings
from dataclasses import asdict
from pathlib import Path

import audio
import fallback
from select_books import edition_title
import preferences
import library
import library_records
import recovery
import network
import soulseek
import wishlist
from finder import ORDERS, completed_size, display_books, find, lookup, provider_name, remember
from net import Client, Problem


def safe(value):
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(value))


def facts(b):
    """Keep listing claims separate from locally verified metadata."""
    count = len(b.files)
    details = {**b.reported, "Language": b.lang, "Edition": b.edition.capitalize(),
               "Files": f"{count} M4B" + (" files" if count > 1 else "") if count else ""}
    if not b.parts and any(not f.lower().endswith(".m4b") for f in b.files):
        details["Files"] = f"{count} mixed audio files"
    if b.parts:
        details["Files"] = f"{b.parts} {b.track_format.upper()} tracks"
        details["Output"] = "One M4B · 128 kb/s AAC"
    if any("booktrack" in f.lower() for f in b.files):
        details["Version"] = "Booktrack"
    if b.chapters in ("none", "0"):
        details["Chapters"] = "0 chapters"
    elif b.chapters == "present":
        details["Chapters"] = "Chapters reported"
    elif b.chapters and b.chapters != "named":
        details["Chapters"] = f"{b.chapters} " + ("named " if b.named else "") + ("chapter" if b.chapters == "1" else "chapters")
    elif b.named or b.chapters == "named":
        details["Chapters"] = "Named chapters"
    details["Audio"] = " ".join(filter(None, [b.codec, f"{b.kbps} kb/s" if b.kbps else ""]))
    if b.channels:
        details["Channels"] = {1: "Mono", 2: "Stereo"}.get(b.channels, f"{b.channels} channels")
    if b.tags:
        details["Metadata"] = "Tags reported"
    if b.cover:
        details["Artwork"] = "Cover reported"
    if b.size:
        details["Source size" if b.parts else "Size"] = f"{b.size / 1_000_000:.1f} MB"
    seconds = b.seconds
    if not seconds and not b.parts and b.size and b.kbps and b.codec != "ALAC":
        seconds = b.size * 8 / (b.kbps * 1000)
    if 60 <= seconds <= 7 * 86400:
        hours, minutes = divmod(round(seconds / 60), 60)
        length = f"{hours}h {minutes:02d}m" if hours else f"{minutes}m"
        details["Duration"] = length if b.seconds and not b.parts else "≈" + length
        if b.parts:
            details["Joined size"] = f"≈{completed_size(b) / 1e6:.0f} MB"
    return {k: v for k, v in details.items() if v}


def describe(b):
    return " · ".join(f"{key} {v}" if key in ("Source size", "Joined size") or key in b.reported and key != "Size" else v
                      for key, v in facts(b).items())


def render(groups, hidden, more, page, show_all):
    print("\nListings report format and chapters. Use check to verify the file.")
    for number, group in enumerate(groups, 1):
        for i, b in enumerate(group):
            label = "Join fallback" if b.parts else "Pick" if not i else "Alternative"
            kind = " · published collection" if b.published else " · possible bundle" if b.collection else ""
            author = (b.author or "unknown author") + (" (inferred)" if b.inferred and b.author else "")
            print("\n" + safe(f"{number}. {label}  {edition_title(b)} — {author}{kind}"))
            print(safe(f"   Read by {b.narrator or 'unknown'} · {describe(b)}"))
            provider = provider_name(b)
            ident = b.release if b.golden or b.soul else b.shelf[:12]
            if b.soul:
                suffix = " · joins once at 128 kb/s AAC" if b.parts else ""
                print(f"   Soulseek · {soulseek.availability(b)} · ./m4b get {ident}{suffix}")
                print("   " + safe(soulseek.link(b)))
            elif b.parts:
                from join_audio import listing
                print(f"   {provider} · ./m4b get {ident} · joins once at 128 kb/s AAC")
                if (listing(b) or {}).get("damaged"):
                    print("   Damaged source · some speech may be missing.")
            elif b.direct:
                print(f"   {provider} · ./m4b get {ident}")
                print("   Direct link  " + safe(b.direct))
            if b.magnet:
                if len(b.files) <= 1:
                    print("   BitTorrent · ./m4b get bay-" + safe(b.release))
                print("   AudioBook Bay · Magnet  " + safe(b.magnet))
            if not (b.direct or b.magnet or b.parts or b.soul):
                print("   Page only · no usable download link")
            for url in b.pages:
                print("   " + safe(url))
            if b.published:
                print("   Catalog  " + safe(b.published))
    if not groups:
        print("No matching M4B on this page.")
    if hidden and not show_all:
        print(f"\n{hidden} collections or other-language editions hidden. Use --all to see them.")
    if more:
        print(f"More results may be available on page {page+1}.")


def print_report(report):
    if report.get("library_evidence"):
        print(safe("Library evidence · " + report["library_evidence"]))
    if report.get("originals"):
        print("Originals · " + report["originals"])
    print(f"Audio checked · {report['codec']} · {report['channels']} ch · "
          f"{report['kbps'] or '?'} kb/s · {report['duration']:.1f}s")
    print(safe(" · ".join(f"{k}={v if v is not None else '?'}" for k, v in report["metadata"].items())))
    print(f"{len(report['chapters'])} embedded chapters")
    for i, ch in enumerate(report["chapters"], 1):
        print(safe(f"  {i:3}  {ch['start']:9.2f}–{ch['end']:9.2f}  {ch['title']}"))
    for warning in report["warnings"]:
        print("Warning: " + warning)


def fix(path, dry_run=False, listen=False, names=False, artwork=True, source=None):
    try:
        from repair import run
    except ImportError:
        raise Problem("Install the packages in requirements.txt to enable repair.") from None
    result = run(path, dry_run=dry_run, listen=listen, names=names, artwork=artwork, lookup=True, source=source)
    print(safe(f"{path.name} · {result['status']}"))
    if result.get("library_evidence"):
        print(safe("   Library evidence  " + result["library_evidence"]))
    if result.get("trimmed"):
        print(f"   Silence to trim  {result['trimmed']:.1f}s" if dry_run else f"   Trimmed  {result['trimmed']:.1f}s")
    if result["tags"]:
        print("   Fields  " + ", ".join("cover art" if tag == "covr" else tag for tag in result["tags"]))
    if result["language"]:
        print("   Audio language  " + result["language"])
    if "titles" in (result["chapters"] or {}):
        print(f"   Verified section labels  {len(result['chapters']['titles'])}")
        if dry_run:
            for i, title in enumerate(result["chapters"]["titles"], 1):
                print(safe(f"   {i:3}  {title}"))
    elif result["chapters"]:
        ch = result["chapters"]
        print(f"   Front matter {len(ch['before'])} · Chapters {ch['count']} · Closing sections {len(ch['after'])}")
    if result.get("backup"):
        print("   Original  " + safe(result["backup"]))
    elif result.get("report"):
        print("   Original  " + result["report"]["originals"])
    return result


def save(client, ident, directory, repair=False, listen=False, names=False, auto=True, artwork=True):
    book = lookup(client, ident)
    print(safe(f"Saving {book.title} and checking the audio…"), flush=True)
    def progress(item):
        if sys.stderr.isatty():
            print("\r\033[K" + safe(item), end="", file=sys.stderr, flush=True)
        elif isinstance(item, str):
            print(safe(item), file=sys.stderr, flush=True)
    path, report = fallback.download(client, book, directory, progress, auto=auto, artwork=artwork,
                                     metadata=repair, names=names)
    if sys.stderr.isatty():
        print(file=sys.stderr)
    finish(book, path, report, repair, listen, names, artwork, client.transfer_book)


def finish(book, path, report, repair, listen=False, names=False, artwork=True, source=None):
    if repair and not book.parts:
        fixed = fix(path, listen=listen, names=names, artwork=artwork, source=source or book)
        report = fixed.get("report") or audio.inspect(path)
    path = library.organize(path, report)
    print("Saved " + safe(path))
    wishlist.fulfill(book, report)
    print_report(report)


def search(client, args):
    terms = dict(author=args.author, title=args.title, show_all=args.all)
    if sys.stderr.isatty():
        print("Searching…", file=sys.stderr, flush=True)
    groups, hidden, more = find(client, **terms, page=args.page, source=args.source)
    if args.sort != "preferred":
        groups = [[b] for b in display_books([b for group in groups for b in group], args.sort, args.m4b_only)]
    elif args.m4b_only:
        groups = [rows for group in groups if (rows := display_books(group, args.sort, True))]
    for group in groups:
        for book in group:
            try:
                remember(client, book)
            except OSError:
                client.warnings.append("Could not save CLI selection. Check cache directory permissions.")
    warnings = list(dict.fromkeys(client.warnings))
    if args.json:
        rows = [[dict(asdict(b), pages=b.pages, published=b.published) for b in group] for group in groups]
        print(json.dumps(dict(books=rows, hidden=hidden, more=more, warnings=warnings), ensure_ascii=False))
        return
    render(groups, hidden, more, args.page, args.all)
    for warning in warnings:
        print("Warning: " + safe(warning), file=sys.stderr)


def manage_account(args):
    if args.action in ("on", "off"):
        print(soulseek.configure(args.action))
        return
    if args.action == "forget" and not args.yes:
        raise Problem("Use ./m4b soulseek forget --yes to delete the shared login and turn off Soulseek everywhere. Save any needed credentials first.")
    if args.action == "login":
        if not sys.stdin.isatty():
            raise Problem("Run ./m4b soulseek login in an interactive terminal.")
        print("Test and replace the shared login in Keychain. An unused name may create a new account.")
        try:
            name = input("Soulseek username: ")
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Soulseek password: ")
        except (EOFError, getpass.GetPassWarning):
            raise Problem("Secure input unavailable. Login unchanged.") from None
        profile = soulseek.account("login", name, password)
    else:
        profile = soulseek.account(args.action)
    for line in soulseek.account_lines(profile):
        print(safe(line))


def main():
    parser = argparse.ArgumentParser(prog="m4b", description="Find single-file audiobooks. Run without arguments for the menu.")
    commands = parser.add_subparsers(dest="command")
    prefs = preferences.settings()
    commands.add_parser("network", help="Check provider connectivity")
    wishes = commands.add_parser("wishlist", help="Manage active wishes and import or export CSV")
    wishes.add_argument("action", choices=("list", "add", "remove", "clear", "import", "export", "template", "clear-completed"),
                        nargs="?", default="list")
    wishes.add_argument("value", nargs="?", help="Title, item ID or CSV file")
    wishes.add_argument("--author", default="", help="Required for add")
    wishes.add_argument("--yes", action="store_true", help="Confirm clearing the selected list")
    lookup = commands.add_parser("find", help="Search by author, title or both")
    lookup.add_argument("--author", default="")
    lookup.add_argument("--title", default="")
    lookup.add_argument("--page", type=int, default=1)
    lookup.add_argument("--sort", choices=ORDERS, default="preferred", help="Order this page by completed size or network")
    lookup.add_argument("--m4b-only", action="store_true", help="Only editions listed as a single M4B file")
    lookup.add_argument("--all", action="store_true", default=prefs["expanded"], help="Include alternate editions, collections and other languages")
    lookup.add_argument("--source", choices=("all", "both", "shelf", "bay", "golden", "soulseek", "saved"),
                        default="all", help="Default includes all enabled providers")
    lookup.add_argument("--json", action="store_true", help="Includes temporary URLs. Keep output private.")
    settings = commands.add_parser("soulseek", help="Manage the built-in client. On creates a dedicated Keychain login and shares queries and IP with peers. By default shares complete M4Bs in the selected folder during sessions.")
    settings.add_argument("action", choices=("on", "off", "status", "test", "login", "import", "forget"), default="status", nargs="?",
                          help="Check, test, save or forget the shared login. Import tests and copies a previous terminal login if no shared login exists.")
    settings.add_argument("--yes", action="store_true", help="Confirm forgetting the shared login and turning off Soulseek everywhere")
    get = commands.add_parser("get", help="Download and verify a result ID")
    get.add_argument("id")
    get.add_argument("--no-fallback", action="store_true", default=not prefs["auto"], help="Stay on the selected source after a stall")
    get.add_argument("--output", type=Path, help="Override the default Desktop/Audiobooks/Author directory")
    get.add_argument("--repair", action=argparse.BooleanOptionalAction, default=prefs["repair"], help="Repair the selected file after download")
    recover = commands.add_parser("recover", help="Verify a retained download without fetching it again")
    recover.add_argument("id", help="Recovery ID shown after failed verification")
    recover.add_argument("--repair", action="store_true", help="Attempt index repair and normal post-processing")
    repair = commands.add_parser("repair", help="Verify and repair M4Bs using the shared originals settings")
    repair.add_argument("files", nargs="+", type=Path)
    repair.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    for action in (get, repair):
        action.add_argument("--no-cover", action="store_true", default=not prefs["artwork"], help="Keep existing artwork and skip cover searches")
        action.add_argument("--names", action=argparse.BooleanOptionalAction, default=prefs["names"],
                            help="Find missing chapters and match labels using edition metadata and recording timing")
        action.add_argument("--listen", action="store_true", help="Use local Whisper on unfamiliar recordings")
    check = commands.add_parser("check", help="Inspect the actual audio and chapters")
    check.add_argument("file", type=Path)
    check.add_argument("--json", action="store_true")
    records = commands.add_parser("catalog", help="Index selected Harvard JSON or Library of Congress MARCXML records locally")
    records.add_argument("files", nargs="*", type=Path)
    records.add_argument("--harvard", nargs=2, metavar=("TITLE", "AUTHOR"),
                         help="Send only this title and author to Harvard LibraryCloud")
    args = parser.parse_args()
    if args.command == "catalog":
        if not args.files and not args.harvard:
            parser.error("Select a JSON or MARCXML file or specify --harvard TITLE AUTHOR.")
        if args.harvard:
            count = library_records.harvard_search(*args.harvard)
            print(f"Indexed {count} matching records.")
            print(safe(library_records.review(*args.harvard) or "No matching record."))
        for path in args.files:
            print(f"Indexed {library_records.import_records(path)} catalog records.")
        return
    if args.command == "network":
        for row in network.check():
            print(network.describe(row))
    elif args.command == "wishlist":
        if args.action in ("clear", "clear-completed") and not args.yes:
            parser.error(f"Use wishlist {args.action} --yes to confirm.")
        if bool(args.value) != (args.action in ("add", "remove", "import", "export", "template")):
            parser.error("Supply a title for add, an ID for remove or a CSV file for import, export or template.")
        command = "clearCompleted" if args.action == "clear-completed" else args.action
        result = wishlist.update(command, title=args.value, author=args.author,
                                 ident=args.value if command == "remove" else "", path=args.value)
        if "message" in result:
            print(result["message"])
            return
        rows = result["wishes"]
        for row in rows:
            print(row["id"], safe(row["title"]), safe(row["author"]), "✓" if row["owned"] else "")
        if not rows:
            print("No active wishes.")
    elif args.command == "find":
        search(Client(), args)
    elif args.command == "soulseek":
        manage_account(args)
    elif args.command == "get":
        if args.listen and not args.repair:
            parser.error("get --listen requires --repair")
        save(Client(), args.id, args.output, args.repair, args.listen, args.names, not args.no_fallback, artwork=args.repair and not args.no_cover)
    elif args.command == "recover":
        folder = recovery.terminal_folder(args.id)
        result = recovery.recover(folder, "repair" if args.repair else "verify", print)
        finish(*result, args.repair, names=prefs["names"], artwork=prefs["artwork"])
    elif args.command == "repair":
        for path in args.files:
            result = fix(path, args.dry_run, args.listen, args.names, artwork=not args.no_cover)
            if not args.dry_run and path.parent.parent == library.root():
                info = result.get("report") or audio.inspect(path)
                final = library.organize(path, info)
                if final != path:
                    print("Renamed to " + safe(final.name))
    elif args.command == "check":
        report = audio.inspect(args.file)
        m = report["metadata"]
        evidence = library_records.review(audio.recording_title(m), m.get("author"), m.get("date") if m.get("published") else None)
        if evidence:
            report["library_evidence"] = evidence
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print_report(report)
    else:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            parser.print_help()
            return
        import tui
        tui.run()


if __name__ == "__main__":
    try:
        main()
    except (Problem, OSError) as exc:
        sys.exit("Error: " + safe(exc))
    except (KeyboardInterrupt, EOFError):
        sys.exit(130)
