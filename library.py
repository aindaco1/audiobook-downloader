"""One local path for each author and title, independent of the provider."""
import ctypes as c
from dataclasses import replace
import errno
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys
import preferences
from mutagen import MutagenError
from mutagen.mp4 import MP4

from net import Problem
from select_books import RIP_SUFFIX, Book, canonical_author, edition_title, filename_text, full_title, nfc, norm

DESKTOP = Path.home() / "Desktop"


def component(value, fallback):
    # Provider text is a single name, never a filesystem path.
    value = re.sub(r"\s*[/\\:]+\s*", " – ", value)
    value = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return value.lstrip(". ").strip(" –") or fallback


def author_name(value):
    parts = re.split(r"\s*,\s*", value.split(";")[0])
    value = parts[0]
    if (len(parts) == 2 and len(value.split()) == 1
            and "(" not in parts[1] and norm(parts[1]) not in ("jr", "sr")):
        value = parts[1] + " " + value
    value = re.sub(r"\s*\((?:author|editor|translator)\)$", "", value, flags=re.I)
    return component(canonical_author(value), "Unknown Author")


def confirmed_author(listed, credited):
    """Require the entire byline, even when a surname-first folder changes the order."""
    listed, credited = canonical_author(listed), canonical_author(credited)
    if norm(listed) == norm(credited):
        return listed
    for name, other in ((listed, credited), (credited, listed)):
        surname, comma, given = name.partition(",")
        if comma and norm(other) == norm(canonical_author(f"{given} {surname}")) == norm(author_name(name)):
            return other
    return ""


def title_name(book, *, legacy=False):
    title = component(edition_title(book), "Untitled")
    return title if legacy else title.replace(" – ", " - ")


def destination(book, directory=None, metadata=None):
    """An explicit --output is an exact directory override."""
    author = book.author
    if metadata and (not author or book.inferred):
        author = metadata.get("author") or author
        if norm(book.author) == norm(book.title):
            # Older selections could have the entire filename in both fields.
            book = replace(book, author=author)
    folder = (Path(directory).expanduser() if directory is not None else
              root() / author_name(author))
    title = title_name(book)
    dest = folder / (title + ".m4b")
    if book.soul and book.single_m4b:
        # An older download can still have the exact audio profile in its
        # name. Keep that selection attached to its file after normalization.
        suffix = RIP_SUFFIX.search(filename_text(PureWindowsPath(book.path).stem))
        if suffix:
            legacy = folder / (title + suffix[0] + ".m4b")
            if legacy.is_file() and not legacy.is_symlink():
                return legacy
    if " - " in title and not dest.exists():
        # Existing downloads used an en dash for colons.
        legacy = folder / (title_name(book, legacy=True) + ".m4b")
        if legacy != dest and legacy.is_file() and not legacy.is_symlink():
            return legacy
    return dest


def originals(path):
    books = root()
    managed = path.parent.parent == books
    prefs = preferences.settings()
    custom = prefs.get("originals")
    if custom:
        folder = Path(custom)
        if folder.is_symlink() or not folder.is_dir():
            raise Problem("Reconnect or choose an available M4B Originals folder.")
        base = folder.resolve()
        if any(base.is_relative_to(d) or d.is_relative_to(base)
               for d in (books.resolve(), Path(prefs["share"]).resolve())):
            raise Problem("Choose a separate M4B Originals folder outside the library and share.")
    else:
        folder = (books.parent if managed else path.parent) / "M4B Originals"
    return folder / path.parent.name if managed else folder


def is_originals(folder, custom):
    # Mark custom folders so earlier locations stay private after a settings change.
    return (folder.name.casefold() == "m4b originals" or str(folder) == custom
            or (folder / ".m4b-originals").exists())


def prepare_originals(folder):
    custom = preferences.settings().get("originals")
    if custom:
        base = Path(custom)
        if base not in (folder, folder.parent) or base.is_symlink() or not base.is_dir():
            raise Problem("M4B Originals folder changed or unavailable. Try again.")
        marker = base / ".m4b-originals"
        if marker.is_symlink():
            raise Problem("Choose a regular originals folder.")
        if not marker.exists():
            marker.touch(mode=0o600)
    prepare(folder)


def link_or_copy(source, target, verify=None):
    """Keep exclusive creation across volumes and discard incomplete copies."""
    try:
        os.link(source, target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    with source.open("rb") as src:
        output = target.open("xb")
        created = os.fstat(output.fileno())
        try:
            with output:
                shutil.copyfileobj(src, output, length=1024 * 1024)
            if verify and not verify(target):
                raise Problem("Backup verification failed. Original retained.")
        except BaseException:
            if target.exists() and os.path.samestat(created, target.lstat()):
                target.unlink()
            raise


def media_stamp(path):
    # Publishing a verified file can change the link count and Finder flags.
    stat = path.lstat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def media_files(wanted_author=None):
    """Use the managed author layout for wish matching. Maintenance can scan nested folders."""
    directory = root()
    custom = preferences.settings()["originals"]
    if directory.is_symlink() or not directory.is_dir() or is_originals(directory, custom):
        if wanted_author is None:
            raise Problem("Reconnect or choose an available library folder.")
        return

    def failed(_):
        if wanted_author is None:
            raise Problem("Could not read a library folder. Check permissions and scan again.")

    for base, folders, files in os.walk(directory, onerror=failed):
        folder = Path(base)
        folders[:] = sorted(d for d in folders if not d.startswith(".") and not (folder/d).is_symlink()
                            and (wanted_author is None or folder == directory and wanted_author(d))
                            and not is_originals(folder/d, custom))
        if wanted_author and folder == directory:
            continue
        for name in sorted(files):
            path = folder / name
            if (not name.startswith(".") and path.suffix.lower() == ".m4b" and not path.is_symlink()
                    and not path.stem.lower().endswith((".part", ".partial", ".tmp")) and path.is_file()):
                yield path


def tagged_books(wanted_author):
    """Read book tags only in relevant managed author folders, without decoding audio."""
    from book_metadata import FREE, first
    for path in media_files(wanted_author):
        try:
            stamp = media_stamp(path)
            file = MP4(path)
            tags = file.tags or {}
            title = full_title(first(tags, "©nam"), first(tags, FREE+"SUBTITLE"))
            author = first(tags, "©ART") or first(tags, "aART")
            if (title and author and file.info.length > 0 and not path.is_symlink()
                    and media_stamp(path) == stamp):
                yield path, stamp, Book(title, author)
        except (MutagenError, OSError, ValueError, IndexError):
            continue


def finish_originals(original, report, unchanged, *, keep=""):
    """Only the newly created backup or track set can go to Trash, after publication."""
    from chapters import missing
    report["originals"] = keep or "Kept in M4B Originals"
    if report.get("trimmed"):
        report["originals"] += f" · Trimmed {report['trimmed']:.1f}s of silence"
    if keep or report.get("trimmed"):
        return False
    metadata = report["metadata"]
    if (not preferences.settings().get("trashOriginals") or report["warnings"] or missing(report)
            or not metadata.get("published") or not metadata.get("cover") or not metadata.get("comment")):
        return False
    for field in ("title", "author", "album", "narrator", "publisher", "language", "date"):
        value = norm(metadata.get(field) or "")
        if value in ("", "unknown", "unknown " + field, "untitled", "n a", "none", "tbd", "und"):
            return False
    try:
        from send2trash import send2trash
        if original.is_symlink() or original.parent.is_symlink() or not unchanged():
            return False
        send2trash(str(original))
    except (ImportError, OSError, RuntimeError, ValueError):
        report["originals"] = "Kept in M4B Originals · Trash unavailable"
        return False
    report["originals"] = "Moved to Trash"
    return True


def prepare(folder):
    if folder.parent in (root(), root().parent / "M4B Originals") and folder.parent.is_symlink():
        raise Problem("Choose a regular library or originals folder.")
    if folder.is_symlink():
        raise Problem("The destination folder is a link. No files changed.")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)


def root():
    path = Path(preferences.settings()["download"])
    return DESKTOP / "Audiobooks" if path == preferences.DEFAULT else path


def staging():
    return DESKTOP if root() == DESKTOP / "Audiobooks" else root()


def _extension_flag(path, *, hide=False):
    """Read or set Finder's per-file flag without touching the real extension."""
    if sys.platform != "darwin" or path.is_symlink():
        return False
    try:
        cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        ptr = c.c_void_p
        create = cf.CFURLCreateFromFileSystemRepresentation
        create.argtypes = [ptr, c.c_char_p, c.c_long, c.c_bool]
        create.restype = ptr
        raw = os.fsencode(path.absolute())
        url = create(None, raw, len(raw), False)
        if not url:
            return False
        try:
            key = ptr.in_dll(cf, "kCFURLHasHiddenExtensionKey")
            yes = ptr.in_dll(cf, "kCFBooleanTrue")
            if not hide:
                read = cf.CFURLCopyResourcePropertyForKey
                read.argtypes = [ptr, ptr, c.POINTER(ptr), ptr]
                read.restype = c.c_bool
                value = ptr()
                if not read(url, key, c.byref(value), None) or not value:
                    return False
                cf.CFRelease(value)
                return value.value == yes.value
            set_value = cf.CFURLSetResourcePropertyForKey
            set_value.argtypes = [ptr, ptr, ptr, ptr]
            set_value.restype = c.c_bool
            return set_value(url, key, yes, None)
        finally:
            cf.CFRelease(ptr(url))
    except (OSError, AttributeError, ValueError):
        return False


def hide_extension(path):
    return preferences.settings()["hide"] and _extension_flag(path, hide=True)


def rename_exclusive(path, target):
    """Same-directory rename with an atomic no-replace check on macOS."""
    if path.parent != target.parent or path.is_symlink() or not path.is_file():
        raise Problem("Choose a regular file in the same author folder.")
    if sys.platform == "darwin":
        rename = c.CDLL(None, use_errno=True).renamex_np
        rename.argtypes = [c.c_char_p, c.c_char_p, c.c_uint]
        if rename(os.fsencode(path), os.fsencode(target), 0x00000004):  # RENAME_EXCL
            err = c.get_errno()
            raise OSError(err, os.strerror(err))
    else:
        os.link(path, target)
        path.unlink()


def file_plan(path, report):
    """Only organize files in the managed library. Never move an author folder."""
    if path.parent.parent != root() or path.parent.is_symlink() or path.is_symlink():
        return path, False
    metadata = report["metadata"]
    title = full_title(metadata.get("title") or "", metadata.get("subtitle"))
    stem = component(title, "").replace(" – ", " - ")
    target = path
    if (stem and metadata.get("author") and norm(author_name(metadata["author"])) == norm(path.parent.name)
            and nfc(path.stem) != nfc(stem)):
        target = path.with_name(stem + ".m4b")
    hide = sys.platform == "darwin" and preferences.settings()["hide"] and not _extension_flag(path)
    return target, hide


def organize(path, report, downloaded=None):
    """Run after verification, before recording the final path or syncing it."""
    target, hide = file_plan(path, report)
    # Archive tags sometimes repeat a provider filename instead of the title.
    # Keep the selected work's path so a second search finds the saved file.
    if target != path and not (downloaded and downloaded.archive):
        try:
            rename_exclusive(path, target)
            path = target
        except FileExistsError:
            report["warnings"].append("Filename already in use. Both files kept.")
        except (OSError, Problem):
            report["warnings"].append("Could not rename the file. Kept the current name.")
    if hide and (not hide_extension(path) or not _extension_flag(path)):
        report["warnings"].append("Finder could not hide the filename extension.")
    return path
