"""One local path for each author and title, independent of the provider."""
from pathlib import Path
import re
import preferences

from net import Problem
from select_books import CATALOG, clean_title, norm

DESKTOP = Path.home() / "Desktop"
AUTHORS = {norm(name): name for name in CATALOG["authors"]}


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
    return component(AUTHORS.get(norm(value), value), "Unknown Author")


def title_name(book):
    title = re.sub(r"\.m4b$", "", book.title, flags=re.I)
    title = clean_title(title, book.author)
    # Keep subtitles and genuine parentheticals. Remove only known release labels.
    while True:
        match = re.search(r"\s*[\[(]([^()\[\]]+)[\])]\s*$", title)
        if not match or not match.start():
            break
        text = match[1].strip()
        if not ((book.narrator and norm(text) == norm(book.narrator)) or
                re.fullmatch(r"(?:.*\s)?#\s*\d+(?:\.\d+)?|booktrack edition|(?:un)?abridged|"
                             r"(?:19|20)\d\d|\d+\s*k(?:bps)?|m4b|soulseek|golden", text, re.I)):
            break
        title = title[:match.start()].strip()
    return component(title, "Untitled")


def destination(book, directory=None, metadata=None):
    """An explicit --output is an exact directory override."""
    author = book.author
    if metadata and (not author or book.inferred):
        author = metadata.get("author") or author
    folder = (Path(directory).expanduser() if directory is not None else
              root() / author_name(author))
    return folder / (title_name(book) + ".m4b")


def originals(path):
    if path.parent.parent == root():
        return root().parent / "M4B Originals" / path.parent.name
    return path.parent / "M4B Originals"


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


def hide_extension(path):
    """Set the per-file Finder flag. Preserve the real extension and other flags."""
    import ctypes as c
    import os
    import sys
    if sys.platform != "darwin" or not preferences.settings()["hide"] or path.is_symlink():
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
            set_value = cf.CFURLSetResourcePropertyForKey
            set_value.argtypes = [ptr, ptr, ptr, ptr]
            set_value.restype = c.c_bool
            return set_value(url, ptr.in_dll(cf, "kCFURLHasHiddenExtensionKey"),
                             ptr.in_dll(cf, "kCFBooleanTrue"), None)
        finally:
            cf.CFRelease(ptr(url))
    except (OSError, AttributeError, ValueError):
        return False
