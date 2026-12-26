"""One settings file for the Mac app, terminal and CLI."""
import json
import os
import tempfile
from pathlib import Path

HOME = Path(os.environ.get("M4B_HOME", Path.home() / "Library/Application Support/Audiobook Downloader"))
CACHE = Path(os.environ.get("M4B_CACHE", HOME / "Cache"))
DEFAULT = Path.home() / "Desktop/Audiobooks"


def read(path, default):
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError, PermissionError):
        return default


def save_json(path, value):
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    output = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False)
    try:
        with output:
            json.dump(value, output, allow_nan=False)
        os.replace(output.name, path)
    finally:
        Path(output.name).unlink(missing_ok=True)


def settings():
    defaults = dict(download=str(DEFAULT), share=str(DEFAULT), originals="", sharing=True, auto=True,
                    artwork=True, names=True, repair=True, expanded=False, hide=True, retryOnNetworkChange=True,
                    stayConnected=False, trashOriginals=True, trimSilence=True, wishlistAutoCheck=False)
    path = HOME / "settings.json"
    data = read(path, {})
    if not isinstance(data, dict):
        data = {}
    for key, default in defaults.items():
        value = data.get(key)
        if type(value) is type(default) and (type(value) is bool or Path(value).is_absolute()):
            defaults[key] = value
        elif key == "sharing" and path.exists():
            # A partial or corrupt file must never opt someone back into sharing.
            defaults[key] = False
    if data.get("share") != defaults["share"] and path.exists():
        defaults["sharing"] = False
    if path.exists() and (not data or type(data.get("trashOriginals", True)) is not bool):
        defaults["trashOriginals"] = False
    limit = data.get("concurrentDownloads")
    defaults["concurrentDownloads"] = min(8, max(1, limit)) if type(limit) is int else 3
    hours = data.get("wishlistIntervalHours")
    defaults["wishlistIntervalHours"] = hours if type(hours) is int and 0 < hours < 2**63 else 12
    due = data.get("wishlistNextCheck")
    if type(due) in (int, float) and 0 < due < 253402300800:
        defaults["wishlistNextCheck"] = due
    return defaults
