"""Actions shared by the terminal and the Mac window."""
import importlib.util

import audio
import bay
import library as storage
import peer
import preferences
import repair
import shelf
import soulseek
from speech_check import BUNDLED, WEIGHTS
from select_books import Book, SAVED


def route(b):
    if audio.destination(b).is_file():
        return "Saved"
    if b.parts:
        return "Join"
    if b.soul:
        return "Soulseek"
    if b.shelf or b.direct:
        return "Direct"
    if b.magnet and len(b.files) <= 1:
        return peer.state(b.release, storage.staging())
    return "Link"


def shortlist():
    books, _ = bay.saved("", "")
    books.extend(Book(**row) for row in SAVED["shelf"])
    return sorted((b for b in books if len(b.files) == 1), key=lambda b: (b.collection, b.title))


def link(client, b):
    if b.soul:
        url = soulseek.link(b)
    elif b.golden:
        url = b.direct or b.golden
    elif b.parts:
        url = b.pages[0]
    elif b.shelf:
        with shelf.open_file(client, b, "HEAD") as response:
            url = response.url
    else:
        url = b.magnet or next(iter(b.pages), "")
    return url


def fix(path, progress, source=None, *, expected_sha256=None, maintenance=False):
    listen = not BUNDLED and WEIGHTS.is_file() and importlib.util.find_spec("whisper") is not None
    prefs = preferences.settings()
    return repair.run(path, listen=listen, names=prefs["names"], artwork=prefs["artwork"],
                      lookup=True, source=source, progress=progress, expected_sha256=expected_sha256,
                      maintenance=maintenance)
