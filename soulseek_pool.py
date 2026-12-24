"""One local Soulseek connection for transfers, searches and optional app-wide sharing."""
import asyncio
from contextlib import AsyncExitStack
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import library
import preferences
import soulseek
from net import Problem, Stalled
from progress import PeerWait, Transfer
from select_books import Book


def socket_path():
    folder = soulseek.ENABLED.parent
    if not soulseek.ENABLED.is_file():
        raise Problem("Soulseek is off.")
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise Problem("Soulseek requires a private app folder.")
    return folder / "transfers.sock"


async def request(book, progress):
    path = socket_path()
    for attempt in range(60):
        try:
            reader, writer = await asyncio.open_unix_connection(path)
            break
        except (ConnectionRefusedError, FileNotFoundError):
            if attempt in (0, 20, 40):
                # A separate helper keeps siblings alive if the first job is paused.
                cmd = [sys.executable]
                if not getattr(sys, "frozen", False):
                    cmd.append(str(Path(__file__).with_name("engine.py")))
                subprocess.Popen([*cmd, "--soulseek-pool"], start_new_session=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            await asyncio.sleep(.15)
    else:
        raise Stalled("Could not start the shared Soulseek connection.")
    try:
        selection = ([book.soul, book.path, "." + book.track_format, book.release] if book.parts
                     else [book.soul, book.path, book.size])
        writer.write(json.dumps(selection, ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        while True:
            line = await asyncio.wait_for(reader.readline(), 60)
            if not line:
                raise Stalled("Soulseek disconnected. Retry to resume.")
            message = json.loads(line)
            if "error" in message:
                if message.get("refused"):
                    raise soulseek.Refused(message["error"])
                error = Stalled if message.get("stalled", True) else Problem
                raise error(message["error"])
            if message.get("complete") is True:
                return
            if "total" in message:
                progress(Transfer(**message))
            elif "idle" in message:
                progress(PeerWait(**message))
            else:
                progress(message["text"])
    except (TimeoutError, OSError, ValueError) as exc:
        raise Stalled("Lost the shared Soulseek connection.") from exc
    finally:
        writer.close()


async def connect(stack):
    # A foreground search may already have the account lock.
    for _ in range(100):
        try:
            return await stack.enter_async_context(soulseek.session())
        except soulseek.Busy:
            await asyncio.sleep(.25)
    raise Stalled("The Soulseek account is in use.")


async def maintain(parent, notify, *, route_fd=None):
    """Keep the pool alive only while its Mac parent and the opt-in both exist."""
    task = previous = None
    changed = asyncio.Event()
    loop = asyncio.get_running_loop()

    def route_changed():
        if os.read(route_fd, 4096):
            changed.set()
        else:
            loop.remove_reader(route_fd)

    if route_fd is not None:
        loop.add_reader(route_fd, route_changed)
    try:
        while parent > 1 and os.getppid() == parent and soulseek.ENABLED.is_file():
            prefs = preferences.settings()
            if not prefs["stayConnected"]:
                break
            sharing = prefs["share"] if prefs["sharing"] else None
            if task is None or sharing != previous:
                if task:
                    await cancel(task)
                previous = sharing
                task = asyncio.create_task(reconnect(notify, changed))
            done, _ = await asyncio.wait([task], timeout=1)
            if done:
                return await task
    finally:
        if route_fd is not None:
            loop.remove_reader(route_fd)
        if task:
            await cancel(task)


async def cancel(*tasks):
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def reconnect(notify, changed):
    delay = 10
    while True:
        started = time.monotonic()
        changed.clear()
        try:
            notify("Connecting to Soulseek…")
            await serve(online=notify)
        except soulseek.Busy:
            # An existing short-lived pool owns its transfers until idle.
            await asyncio.sleep(2)
        except Stalled as exc:
            # Back off even if login succeeds but the connection drops immediately.
            if time.monotonic() - started >= 60:
                delay = 10
            reason = ("Soulseek login accepted, server replies timed out"
                      if isinstance(exc, soulseek.ReplyTimeout) else "Soulseek disconnected")
            notify(f"{reason} · retrying in {delay}s")
            try:
                await asyncio.wait_for(changed.wait(), timeout=delay)
                delay = 10
            except TimeoutError:
                delay = min(delay * 2, 300)


async def monitor(client, notify):
    notify(soulseek.session_label(client))
    checked = time.monotonic()
    while True:
        await asyncio.sleep(1)
        if not soulseek.connected(client):
            raise Stalled("Soulseek disconnected.")
        if time.monotonic() - checked < 60:
            continue
        try:
            await soulseek.check_session(client)
        except soulseek.ReplyTimeout:
            # One missed heartbeat shouldn't cancel a working peer transfer.
            notify("Checking Soulseek again · sharing unconfirmed")
            await soulseek.check_session(client)
            notify(soulseek.session_label(client))
        prefs = preferences.settings()
        if prefs["sharing"]:
            before = client.shares.get_stats()
            await soulseek.refresh_audio(client, Path(prefs["share"]))
            if client.shares.get_stats() != before:
                await client.shares.report_shares()
                notify(soulseek.session_label(client))
        checked = time.monotonic()


async def serve(idle_seconds=4, *, online=None):
    path = socket_path()
    async with AsyncExitStack() as stack:
        lock = stack.enter_context(path.with_suffix(".lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if online:
                raise soulseek.Busy("Waiting for the active pool.") from None
            return  # Another job started the helper first.
        if path.is_socket():
            path.unlink()
        active = set()
        handlers = set()
        login = None
        last = time.monotonic()

        async def handle(reader, writer):
            nonlocal last, login
            handlers.add(asyncio.current_task())
            key = None
            complete = False

            def send(data):
                writer.write(json.dumps(data).encode() + b"\n")

            def progress(item):
                send({"text": item} if isinstance(item, str) else asdict(item))

            try:
                selection = json.loads(await asyncio.wait_for(reader.readline(), 3))
                if not isinstance(selection, list) or len(selection) not in (3, 4):
                    raise Problem("Invalid Soulseek selection.")
                user, remote, size = selection[:3]
                folder = len(selection) == 4
                if folder:
                    if not all(isinstance(field, str) for field in selection):
                        raise Problem("Invalid Soulseek folder.")
                elif (not isinstance(user, str) or not isinstance(remote, str) or type(size) is not int
                      or not soulseek.allowed(user, remote, size)):
                    raise Problem("Invalid Soulseek selection.")
                if (user, remote) in active:
                    raise Problem("This Soulseek file is already downloading.")
                key = (user, remote)
                active.add(key)
                if not folder:
                    book = Book("", soul=user, path=remote, size=size)
                    # Never accept a local destination from a socket client.
                    partial = soulseek.partial_path(book, library.staging())
                    if not partial.is_file():
                        raise Problem("The Soulseek partial file is missing.")
                if login is None:
                    login = asyncio.create_task(connect(stack))
                progress("Connecting to Soulseek…")
                client = await asyncio.shield(login)
                # EOF is cancellation. Pause this file even when its peer is silent.
                transfer = asyncio.create_task(soulseek.confirm_folder(client, *selection) if folder
                                               else soulseek.receive(client, book, partial, progress))
                closed = asyncio.create_task(reader.read(1))
                try:
                    await asyncio.wait((transfer, closed), return_when=asyncio.FIRST_COMPLETED)
                    if transfer.done():
                        await transfer
                        complete = True
                        send({"complete": True})
                finally:
                    transfer.cancel()
                    closed.cancel()
                    await asyncio.gather(transfer, closed, return_exceptions=True)
            except Problem as exc:
                send({"error": str(exc), "stalled": isinstance(exc, Stalled), "refused": isinstance(exc, soulseek.Refused)})
            except (ConnectionError, TimeoutError):
                send({"error": "Soulseek connection interrupted.", "stalled": True})
            except OSError:
                send({"error": "Could not access the Soulseek transfer.", "stalled": False})
            except (ValueError, TypeError):
                pass
            finally:
                active.discard(key)
                handlers.discard(asyncio.current_task())
                if not online and key and not active and not complete:
                    # A retry must not inherit a failed login or a stale socket.
                    server.close()
                last = time.monotonic()
                writer.close()

        server = await asyncio.start_unix_server(handle, path, limit=16384)
        stack.callback(path.unlink, missing_ok=True)
        async with server:
            try:
                if online:
                    login = login or asyncio.create_task(connect(stack))
                    await monitor(await login, online)
                else:
                    while active or (server.is_serving() and time.monotonic() - last < idle_seconds):
                        await asyncio.sleep(.2)
            finally:
                server.close()
                await cancel(*handlers)
                if login:
                    await cancel(login)
