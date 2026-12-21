"""Single-operation JSON lines adapter. No HTTP listener or shell."""
from dataclasses import asdict, replace
import json
import os
import re
from pathlib import Path
import sys
import time

import audio
import cli
import fallback
import finder
import join_audio
import library
import network
import peer
import preferences
import soulseek
import book_actions
from net import Client, Problem
from select_books import Book


def send(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


def progress(item):
    now = time.monotonic()
    fraction = getattr(item, "fraction", None)
    if fraction is None or fraction == 1 or now - getattr(progress, "last", 0) > .25:
        send(progress=str(item), fraction=fraction)
        progress.last = now


def offer(b, index):
    route = book_actions.route(b)
    source = ("Soulseek" if b.soul else "Golden Audiobooks" if b.golden else
              "I Am Going To Read" if b.shelf else "AudioBook Bay")
    detail = cli.describe(b)
    if b.soul:
        detail += " · " + soulseek.availability(b)
    if b.parts:
        rule = join_audio.listing(b)
        detail += " · " + ("Verified chapter map" if rule else "Part markers")
        if rule and rule.get("damaged"):
            detail += " · Damaged tracks, some speech may be missing"
    return dict(id=index, title=library.title_name(b), author=b.author or "Unknown author",
                narrator=b.narrator, collection=b.collection, source=source, route=route, detail=detail)


def report(path, info=None, status="Checked"):
    r = info or audio.inspect(path)
    m = r["metadata"]
    parts = [m.get("author"), m.get("narrator"), m.get("language") or "Language unknown",
             f'{r["codec"]} {r["kbps"] or "?"} kb/s', f'{len(r["chapters"])} chapters',
             "Cover embedded" if m.get("cover") else "No cover"]
    return dict(path=str(path), message=status + " · " + path.stem,
                detail=" · ".join(filter(None, parts)), warnings=r["warnings"],
                chapters=[c["title"] for c in r["chapters"]])


def run(request):
    action = request["action"]
    prefs = preferences.settings()
    client = Client()
    client.notify = progress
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
        return dict(message="Ready", torrent=peer.library().version, imaging=Image.__version__)
    if action == "migrate-login":
        # Local upgrade over an anonymous stdin pipe only. No credential output.
        soulseek.credentials(migrate=request["login"])
        return dict(message="App login verified")
    if action == "settings":
        return dict(settings=prefs, enabled=soulseek.ENABLED.is_file(), shortlist=bool(book_actions.shortlist()))
    if action == "soulseek":
        message = soulseek.configure("on" if request["enable"] else "off")
        return dict(message=message, enabled=soulseek.ENABLED.is_file())
    if action == "network":
        return dict(network=network.check())
    if action in ("check", "repair"):
        path = Path(request["path"])
        if path.suffix.lower() != ".m4b" or path.is_symlink():
            raise Problem("Select a regular M4B file.")
        status = "Checked"
        if action == "repair":
            status = "Repaired and verified" if book_actions.fix(path, progress)["status"] == "verified" else "Unchanged"
        return report(path, status=status)
    # Each page keeps its own short-lived selection. A peer prompt for an
    # earlier book can outlive a search, including one with the same row index.
    if action in ("find", "saved"):
        hidden, more = 0, False
        if action == "saved":
            books = book_actions.shortlist()
        else:
            field = "author" if request["field"] == "author" else "title"
            groups, hidden, more = finder.find(client, **{field: request["query"]},
                page=request["page"], show_all=request["expanded"], source="all")
            books = [b for group in groups for b in group]
        rows = [offer(b, i) for i, b in enumerate(books)]
        ticket = os.urandom(12).hex()
        for stale in client.cache.glob("window*.json"):
            try:
                if time.time() - stale.stat().st_mtime > 3600:
                    stale.unlink()
            except OSError:
                pass
        client.store(client.cache / f"window-{ticket}.json", dict(ticket=ticket, books=[
            asdict(replace(b, direct="") if b.shelf else b) for b in books]))
        return dict(books=rows, hidden=hidden, more=more, ticket=ticket,
                    warnings=list(dict.fromkeys(client.warnings)))
    ticket = request.get("ticket", "")
    if not re.fullmatch("[a-f0-9]{24}", ticket):
        raise Problem("Results have expired. Search again.")
    page = client.cache / f"window-{ticket}.json"
    cache = preferences.read(page, {})
    if request.get("ticket") != cache.get("ticket") or time.time() - page.stat().st_mtime > 3600:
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
    route = book_actions.route(b)
    if route == "Saved":
        return report(library.destination(b))
    if route in ("Link", "Active"):
        raise Problem("This edition is already active or only offers a link.")
    result = None
    force = request.get("force", False)
    if route in ("P2P", "Resume") and not force:
        state = peer.probe(b.release, progress)
        if not state.ready:
            if prefs["auto"]:
                result = fallback.alternatives(client, b, progress=progress)
            if not result:
                return dict(prompt=" · ".join(state.lines()) +
                            (" No suitable alternative found." if prefs["auto"] else ""))
    path, info = result or fallback.download(client, b, progress=progress,
                            auto=prefs["auto"] and not force, artwork=prefs["artwork"])
    if not b.parts and prefs["repair"]:
        try:
            book_actions.fix(path, progress)
            info = None
        except (Problem, OSError) as exc:
            return report(path, info, "Saved · repair skipped (" + str(exc) + ")")
    return report(path, info, "Saved and verified")


if __name__ == "__main__":
    try:
        send(**run(json.loads(sys.stdin.readline())))
    except (Problem, OSError, RuntimeError) as exc:
        send(error=str(exc))
    except KeyboardInterrupt:
        send(error="Stopped")
    except Exception as exc:
        send(error=f"Could not complete this operation ({type(exc).__name__}). Try refreshing the results.")
