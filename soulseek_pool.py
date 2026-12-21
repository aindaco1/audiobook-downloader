"""One short-lived local Soulseek connection shared by independent app jobs."""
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
        writer.write(json.dumps([book.soul, book.path, book.size], ensure_ascii=False).encode() + b"\n")
        await writer.drain()
        while True:
            line = await asyncio.wait_for(reader.readline(), 60)
            if not line:
                raise Stalled("Soulseek disconnected. Retry to resume.")
            message = json.loads(line)
            if "error" in message:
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


async def serve(idle_seconds=4):
    path = socket_path()
    async with AsyncExitStack() as stack:
        lock = stack.enter_context(path.with_suffix(".lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return  # Another job started the helper first.
        if path.is_socket():
            path.unlink()
        active = set()
        login = None
        last = time.monotonic()

        async def handle(reader, writer):
            nonlocal last, login
            key = None
            complete = False

            def send(data):
                writer.write(json.dumps(data).encode() + b"\n")

            def progress(item):
                send({"text": item} if isinstance(item, str) else asdict(item))

            try:
                user, remote, size = json.loads(await asyncio.wait_for(reader.readline(), 3))
                if (not isinstance(user, str) or not isinstance(remote, str) or type(size) is not int
                        or not soulseek.allowed(user, remote, size)):
                    raise Problem("Invalid Soulseek selection.")
                if (user, remote) in active:
                    raise Problem("This Soulseek file is already downloading.")
                key = (user, remote)
                active.add(key)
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
                transfer = asyncio.create_task(soulseek.receive(client, book, partial, progress))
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
                send({"error": str(exc), "stalled": isinstance(exc, Stalled)})
            except (ConnectionError, TimeoutError):
                send({"error": "Soulseek connection interrupted.", "stalled": True})
            except OSError:
                send({"error": "Could not access the Soulseek transfer.", "stalled": False})
            except (ValueError, TypeError):
                pass
            finally:
                active.discard(key)
                if key and not active and not complete:
                    # A retry must not inherit a failed login or a stale socket.
                    server.close()
                last = time.monotonic()
                writer.close()

        server = await asyncio.start_unix_server(handle, path, limit=16384)
        stack.callback(path.unlink, missing_ok=True)
        async with server:
            while active or (server.is_serving() and time.monotonic() - last < idle_seconds):
                await asyncio.sleep(.2)
