"""Private, local retries for a finished single-file transfer."""
import json
import mmap
from pathlib import Path
import re
import shutil
import tempfile
import uuid

import audio
import library
from net import Problem
import preferences
import repair
from select_books import Book


class Retained(Problem):
    pass


def terminal_folder(ident):
    if not re.fullmatch("[a-f0-9]{12}", ident):
        raise Problem("Invalid recovery ID.")
    return preferences.HOME / "Recovery" / ident


def retain(client, book, directory, path, error):
    """Save only the fields needed to name and verify this book, never a remote URL."""
    workspace = getattr(client, "workspace", None)
    folder = workspace or terminal_folder(uuid.uuid4().hex[:12])
    if folder.parent.is_symlink() or folder.is_symlink():
        raise Problem("Unsafe recovery folder.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=bool(workspace))
    saved = folder / "unverified.part"
    digest = repair.file_hash(path)
    library.link_or_copy(path, saved, verify=lambda p: repair.file_hash(p) == digest)
    saved.chmod(0o600)
    fields = {k: getattr(book, k) for k in ("title", "author", "narrator", "lang", "inferred", "archive")}
    with (folder / "recovery.json").open("x") as out:
        json.dump(dict(book=fields, sha256=digest, selection=getattr(client, "selection", None),
                       output=str(Path(directory).expanduser().absolute()) if directory else None), out)
    message = f"{error} File kept for local verification or repair."
    if not workspace:
        message += f" Run ./m4b recover {folder.name} or add --repair."
    return Retained(message)


def restore_index(path, target):
    """Recover a trailing movie index hidden by an open-ended media box."""
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        pos = 0
        while pos + 8 <= len(data):
            size = int.from_bytes(data[pos:pos+4], "big")
            if data[pos+4:pos+8] == b"mdat" and (not size or pos + size > len(data)):
                index = data.rfind(b"moov") - 4
                if (pos + 8 < index < pos + 2**32 and data[index+12:index+16] == b"mvhd"
                        and index + int.from_bytes(data[index:index+4], "big") == len(data)):
                    # The only changed bytes delimit mdat. Keep all media and the original index.
                    shutil.copyfile(path, target)
                    with target.open("r+b") as out:
                        out.seek(pos)
                        out.write((index - pos).to_bytes(4, "big"))
                    return
                break
            if size < 8:
                break
            pos += size
    raise Problem("No safe index repair found. File kept. Missing audio requires another recording.")


def recover(folder, mode, progress, *, selection=None, check=None):
    """Never fall back to a provider or let an unverified copy enter the library."""
    saved, record = folder / "unverified.part", folder / "recovery.json"
    if (mode not in ("verify", "repair") or folder.parent.is_symlink() or folder.is_symlink()
            or any(f.is_symlink() or not f.is_file() for f in (saved, record))):
        raise Problem("The retained file is missing or unavailable.")
    state = preferences.read(record, {})
    progress("Checking the retained file…")
    if (not isinstance(state, dict) or state.get("selection") != selection or not saved.stat().st_size
            or repair.file_hash(saved) != state.get("sha256")):
        raise Problem("The retained file changed or belongs to another download.")
    book = Book(**state["book"])
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        candidate = saved
        try:
            info = audio.inspect(saved, full=True)
        except audio.InvalidAudio:
            if mode != "repair":
                raise
            progress("Checking for a recoverable M4B index…")
            candidate = Path(tmp) / "repaired.m4b"
            restore_index(saved, candidate)
            info = audio.inspect(candidate, full=True)
        if check:
            check(book, info)
        dest = library.destination(book, state["output"], info["metadata"])
        library.prepare(dest.parent)
        if dest.is_symlink() or dest.exists():
            raise Problem("The destination already exists. File kept. No files replaced.")
        if candidate != saved:
            backup = library.originals(dest) / (dest.stem + " (before recovery).m4b")
            library.prepare_originals(backup.parent)
            if not backup.exists():
                library.link_or_copy(saved, backup, verify=lambda p: repair.file_hash(p) == state["sha256"])
            if backup.is_symlink() or not backup.is_file() or repair.file_hash(backup) != state["sha256"]:
                raise Problem("Recovery backup already exists. No files replaced.")
        # Stage on the destination volume for exclusive, atomic publication.
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".m4b-") as stage:
            ready = Path(stage) / "audio.part"
            library.link_or_copy(candidate, ready, verify=lambda p: repair.file_hash(p) == repair.file_hash(candidate))
            audio.publish(ready, dest)
    if selection is None:
        saved.unlink()
        record.unlink()
        folder.rmdir()
    return book, dest, info
