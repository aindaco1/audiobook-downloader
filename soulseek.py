"""Outbound-only Soulseek sessions shared by the Mac app and terminal."""
import asyncio
import preferences
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import asdict
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path, PureWindowsPath
import re
import resource
import shutil
import time
from urllib.parse import quote
import secrets
import sys

from net import Problem, Stalled
from progress import PeerWait, Transfer
from select_books import (Book, CATALOG, author_matches, clean_title, filename_text, matches, norm, search_match,
                          separate_byline, without_sequence)

LEGACY_SERVICE = "M4B Finder - Soulseek"
APP_SERVICE = "Audiobook Downloader - Soulseek"
ENABLED = preferences.HOME / "soulseek.on"


def credentials(create=False, *, migrate=None, optional=False, replacement=None, forget=False,
                interactive=False, legacy=False):
    """Use one Keychain item. Read the former terminal item only on explicit import."""
    app = getattr(sys, "frozen", False)
    service = LEGACY_SERVICE if legacy else APP_SERVICE
    try:
        from keyring.backends.macOS import Keyring
        if app and not interactive:
            # Only explicit account management may request Keychain access.
            import ctypes
            security = ctypes.CDLL("/System/Library/Frameworks/Security.framework/Security")
            if security.SecKeychainSetUserInteractionAllowed(False):
                raise Problem("Could not open Keychain without interaction.")
        vault = Keyring()
        saved = vault.get_password(service, "Finder")
        if legacy and (forget or create or replacement or migrate):
            raise Problem("The previous terminal login is read-only.")
        if forget:
            if saved is not None:
                vault.delete_password(service, "Finder")
            return None
        if migrate is not None:
            if (not app or not ENABLED.is_file() or
                    not re.fullmatch(r"reader[0-9a-f]{14}", migrate.get("username", "")) or
                    not re.fullmatch(r"[0-9a-f]{24}", migrate.get("password", ""))):
                raise Problem("Invalid migration request.")
            if saved and json.loads(saved) != migrate:
                raise Problem("Existing app login kept.")
        if replacement or (saved is None and (create or migrate is not None)):
            data = replacement or migrate or dict(username="reader" + secrets.token_hex(7), password=secrets.token_hex(12))
            previous = saved
            try:
                vault.set_password(service, "Finder", json.dumps(data))
                saved = vault.get_password(service, "Finder")
                if not saved or json.loads(saved) != data:
                    raise Problem("Could not verify the new Keychain entry.")
            except Exception:
                if previous is not None:
                    vault.set_password(service, "Finder", previous)
                elif replacement:
                    with suppress(Exception):
                        vault.delete_password(service, "Finder")
                raise
        if saved is None and optional:
            return None
        if not saved:
            if legacy:
                raise Problem("No previous terminal login was found.")
            raise Problem("Set up the shared login in Settings or run ./m4b soulseek on.")
        data = json.loads(saved)
        return dict(username=data["username"], password=data["password"])
    except Problem:
        raise
    except Exception:
        raise Problem("Soulseek login unavailable. Unlock Keychain and check access in Manage Soulseek Account.") from None


class Busy(Problem):
    pass


class ReplyTimeout(Stalled):
    """The login succeeded, but the server stopped answering commands."""


async def check_session(client):
    """A login can succeed while subsequent server messages stall in transit."""
    from aioslsk.commands import GetUserStatusCommand
    if not client.session:
        raise Stalled("Disconnected after login. Retry on another network.")
    try:
        await client.execute(GetUserStatusCommand(client.session.user.name), response=True, timeout=6)
    except TimeoutError:
        raise ReplyTimeout("Login accepted, but server replies timed out. Session closed. "
                           "Check whether this network allows Soulseek.") from None


def allow_peer_connections():
    # Finder-launched helpers can inherit a limit of 256 files. Each peer
    # replying to a search needs a socket, alongside transfers and local IPC.
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = 8192 if hard == resource.RLIM_INFINITY else min(8192, hard)
    if soft != resource.RLIM_INFINITY and soft < target:
        with suppress(OSError, ValueError):
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))


def make_client(folder, identity):
    from aioslsk.client import SoulSeekClient
    from aioslsk.settings import Settings
    allow_peer_connections()
    # Never print protocol messages, peer paths or login diagnostics in the TUI.
    log = logging.getLogger("aioslsk")
    log.propagate = False
    if not log.handlers:
        log.addHandler(logging.NullHandler())
    settings = Settings(
        credentials=identity,
        network=dict(upnp=dict(enabled=False), listening=dict(port=0, obfuscated_port=0, error_mode="any")),
        shares=dict(directories=[], scan_on_start=False, download=str(folder)),
        searches=dict(send=dict(request_timeout=30)),
        rooms=dict(auto_join=False, private_room_invites=False),
        debug=dict(search_for_parent=False),
    )
    return SoulSeekClient(settings)


@contextmanager
def login_lock():
    ENABLED.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with ENABLED.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy("Soulseek is in use. Turn off the app’s persistent connection and finish active transfers first.") from None
        yield


@asynccontextmanager
async def session(folder=None, *, setup=False, probe=False, identity=None):
    if not setup and not probe and not ENABLED.is_file():
        raise Problem("Soulseek is off. Use K or ./m4b soulseek on.")
    with login_lock():
        async with _connection(folder, setup, probe, identity) as client:
            yield client


@asynccontextmanager
async def _connection(folder, setup, probe, identity):
    try:
        client = make_client(folder or ENABLED.parent, identity or credentials(create=setup, interactive=setup))
        try:
            async with asyncio.timeout(12):
                await client.start()
            prefs = preferences.settings()
            if not setup and not probe and prefs["sharing"]:
                await refresh_audio(client, Path(prefs["share"]))
            async with asyncio.timeout(12):
                await client.login()
            await check_session(client)
            async with share_searches(client, enabled=not setup and not probe):
                yield client
        finally:
            await asyncio.wait_for(client.stop(), 5)
    except Problem:
        raise
    except ImportError:
        raise Problem("Install the Finder requirements to enable Soulseek.") from None
    except (TimeoutError, ConnectionError):
        raise Stalled("Connection timed out.") from None
    except Exception as exc:
        if type(exc).__name__ == "AuthenticationError":
            raise Problem("The Soulseek login was rejected.") from None
        if type(exc).__name__ in ("ConnectionFailedError", "ConnectionReadError", "ConnectionWriteError"):
            raise Stalled("Soulseek connection interrupted.") from None
        raise Problem(f"Session failed ({type(exc).__name__}).") from None


async def register():
    async with session(setup=True):
        pass
    ENABLED.touch(mode=0o600)


class Refused(Stalled):
    """An alternate may work, but a network change won't lift a peer refusal."""


async def receive(client, book, target, progress):
    """Write one selected file under a local name, ignoring the peer's folder layout."""
    if not allowed(book.soul, book.path, book.size):
        raise Problem("Invalid Soulseek file.")
    if target.is_symlink() or (target.exists() and (not target.is_file() or target.stat().st_nlink != 1)):
        raise Problem("Unsafe partial download. No files changed.")
    offset = target.stat().st_size if target.exists() else 0
    if offset >= book.size or shutil.disk_usage(target.parent).free <= book.size - offset:
        raise Problem("Check the partial file and available disk space.")
    item = await client.transfers.download(book.soul, book.path, paused=True)
    try:
        await watch(item, book, target, progress, offset, client.transfers)
    finally:
        # Stopping one local job must stop its writer, even if the session
        # stays connected for other downloads. Aborting deletes the partial.
        if not item.is_finalized():
            await item.state.pause()


async def queue_position(transfers, item):
    """Only a fresh reply for this file confirms a place in the peer's queue."""
    from aioslsk.exceptions import AioSlskException
    with suppress(AioSlskException, OSError):
        async with asyncio.timeout(6):
            place = await transfers.request_place_in_queue(item)
            if type(place) is int and place > 0:
                return place


async def watch(item, book, target, progress, offset, transfers=None):
    # aioslsk reuses the previous transfer in a persistent session. Queuing
    # a COMPLETE item clears local_path. Bind it before yielding to the writer.
    await item.state.queue()
    item.local_path = str(target.resolve())
    last, updated, retries = offset, time.monotonic(), 0
    waiting_since, siblings = updated, {}
    position, next_check = None, updated + 5
    while True:
        count, state = item.bytes_transferred, item.state.VALUE.name
        if item.filesize not in (None, 0, book.size) or count > book.size:
            raise Problem("Peer changed the listed file size.")
        if state == "COMPLETE":
            if target.is_symlink() or not target.is_file() or target.stat().st_size != book.size:
                raise Stalled("Incomplete Soulseek file.")
            return
        if state == "FAILED" and getattr(item, "fail_reason", None) not in (None, "", "Cancelled"):
            # Peer-supplied reasons can contain private data.
            if item.fail_reason == "File read error.":
                raise Problem("Could not write the Soulseek file. Check storage and permissions.")
            raise Refused("Peer refused this file. Try another source.")
        if state == "FAILED" and offset < count < book.size and retries < 2:
            retries += 1
            offset = count
            progress(f"Soulseek · reconnecting at {count/book.size:.1%}")
            await asyncio.sleep(2)
            await item.state.queue()
            continue
        if item.is_finalized():
            raise Stalled("Peer refused or interrupted the transfer. Try another source.")
        now = time.monotonic()
        if count > last:
            last, updated = count, now
        # A peer can serve one file at a time. Count fresh queue confirmations
        # or bytes from a sibling only while this file is still waiting.
        if not last and state == "QUEUED" and transfers is not None:
            if not getattr(item, "remotely_queued", False):
                position = None
            elif now >= next_check:
                next_check = now + 45
                position = await queue_position(transfers, item)
                if position:
                    updated = time.monotonic()
                continue  # The transfer may have started or failed during the check.
            current = {t.remote_path: t.bytes_transferred for t in transfers.get_downloading()
                       if t.username == book.soul and t.remote_path != book.path}
            if any(size > siblings.get(path, size) for path, size in current.items()):
                updated = now
            siblings = current
        else:
            position = None
        idle = int(now - updated)
        if idle >= 120:
            raise Stalled("No Soulseek progress for two minutes. Try another peer.")
        if count:
            progress(Transfer(count, book.size, item.get_speed(), 1, idle))
        elif position:
            progress(PeerWait(int(now - waiting_since), position=position))
        elif not last and updated > waiting_since and idle < 2:
            # Keep the file's own wait visible for the app's 15-second slot rotation.
            progress(PeerWait(int(now - waiting_since), busy=True))
        else:
            progress(PeerWait(idle))
        await asyncio.sleep(.35)


TRACK_TYPES = (".mp3", ".m4b", ".m4a", ".aac")


def allowed(user, path, size):
    parts = path.replace("/", "\\").split("\\")
    return (0 < len(user) <= 128 and 0 < size <= 12_000_000_000 and len(path) < 2048
            and user.isprintable() and path.isprintable() and path.lower().endswith(TRACK_TYPES)
            and not any(part in (".", "..") for part in parts))


def configure(action):
    if action == "on" and not ENABLED.is_file():
        asyncio.run(register())
    elif action == "off":
        ENABLED.unlink(missing_ok=True)
    if not ENABLED.is_file():
        return "Soulseek off"
    return "Soulseek on · " + ("sharing enabled during sessions" if preferences.settings()["sharing"] else "sharing off")


def connected(client):
    return bool(client.session and client.network.server_connection.state.name == "CONNECTED")


def session_label(client):
    if not connected(client):
        return "Disconnected · sharing inactive"
    count = sum(len(d.items) for d in client.shares.shared_directories)
    owner = "Mac app" if getattr(sys, "frozen", False) else "Terminal"
    return f"{owner} signed in · {count} M4Bs indexed for sharing"


async def session_status():
    label, _ = await session_info()
    return label


async def session_info(*, verify=False):
    """Ask the authenticated local session. A preference or a socket alone is not proof."""
    try:
        with login_lock():
            return "Idle · signed out · sharing inactive", None
    except Busy:
        pass
    path = ENABLED.with_suffix(".sock")
    if not path.parent.stat().st_mode & 0o077:
        try:
            async with asyncio.timeout(8 if verify else 2):
                reader, writer = await asyncio.open_unix_connection(path)
                try:
                    writer.write(b'{"stats":true}\n' if verify else b'{"status":true}\n')
                    await writer.drain()
                    state = json.loads(await reader.readline())
                    if isinstance(state, str):
                        return state, None
                    if (verify and isinstance(state, dict) and isinstance(state.get("session"), str)
                            and type(state.get("files")) is int and state["files"] >= 0):
                        return state["session"], state["files"]
                finally:
                    writer.close()
        except (OSError, ValueError, TimeoutError):
            pass
    return "Busy or connecting · sharing unconfirmed", None


async def check_login(identity, *, import_legacy=False):
    with login_lock():
        if import_legacy:
            if credentials(optional=True, interactive=True) is not None:
                raise Problem("A shared login already exists. Both logins were kept.")
            identity = credentials(legacy=True, interactive=True)
        async with _connection(None, False, True, identity or credentials(interactive=True)):
            if identity:
                credentials(replacement=identity, interactive=True)


def account(command="status", username="", password=""):
    """The public response never contains a password. Probes never share files."""
    note = ""
    if command == "forget":
        with login_lock():
            credentials(forget=True, interactive=True)
            ENABLED.unlink(missing_ok=True)
        note = "Shared login forgotten. Soulseek is off."
    elif command in ("test", "login", "import"):
        identity = None
        if command == "login":
            if (not isinstance(username, str) or not isinstance(password, str)
                    or not username.strip() or not username.isprintable() or len(username) > 128
                    or not password or not password.isprintable() or len(password) > 512):
                raise Problem("Enter a username and password without control characters.")
            identity = dict(username=username.strip(), password=password)
        asyncio.run(check_login(identity, import_legacy=command == "import"))
        note = ("Shared login verified and saved in Keychain." if command != "test" else
                "Sign-in and server reply verified. Test session closed.")
    elif command != "status":
        raise Problem("Unknown account action.")
    login = credentials(optional=True, interactive=True)
    prefs = preferences.settings()
    return dict(username=login["username"] if login else "", scope="Shared", enabled=ENABLED.is_file(),
                session=asyncio.run(session_status()), sharing=prefs["sharing"], note=note,
                eligible=len(completed(Path(prefs["share"]))) if prefs["sharing"] else 0)


def account_lines(profile):
    name = profile["username"] or "No saved login"
    sharing = f'{profile["eligible"]} eligible M4Bs · sharing during sessions' if profile["sharing"] else "Sharing disabled"
    return [f'{profile["scope"]} login · {name}', profile["session"], sharing,
            "Search enabled" if profile["enabled"] else "Search disabled", *([profile["note"]] if profile["note"] else [])]


def partial_path(book, directory):
    ident = selection_id(book.soul, book.path, book.size)
    return directory / (".m4b-" + ident + ".part")


def download(book, target, progress, directory, *, shared=False):
    import library
    # Terminal jobs can join an app-owned pool too. The pool always derives
    # its own staging path, including for CLI --output on a different volume.
    if not shared and (ENABLED.parent / "transfers.sock").is_socket():
        directory = library.staging()
        library.prepare(directory)
        shared = True
    # Reuse bytes only for the same peer, remote path and advertised size.
    partial = partial_path(book, directory)
    if target.exists() or target.is_symlink() or partial.is_symlink():
        raise Problem("Unsafe temporary download path.")
    if not partial.exists():
        partial.touch(mode=0o600, exist_ok=False)
    if not partial.is_file() or partial.stat().st_nlink != 1:
        raise Problem("Unsafe partial download.")

    async def fetch():
        if shared:
            from soulseek_pool import request
            await request(book, progress)
        else:
            async with session(target.parent) as client:
                await receive(client, book, partial, progress)
    with partial.open("rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("This file is already downloading.") from None
        try:
            if partial.stat().st_size != book.size:
                asyncio.run(fetch())
            if partial.is_symlink() or not partial.is_file() or partial.stat().st_size != book.size:
                raise Stalled("Incomplete Soulseek file.")
            library.link_or_copy(partial, target)
            partial.unlink()
        finally:
            if partial.is_file() and not partial.is_symlink() and not partial.stat().st_size:
                partial.unlink()


def link(book):
    return "slsk://" + quote(book.soul, safe="") + "/" + quote(book.path.replace("\\", "/").lstrip("/"))


def availability(book):
    if book.free_slot:
        return "Free slot reported"
    return f"Queue {book.queue}" if book.queue else "No free slot reported"


def selection_id(user, path, size):
    key = f"{user}\0{path}\0{size}".encode()
    return "ss-" + hashlib.sha256(key).hexdigest()[:16]


def identify(remote, stem, author, title):
    # Do not treat an author's name in an unrelated parent folder as a credit.
    names = set(CATALOG["authors"]) | {"Carl Hiaasen"}
    if author:
        names.add(author)
    stem = without_sequence(stem)
    fields = re.split(r"\s+[-–—]\s+", stem)
    by = ""
    for field in fields[:1] + fields[-1:] + list(reversed(remote.parts[-3:-1])):
        field = re.sub(r"\s+audio\s*books?$", "", filename_text(field).strip(" +"), flags=re.I)
        if any(author_matches(field, name) for name in names) and len(norm(field).split()) <= 6:
            by = field.strip()
            break
    if len(fields) >= 2 and not by and norm(stem) != norm(title):
        by = fields[-1] if title and search_match(fields[0], title) else fields[0]
    if author and not by and search_match(str(remote), author):
        by = author
    name = clean_title(stem, by)
    # A matching numeric title query takes precedence over a release year.
    if not (re.match(r"^(?:19|20)\d\d\b", name) and norm(title)[:4] == name[:4]):
        name = re.sub(r"^\[?(?:19|20)\d\d\]?\s+[-–— ]*", "", name)
    name = re.sub(r"\s+[\[(](?:(?:19|20)\d\d|unabridged|\d+k(?:bps)?)[\])]$", "", name, flags=re.I)
    if not norm(name):
        return
    name, by = separate_byline(name, by, title)
    if matches(Book(name, by), author, title):
        return name, by


def attributes(item):
    return {a.key: a.value for a in item.attributes if type(a.value) is int}


def parse(result, item, author, title):
    """A single-file candidate must be a complete M4B."""
    path = item.filename
    if not path.lower().endswith(".m4b") or not allowed(result.username, path, item.filesize):
        return
    remote = PureWindowsPath(path)
    stem = filename_text(remote.stem)
    if re.search(r"\b(?:disc|cd|part|pt|track|chapter)\s*\d+\b|\b\d+\s+of\s+\d+\b", stem, re.I):
        return
    identity = identify(remote, stem, author, title)
    if not identity:
        return
    name, by = identity
    book = Book(name, by, inferred=True, soul=result.username, path=path, size=item.filesize,
                files=[remote.name], free_slot=result.has_free_slots, queue=result.queue_size,
                release=selection_id(result.username, path, item.filesize))
    book.annotate(f"{stem} {remote.parent.name}")
    attrs = attributes(item)
    bitrate = attrs.get(0, 0)
    if 1 <= attrs.get(1, 0) <= 7 * 86400:
        book.seconds = attrs[1]
    if attrs.get(2) in (0, 1):
        book.reported["Bitrate mode"] = "Variable" if attrs[2] else "Constant"
    if 8000 <= attrs.get(4, 0) <= 384000:
        book.reported["Sample rate"] = f"{attrs[4]/1000:g} kHz"
    if attrs.get(5) in (8, 16, 24, 32):
        book.reported["Bit depth"] = f"{attrs[5]} bit"
    speed = getattr(result, "avg_speed", 0)
    if type(speed) is int and speed > 0:
        book.reported["Peer average"] = f"{speed/1e6:.1f} MB/s" if speed >= 1e6 else f"{speed/1000:.1f} kB/s"
    if 8 <= bitrate <= 1536:
        book.kbps = bitrate
    return book


def folder_id(user, folder, entries):
    # Bind the selection to this peer, directory, filenames and exact sizes.
    return selection_id(user, folder + json.dumps(sorted(entries)), sum(size for _, size in entries))


def ordered(entries):
    """Search responses are unordered. Accept only a single sequence from 1."""
    from join_audio import check_order
    if not 2 <= len(entries) <= 255:
        raise Problem("Expected 2–255 parts.")
    paths = [PureWindowsPath(name) for name, _ in entries]
    if any(p.name != name or p.suffix.lower() not in TRACK_TYPES
           for p, (name, _) in zip(paths, entries)):
        raise Problem("Invalid track name.")
    if len(set(paths)) != len(paths) or len({p.suffix.lower() for p in paths}) != 1:
        raise Problem("Conflicting files in Soulseek folder.")

    def number_key(path):
        return [int(t) if t.isdecimal() else t for t in re.split(r"(\d+)", norm(path.stem))]

    paths.sort(key=number_key)
    for p in paths:
        if re.search(r"\b(?:book|vol|volume) 0*\d+\b", norm(p.stem)):
            raise Problem("Separate volumes cannot be joined.")
        total = re.search(r"\b\d+ of (\d+)\b", norm(p.stem))
        if total and int(total[1]) != len(paths):
            raise Problem("Incomplete numbered set.")
    # A numbered list of different M4B titles can be a series of whole books.
    prefix = r"(?:track |chapter |part )" if paths[0].suffix.lower() == ".m4b" else r"(?:track |chapter |part )?"
    if not all(re.match(rf"^{prefix}0*{i} ", norm(p.stem)) for i, p in enumerate(paths, 1)):
        check_order(paths)
    sizes = dict(entries)
    return [(p.name, sizes[p.name]) for p in paths]


def tracks(book):
    """Revalidate saved selections before using even an existing originals folder."""
    if (not book.path.endswith(("/", "\\")) or len(book.files) != book.parts
            or len(book.track_sizes) != book.parts or any(type(n) is not int for n in book.track_sizes)
            or sum(book.track_sizes) != book.size):
        raise Problem("Incomplete Soulseek selection.")
    entries = list(zip(book.files, book.track_sizes))
    if (ordered(entries) != entries or folder_id(book.soul, book.path, entries) != book.release
            or not all(allowed(book.soul, book.path + name, size) for name, size in entries)):
        raise Problem("Soulseek selection changed. Search again.")
    return [Book(book.title, soul=book.soul, path=book.path + name, size=size) for name, size in entries]


async def confirm_folder(client, user, folder, suffix, expected):
    """A search reply can stop at a peer's result limit, even in the middle of a book."""
    from aioslsk.commands import PeerGetDirectoryContentCommand
    from aioslsk.exceptions import AioSlskException
    if (suffix not in TRACK_TYPES or not folder.endswith(("/", "\\"))
            or not allowed(user, folder + "1" + suffix, 1)):
        raise Problem("Invalid Soulseek folder.")
    try:
        rows = await client.execute(PeerGetDirectoryContentCommand(user, folder[:-1]), response=True, timeout=12)
    except (TimeoutError, OSError, AioSlskException):
        raise Stalled("Could not confirm the Soulseek folder. Retry when the peer is available.") from None
    entries = [(f.filename, f.filesize) for row in rows or [] if row.name == folder[:-1]
               for f in row.files if f.filename.lower().endswith(suffix)]
    if not 2 <= len(entries) <= 255 or folder_id(user, folder, entries) != expected:
        raise Problem("Incomplete or changed Soulseek folder. Search again before joining.")


def download_track(client, track, target, progress):
    """Use the existing pool and retain finished parts across queued pauses."""
    import library
    directory = library.staging()
    library.prepare(directory)
    cache = getattr(client, "workspace", None)
    if not cache:
        return download(track, target, progress, directory, shared=True)
    library.prepare(cache)
    saved = cache / (selection_id(track.soul, track.path, track.size) + ".part")
    if not saved.exists():
        download(track, saved, progress, directory, shared=True)
    if (saved.is_symlink() or not saved.is_file() or saved.stat().st_nlink != 1
            or saved.stat().st_size != track.size):
        raise Problem("Invalid saved Soulseek track.")
    with saved.open("rb") as source, target.open("xb") as output:
        shutil.copyfileobj(source, output, 1024 * 1024)


def folder_book(peer, folder, entries, author, title):
    try:
        tracks = ordered(entries)
    except Problem:
        return
    remote = PureWindowsPath(folder)
    identity = identify(remote, filename_text(remote.name), author, title)
    if not identity:
        # Some peers put the title on each part inside a generic audio folder.
        stem = re.sub(r"(?i)[\s._–—-]+(?:(?:part|pt|track|chapter|disc|cd)[\s._-]*)?0*1(?:\s+of\s+\d+)?$",
                      "", PureWindowsPath(tracks[0][0]).stem)
        if stem and all(norm(PureWindowsPath(name).stem).startswith(norm(stem) + " ") for name, _ in tracks):
            identity = identify(remote / tracks[0][0], filename_text(stem), author, title)
    if not identity:
        return
    names, sizes = zip(*tracks)
    book = Book(*identity, inferred=True, soul=peer.username, path=folder, size=sum(sizes),
                files=list(names), track_sizes=list(sizes), parts=len(tracks),
                free_slot=peer.has_free_slots, queue=peer.queue_size,
                release=folder_id(peer.username, folder, tracks))
    book.annotate(f"{remote.name} {names[0]}")
    if not book.collection:
        return book


def selections(peers, author, title):
    folders = {}
    for peer in peers:
        for item in peer.shared_items:
            path = item.filename
            if not allowed(peer.username, path, item.filesize):
                continue
            remote = PureWindowsPath(path)
            folder = path[:-len(remote.name)]
            key = peer.username, folder, remote.suffix.lower()
            _, items = folders.setdefault(key, (peer, {}))
            items[path, item.filesize] = item
    for (_, folder, suffix), (peer, items) in folders.items():
        if folder and 2 <= len(items) <= 255:
            entries = [(PureWindowsPath(path).name, size) for path, size in items]
            group = folder_book(peer, folder, entries, author, title)
            if group:
                durations = [attributes(item).get(1, 0) for item in items.values()]
                if min(durations) > 0 and sum(durations) <= 7 * 86400:
                    group.seconds = sum(durations)
                yield group
                continue
        if suffix == ".m4b":
            for item in items.values():
                if book := parse(peer, item, author, title):
                    yield book


async def search(client, author, title, seconds=9):
    query = " ".join(x for x in norm(f"{author} {title}").split() if len(x) > 1)
    if not query:
        raise Problem("Enter a longer search.")
    # Keep the M4B-specific search and use a second query without a format filter.
    broad = query
    if norm(author) and title:
        words = [w for w in norm(title).split() if len(w) > 2 and w not in ("the", "del")]
        if words:
            broad = " ".join(words + [norm(author).split()[-1]])
    requests = [await client.searches.search(query + " m4b"), await client.searches.search(broad)]
    await asyncio.sleep(seconds)
    peers = (peer for request in requests for peer in request.results)
    return list(selections(peers, author, title))


@asynccontextmanager
async def share_searches(client, *, enabled=True):
    """Accept local searches and session checks over the private socket."""
    path = ENABLED.with_suffix(".sock")
    if not enabled or path.parent.stat().st_mode & 0o077:
        yield
        return

    async def handle(reader, writer):
        try:
            async with asyncio.timeout(15):
                request = json.loads(await reader.readline())
                if request in ({"status": True}, {"stats": True}):
                    reply = session_label(client)
                    if "stats" in request and connected(client):
                        # Only an explicit network check asks the server. Never
                        # accept a remote username from a local socket client.
                        from aioslsk.commands import GetUserStatsCommand
                        try:
                            stats = await client.execute(GetUserStatsCommand(client.session.user.name),
                                                         response=True, timeout=6)
                            if connected(client):
                                reply = dict(session=session_label(client), files=stats.shared_file_count)
                        except Exception:
                            reply = "No server reply · sharing unconfirmed"
                    writer.write(json.dumps(reply).encode() + b"\n")
                    await writer.drain()
                    return
                if not (isinstance(request, list) and len(request) == 2
                        and all(isinstance(q, str) and len(q) <= 512 for q in request)):
                    return
                books = await search(client, *request)
                writer.write(json.dumps([asdict(b) for b in books]).encode() + b"\n")
                await writer.drain()
        except (ValueError, OSError, Problem, TimeoutError):
            pass
        finally:
            writer.close()

    # Only the process holding the account lock can create or clean up the socket.
    try:
        if path.is_socket():
            path.unlink()
        server = await asyncio.start_unix_server(handle, path, limit=8192)
    except OSError:
        yield  # A long or read-only home path must not interrupt a transfer.
        return
    try:
        async with server:
            yield
    finally:
        with suppress(OSError):
            path.unlink()


async def collect(author, title, seconds=9):
    try:
        async with session() as client:
            return await search(client, author, title, seconds)
    except Busy:
        pass
    # A download may still be connecting or indexing the sharing folder.
    path = ENABLED.with_suffix(".sock")
    if not path.parent.stat().st_mode & 0o077:
        for _ in range(20):
            try:
                reader, writer = await asyncio.open_unix_connection(path, limit=8_000_000)
            except (ConnectionRefusedError, FileNotFoundError):
                await asyncio.sleep(.15)
                continue
            try:
                writer.write(json.dumps([author, title]).encode() + b"\n")
                await writer.drain()
                reply = await asyncio.wait_for(reader.readline(), 16)
                if reply:
                    return [Book(**row) for row in json.loads(reply)]
            except (ValueError, OSError, TypeError):
                pass
            finally:
                writer.close()
            break
    # The download may have finished before the search returned.
    async with session() as client:
        return await search(client, author, title, seconds)


def file_identity(stat):
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def completed(root):
    """Allow regular, verified M4Bs only. Never let the client scan the folder."""
    import audio
    import library
    from net import Client
    custom = preferences.settings().get("originals")
    if (not root.is_dir() or root == Path.home() or root == Path.home() / "Desktop"
            or root.parent == root or any(d.is_symlink() or d.name.startswith(".")
                or library.is_originals(d, custom) for d in (root, *root.parents))):
        return []
    cache = preferences.CACHE / "verified.json"
    known, current, files = preferences.read(cache, {}), {}, []
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith(".") and not d.endswith((".partial", ".part"))
                   and not (Path(folder) / d).is_symlink() and not library.is_originals(Path(folder) / d, custom)]
        for name in names:
            path = Path(folder) / name
            if (name.startswith(".") or path.suffix.lower() != ".m4b" or path.is_symlink()
                    or path.stem.lower().endswith((".part", ".partial", ".tmp"))):
                continue
            try:
                stat = path.stat()
                if not path.is_file() or stat.st_nlink != 1:
                    continue
                fingerprint = file_identity(stat)
                if known.get(str(path)) != fingerprint:
                    audio.inspect(path)
                if path.is_symlink() or file_identity(path.stat()) != fingerprint:
                    continue
                current[str(path)] = fingerprint
                files.append((path, stat))
            except (OSError, Problem, ValueError, KeyError):
                continue
    try:
        Client().store(cache, current)
    except OSError:
        pass
    return files


async def refresh_audio(client, root):
    # Only the event loop may replace the index used by active searches and uploads.
    files = await asyncio.to_thread(completed, root)
    return index_audio(client, root, files)


def index_audio(client, root, files=None):
    from aioslsk.shares.model import SharedItem
    class VerifiedItem(SharedItem):
        def __init__(self, share, path, stat):
            subdir = str(path.parent.relative_to(root)) if path.parent != root else ""
            super().__init__(share, subdir, path.name, stat.st_mtime)
            self.identity = file_identity(stat)

        def __fspath__(self):
            path = Path(super().get_absolute_path())
            if (any(p.is_symlink() for p in (path, *path.parents))
                    or file_identity(path.stat()) != self.identity):
                raise FileNotFoundError("The shared audiobook changed.")
            return str(path)

        def get_absolute_path(self):
            # aioslsk retains this path while an upload waits in its queue.
            # Check now and again when the file is opened, even after a rescan.
            os.fspath(self)
            return self

    if files is None:
        files = completed(root)
    for directory in list(client.shares.shared_directories):
        if not files or directory.directory != str(root):
            client.shares.remove_shared_directory(directory)
    if files:
        current = client.shares.shared_directories
        share = current[0] if current else client.shares.add_shared_directory(str(root))
        share.items = {VerifiedItem(share, path, stat) for path, stat in files}
    client.shares.rebuild_term_map()
    return len(files)
