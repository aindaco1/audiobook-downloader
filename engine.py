"""Single-operation JSON lines adapter. No HTTP listener or shell."""
from dataclasses import asdict, replace
import json
import os
import re
from pathlib import Path
import sys
import time

import audio
import audiobookshelf
import cli
import fallback
import finder
import join_audio
import library
import library_records
import maintenance
import network
import peer
import preferences
import recovery
import repair
import soulseek
import book_actions
import wishlist
from net import Client, Problem, Stalled
from select_books import Book, edition_title, language


def send(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def progress(item, provider=None):
    now = time.monotonic()
    fraction = getattr(item, "fraction", None)
    if fraction is None or fraction == 1 or now - getattr(progress, "last", 0) > .25:
        send(progress=str(item), fraction=fraction, peerIdle=getattr(item, "idle", None), provider=provider)
        progress.last = now


def offer(b, index):
    route = book_actions.route(b)
    source = finder.provider_name(b)
    facts = cli.facts(b)
    if b.soul:
        facts["Availability"] = soulseek.availability(b)
    if b.parts:
        rule = join_audio.listing(b)
        facts["Chapters"] = (f"{len(rule['markers'])} verified markers" if rule else
                             "Embedded or track boundaries" if b.track_format in ("m4b", "m4a") else "Track boundaries")
        if rule and rule.get("damaged"):
            facts["Warning"] = "Damaged tracks, some speech may be missing"
        if rule and (rule.get("edits") or rule.get("reconstructed")):
            facts["Source repair"] = "Automatic for matching tracks · originals kept"
    return dict(id=index, title=edition_title(b), author=b.author or "Unknown author",
                workID=wishlist.work_id(library.title_name(b), library.author_name(b.author)) if b.author else None,
                completedBytes=finder.completed_size(b), singleM4B=b.single_m4b,
                narrator=b.narrator, collection=b.collection, source=source, route=route, facts=facts, detail=" · ".join(facts.values()))


def report(path, info=None, status="Checked", *, downloaded=None, retry=False, saved_digest=None):
    r = info or audio.inspect(path)
    previous = path
    if downloaded or saved_digest or status == "Unchanged":
        path = library.organize(path, r, downloaded)
    m = r["metadata"]
    count = len(r["chapters"])
    hours, minutes = divmod(round(r["duration"]/60), 60)
    size = path.stat().st_size
    facts = {"Duration": f"{hours}h {minutes:02d}m", "Size": f"{size / 1e6:.1f} MB",
             "Title": m.get("title"), "Subtitle": m.get("subtitle"),
             "Author": m.get("author"), "Narrator": m.get("narrator"),
             "Language": language(m.get("language")),
             "Audio": f'{r["codec"].upper()} {r["kbps"] or "?"} kb/s',
             "Chapters": f"{count} chapters" if count != 1 else "1 chapter",
             "Artwork": "Cover embedded" if m.get("cover") else "No cover",
             "Publisher": m.get("publisher"), "Comments": m.get("comment"),
             "Published" if m.get("published") else "Released": m.get("date")}
    facts = {k: str(v) for k, v in facts.items() if v}
    evidence = library_records.review(audio.recording_title(m), m.get("author"), m.get("date") if m.get("published") else None)
    if evidence:
        facts["Library evidence"] = evidence
    if r.get("originals"):
        facts["Originals"] = r["originals"]
    warnings = r["warnings"]
    if (downloaded or saved_digest or status == "Unchanged") and audiobookshelf.enabled():
        status_text = audiobookshelf.enqueue(path, r, saved_digest) if downloaded or saved_digest else None
        if not status_text:
            status_text, _ = audiobookshelf.check(None, path, r)
        facts["Audiobookshelf"] = status_text
        if status_text not in (audiobookshelf.MATCH, audiobookshelf.QUEUED):
            warnings = [*warnings, status_text]
    removed = wishlist.fulfill(downloaded, r, history=retry) if downloaded else []
    return dict(path=str(path), previousPath=str(previous) if path != previous else None,
                message=status + " · " + (m.get("title") or path.stem), facts=facts, removedWishIDs=removed,
                verifiedBytes=size if downloaded else 0,
                detail=" · ".join(facts.values()), warnings=warnings,
                chapters=[c["title"] for c in r["chapters"]])


def pending_repair(ident, path):
    """A retry must refer to a saved transfer, never just a local filename."""
    rows = preferences.read(preferences.HOME / "downloads.json", [])
    matches = [r for r in rows if isinstance(r, dict) and r.get("id") == ident] if isinstance(rows, list) else []
    if len(matches) == 1:
        row = matches[0]
        edition, digest = row.get("edition"), row.get("pendingRepairSHA256")
        if (row.get("stage") == "completed" and row.get("path") == str(path)
                and row.get("verifiedBytes") == 0 and not row.get("recovery")
                and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
                and isinstance(edition, dict) and not edition.get("collection")
                and all(isinstance(edition.get(k), str) and edition[k].strip() for k in ("title", "author"))):
            return Book(edition["title"], edition["author"]), digest
    raise Problem("The saved transfer no longer matches this retry. Inspect the book in Downloads.")


def run(request):
    action = request["action"]
    if action == "maintenance":
        return maintenance.run(request, progress, report)
    if action == "shelf-sync":
        return audiobookshelf.flush()
    prefs = preferences.settings()
    client = Client()
    client.notify = progress
    job = request.get("job")
    wish_id = request.get("wishID")
    if job:
        import uuid
        if str(uuid.UUID(job)).lower() != job.lower():
            raise Problem("Invalid transfer ID.")
        client.workspace = preferences.HOME / "Transfers" / job
        client.selection = [request.get("ticket"), request.get("id")]
        if wish_id:
            client.selection.append(wish_id)
        if client.workspace.parent.is_symlink() or client.workspace.is_symlink():
            raise Problem("Unsafe transfer directory.")
    if action == "recover" or (action == "get" and job and (client.workspace / "recovery.json").exists()):
        if not job or action != "recover":
            return dict(error="File kept. Choose verification or repair.", retained=bool(job))
        try:
            mode = request.get("mode")
            book, path, info = recovery.recover(client.workspace, mode, progress, selection=client.selection,
                                                check=wishlist.check_recording if wish_id else None)
        except (Problem, OSError) as exc:
            return dict(error=str(exc), retained=True)
        return finish_download(client, book, path, info, progress, mode == "repair")
    if action == "diagnostics":
        import asyncio
        from keyring.backends.macOS import Keyring
        from PIL import Image
        async def local():
            c = soulseek.make_client(preferences.HOME, dict(username="offline", password="offline"))
            await c.start(connect=False)
            try:
                assert not c.shares.shared_directories
            finally:
                await c.stop()
        asyncio.run(local())
        audio.require_probe()
        if getattr(sys, "frozen", False):
            import speech_check
            if not speech_check.MODEL.is_file() or not speech_check.SPEECH.is_file():
                raise Problem("Missing bundled speech checker.")
        return dict(message="Ready", torrent=peer.library().version, imaging=Image.__version__)
    if action == "migrate-login":
        # Local upgrade over an anonymous stdin pipe only. No credential output.
        with soulseek.login_lock():
            soulseek.credentials(migrate=request["login"])
        return dict(message="App login verified")
    if action == "settings":
        return dict(settings=prefs, enabled=soulseek.ENABLED.is_file(), shelfConnected=audiobookshelf.enabled(),
                    shelfAutomatic=bool(audiobookshelf.automatic()))
    if action == "account":
        profile = soulseek.account(request.get("command", "status"), request.get("username", ""), request.get("password", ""))
        return dict(account=profile, enabled=profile["enabled"])
    if action == "wishlist":
        return wishlist.update(request.get("command", "list"), title=request.get("title", ""),
                               author=request.get("author", ""), ident=request.get("wish", ""),
                               path=request.get("path", ""))
    if action == "soulseek":
        message = soulseek.configure("on" if request["enable"] else "off")
        return dict(message=message, enabled=soulseek.ENABLED.is_file())
    if action == "soulseek-session":
        import asyncio
        from soulseek_pool import maintain
        asyncio.run(maintain(request["parent"], progress, route_fd=sys.stdin.fileno()))
        return dict(enabled=soulseek.ENABLED.is_file())
    if action == "network":
        return dict(network=network.check(search_only=request.get("searchOnly", False)))
    if action in ("check", "repair"):
        path = Path(request["path"])
        if path.suffix.lower() != ".m4b" or path.is_symlink():
            raise Problem("Select a regular M4B file.")
        status = "Checked"
        info = None
        saved_digest = None
        if action == "repair":
            retry = request.get("repairID")
            book, expected = pending_repair(retry, path) if retry else (None, None)
            result = book_actions.fix(path, progress, expected_sha256=expected)
            info = result.get("report")
            saved_digest = result.get("repaired_sha256")
            status = "Repaired and verified" if result["status"] == "verified" else "Unchanged"
            if book and result["original_sha256"] == expected:
                if result["status"] == "unchanged":
                    info = audio.inspect(path, full=True)
                    if path.is_symlink() or repair.file_hash(path) != expected:
                        raise Problem("The downloaded file changed during verification. Wishlist left unchanged.")
                if info and result["status"] in ("verified", "unchanged"):
                    return report(path, info, status, downloaded=book, retry=True, saved_digest=saved_digest or expected)
        return report(path, info, status, saved_digest=saved_digest)
    # Each search keeps its own short-lived selection. A peer prompt for an
    # earlier book can outlive a search, including one with the same row index.
    pinned = {row.get("ticket") for row in preferences.read(preferences.HOME / "downloads.json", [])
              if row.get("stage") != "completed"}
    if action in ("find", "saved"):
        hidden, more = 0, False
        if action == "saved":
            books = book_actions.shortlist()
            if "release" in request:
                books = [b for b in books if b.magnet and b.release == request["release"]]
            if request.get("wish"):
                books = [b for b in books if wishlist.edition_entry(b)["id"] == request["wish"]]
        else:
            field = "author" if request["field"] == "author" else "title"
            terms = {field: request["query"]}
            if field == "title" and request.get("author"):
                terms["author"] = request["author"]
            sources = request.get("sources", list(network.SOURCES))
            if not isinstance(sources, list) or not all(isinstance(s, str) and s in network.SOURCES for s in sources):
                raise Problem("Invalid search networks.")
            if wish_id and request.get("queue") and "archive" in sources:
                sources = [s for s in sources if s in network.AUTOMATIC]
                if not sources:
                    return dict(books=[], warnings=["Select Internet Archive recordings manually in Search."])
            if wish_id and not wishlist.pending(wish_id, request["query"], request.get("author", "")):
                return dict(books=[], warnings=["The wish is no longer active or the file already exists."])
            groups, hidden, more = finder.find(client, **terms,
                page=request.get("page"), show_all=request["expanded"] or request.get("queue", False),
                source=sources, literal=request.get("literal", False))
            books = [b for group in groups for b in group]
        rows = [offer(b, i) for i, b in enumerate(books)]
        choice = None
        if action == "find" and request.get("queue") and field == "title":
            choice = wishlist.recommend(books, rows, request["query"], request.get("author", ""), client.unavailable)
            if choice is not None and wish_id and not wishlist.pending(wish_id, request["query"], request.get("author", "")):
                choice = None
            if choice is None:
                client.warnings.insert(0, "Nothing queued. Review the editions for an exact single M4B with a listed size.")
        ticket = os.urandom(12).hex()
        for stale in client.cache.glob("window*.json"):
            try:
                if stale.stem.removeprefix("window-") not in pinned and time.time() - stale.stat().st_mtime > 3600:
                    stale.unlink()
            except OSError:
                pass
        client.store(client.cache / f"window-{ticket}.json", dict(ticket=ticket, wishID=wish_id, recommendedID=choice, books=[
            asdict(replace(b, direct="") if b.shelf else b) for b in books]))
        return dict(books=rows, hidden=hidden, more=more, ticket=ticket, recommendedID=choice,
                    warnings=list(dict.fromkeys(client.warnings)), unavailable=client.unavailable)
    ticket = request.get("ticket", "")
    if not re.fullmatch("[a-f0-9]{24}", ticket):
        raise Problem("Results have expired. Search again.")
    page = client.cache / f"window-{ticket}.json"
    cache = preferences.read(page, {})
    if request.get("ticket") != cache.get("ticket") or (ticket not in pinned and time.time() - page.stat().st_mtime > 3600):
        raise Problem("Results have expired. Search again.")
    b = Book(**cache["books"][request["id"]])
    if action == "copy":
        url = book_actions.link(client, b)
        if not url:
            raise Problem("No link for this edition.")
        return dict(link=url, message="Link copied")
    if action == "probe":
        return dict(message=" · ".join(peer.probe(b.release, progress).lines()))
    if action != "get":
        raise Problem("Unknown operation.")
    if wish_id and (not b.single_m4b or b.collection or cache.get("wishID") != wish_id
                    or cache.get("recommendedID") != request["id"]):
        raise Problem("This is not the selected single M4B for this wish. Check the wishlist again.")
    route = book_actions.route(b)
    if route == "Saved":
        path = library.destination(b)
        if job and prefs["repair"] and not b.parts and (client.workspace / "repair").is_file():
            if wish_id:
                wishlist.check_recording(b, audio.inspect(path))
            fixed = book_actions.fix(path, progress)
            return report(path, fixed.get("report"), "Saved and verified", downloaded=b,
                          saved_digest=fixed.get("repaired_sha256"))
        if wish_id:
            raise Problem("A file already exists. Review it in the library.")
        return report(path)
    if route in ("Link", "Active"):
        raise Problem("This edition is already active or only offers a link.")
    result = None
    def transfer_progress(item):
        progress(item, finder.provider_name(client.transfer_book or b))
    force = request.get("force", False)
    auto = prefs["auto"] and not wish_id and not force
    # A saved file list lets libtorrent verify local pieces without any peers.
    if route == "P2P" and not force:
        state = peer.probe(b.release, progress)
        if not state.ready:
            if auto:
                result = fallback.alternatives(client, b, progress=transfer_progress)
            if not result:
                return dict(prompt=" · ".join(state.lines()) +
                            (" No suitable alternative found." if auto else ""))
    try:
        if wish_id:
            path, info = audio.download(client, b, progress=transfer_progress, check=wishlist.check_recording)
        else:
            path, info = result or fallback.download(client, b, progress=transfer_progress,
                                    auto=auto, artwork=prefs["artwork"], metadata=prefs["repair"], names=prefs["names"])
    except recovery.Retained as exc:
        return dict(error=str(exc), retained=True)
    except Stalled as exc:
        if b.soul:
            return dict(error=str(exc), provider="Soulseek", networkStall=not isinstance(exc, soulseek.Refused))
        raise
    return finish_download(client, b, path, info, transfer_progress, prefs["repair"])


def finish_download(client, b, path, info, transfer_progress, fix):
    provider = finder.provider_name(client.transfer_book) if client.transfer_book else None
    saved_digest = None
    if not b.parts and fix:
        stamp = library.media_stamp(path)
        if client.workspace:
            client.workspace.mkdir(mode=0o700, parents=True, exist_ok=True)
            (client.workspace / "repair").touch()
        try:
            fixed = book_actions.fix(path, transfer_progress, source=client.transfer_book or b)
            saved_digest = fixed.get("repaired_sha256") or fixed.get("original_sha256")
            info = fixed.get("report") if fixed["status"] == "verified" else None
        except (Problem, OSError) as exc:
            result = report(path, info, "Saved")
            result["warnings"] = ["Repair skipped. " + str(exc), *result["warnings"]]
            # Only the download path can create this evidence. A replaced file
            # or an interrupted hash must never turn an inspection into a transfer.
            if b.author and not b.collection and client.workspace:
                try:
                    wishlist.check_recording(b, info)
                    if not path.is_symlink() and library.media_stamp(path) == stamp:
                        digest = repair.file_hash(path)
                        if library.media_stamp(path) == stamp:
                            result["pendingRepairSHA256"] = digest
                except (Problem, OSError):
                    pass
            return dict(result, provider=provider)
        if fixed["status"] == "unchanged" and fixed.get("warnings"):
            info = audio.inspect(path)
            info["warnings"].extend(fixed["warnings"])
    return dict(report(path, info, "Saved and verified", downloaded=b, saved_digest=saved_digest), provider=provider)


if __name__ == "__main__":
    if sys.argv[1:] == ["--speech-check"]:
        from speech_check import analyze
        print(json.dumps(analyze(**json.load(sys.stdin))))
        sys.exit(0)
    if sys.argv[1:] == ["--soulseek-pool"]:
        import asyncio
        from soulseek_pool import serve
        asyncio.run(serve())
        sys.exit(0)
    try:
        send(**run(json.loads(sys.stdin.readline())))
    except (Problem, OSError, RuntimeError) as exc:
        send(error=str(exc))
    except KeyboardInterrupt:
        send(error="Stopped")
    except Exception as exc:
        send(error=f"Could not complete this operation ({type(exc).__name__}). Try refreshing the results.")
