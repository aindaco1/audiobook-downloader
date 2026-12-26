"""Optional Audiobookshelf comparison. Writes require a selected, unchanged diff."""
import hashlib
import json
import math
import re
import unicodedata
from urllib.parse import urlsplit

from mutagen import MutagenError
from mutagen.mp4 import MP4
import requests

import book_metadata as meta
import chapters
import library
from net import Problem
import preferences
from select_books import norm

MATCH = "Audiobookshelf matches"
SERVICE = "Audiobook Downloader - Audiobookshelf"
UNAVAILABLE = "Audiobookshelf unavailable. Check the address, library ID and API key."


def enabled():
    return (preferences.HOME / "audiobookshelf.on").is_file()


def account(request=None):
    """Bind credentials to the configured endpoint in one Keychain item."""
    if request is None and not enabled():
        return None
    try:
        from keyring.backends.macOS import Keyring
        vault = Keyring()
        flag = preferences.HOME / "audiobookshelf.on"
        if request is None:
            return Server(**json.loads(vault.get_password(SERVICE, "library")))
        if request["command"] == "disconnect":
            if vault.get_password(SERVICE, "library") is not None:
                vault.delete_password(SERVICE, "library")
            flag.unlink(missing_ok=True)
            return
        data = {k: request[k].strip() for k in ("url", "libraryID", "password")}
        Server(**data).items()
        vault.set_password(SERVICE, "library", json.dumps(data))
        flag.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flag.touch(mode=0o600)
    except Problem:
        raise
    except Exception:
        raise Problem("Could not access the Audiobookshelf connection in Keychain.") from None


def differences(tags, report, media):
    """Only offer missing fields, obvious export errors and generic server indexes."""
    current = media["metadata"]
    values = {}
    title = meta.first(tags, "©nam")
    author = meta.first(tags, "©ART")
    sub = meta.first(tags, meta.FREE+"SUBTITLE")
    if not title or not author or norm(author) != norm(", ".join(a["name"] for a in current["authors"])):
        raise Problem("Check the author on Audiobookshelf.")
    if current.get("title") != title:
        if norm(current.get("title") or "") not in (norm(title), norm(title+" "+sub)):
            raise Problem("Check the title on Audiobookshelf.")
        values["title"] = title
    if (current.get("subtitle") or "") != sub:
        if meta.valid_subtitle(current.get("subtitle")):
            raise Problem("Conflicting subtitles. Review the edition on Audiobookshelf.")
        values["subtitle"] = sub or None
    series = current.get("series") or []
    if (len(series) == 1 and norm(series[0]["name"]) == norm(author)
            and not meta.first(tags, meta.FREE+"SERIES") and not series[0].get("sequence")):
        values["series"] = []
    description = current.get("description") or ""
    if not description and (line := meta.first(tags, "desc")) and meta.english_line(line):
        values["description"] = meta.clean_description(line)
    elif description != meta.clean_description(description):
        values["description"] = meta.clean_description(description)
    for field, key in (("publisher", "©pub"), ("publishedYear", "©day"), ("narrators", "©nrt")):
        value = meta.first(tags, key)
        if field == "narrators" and value and current.get(field) and norm(value) != norm(", ".join(current[field])):
            raise Problem("Conflicting narrators. Review the edition on Audiobookshelf.")
        if field == "publisher" and value and current.get(field) and norm(value) != norm(current[field]):
            raise Problem("Conflicting publishers. Review the edition on Audiobookshelf.")
        if value and not current.get(field):
            values[field] = value.split(", ") if field == "narrators" else value
    changes = {"metadata": values} if values else {}
    old, local = media.get("chapters", []), report["chapters"]
    if local and (len(old) != len(local) or any(
            a["title"] != b["title"] or abs(a["start"]-b["start"]) > .002 or abs(a["end"]-b["end"]) > .002
            for a, b in zip(old, local))):
        if (not all(chapters.generic(c["title"]) for c in old) or chapters.quality(report)
                or any("chapter" in w.lower() or "unmarked" in w.lower() for w in report["warnings"])):
            raise Problem("Review the differing chapter indexes on Audiobookshelf.")
        changes["chapters"] = [dict(c, id=i) for i, c in enumerate(local)]
    return changes


class Server:
    def __init__(self, url, libraryID, password):
        parsed = urlsplit(url)
        local = parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1", "localhost")
        if (not parsed.hostname or parsed.username is not None or parsed.query or parsed.fragment
                or not (local or parsed.scheme == "https") or not password
                or not re.fullmatch(r"[\w-]+", libraryID) or "\\" in url):
            raise Problem("Use an HTTPS server (or local loopback), library ID and API key.")
        self.base, self.library = url.rstrip("/") + "/api/", libraryID
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers["Authorization"] = "Bearer " + password
        self.index = None

    def call(self, route, method="GET", body=None):
        try:
            with self.session.request(method, self.base+route, json=body, timeout=(3, 12),
                                      allow_redirects=False) as result:
                if 200 <= result.status_code < 300:
                    return result.json() if method == "GET" else None
        except (ValueError, requests.RequestException, OSError):
            pass
        raise Problem(UNAVAILABLE)

    def items(self):
        if self.index is None:
            data = self.call(f"libraries/{self.library}/items?limit=0")
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise Problem(UNAVAILABLE)
            self.index = data["results"]
        return self.index

    def compare(self, path, report, tags, approved=None):
        def canonical(text):
            return unicodedata.normalize("NFC", text)
        relative = path.relative_to(library.root())
        candidates = {canonical(relative.as_posix()), canonical(relative.parent.as_posix())}
        matches = [i["id"] for i in self.items() if canonical(i["relPath"]) in candidates and not i.get("isMissing")]
        if len(matches) != 1 or not re.fullmatch(r"[\w-]+", matches[0]):
            raise Problem("No unique Audiobookshelf file. Rescan the server library.")
        route = "items/" + matches[0]
        item = self.call(route+"?expanded=1")
        media = item["media"]
        files = media["audioFiles"]
        if (item["id"] != matches[0] or item.get("libraryId") != self.library or canonical(item["relPath"]) not in candidates
                or item.get("isMissing") or item.get("mediaType") != "book" or len(files) != 1
                or canonical(files[0]["metadata"]["filename"]) != canonical(path.name)
                or files[0]["metadata"]["size"] != path.stat().st_size
                or not math.isclose(media["duration"], report["duration"], abs_tol=.1)):
            raise Problem("Audiobookshelf file differs. Rescan the server library.")
        changes = differences(tags, report, media)
        if not changes:
            return MATCH, None
        state = [self.base, self.library, item["id"], item.get("updatedAt"), media["metadata"],
                 media.get("chapters"), changes]
        token = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
        if approved:
            if approved != token:
                raise Problem("Server details changed. Scan again before syncing.")
            for key, data in changes.items():
                if key == "metadata":
                    self.call(route+"/media", "PATCH", {key: data})
                else:
                    self.call(route+"/chapters", "POST", {key: data})
            return self.compare(path, report, tags)
        fields = list(changes.get("metadata", {}))
        if "chapters" in changes:
            fields.append("chapters")
        return "Audiobookshelf differs · " + ", ".join(fields), token


def check(server, path, report, approved=None):
    try:
        server = server or account()
        return server.compare(path, report, MP4(path).tags or {}, approved)
    except Problem as error:
        return str(error), None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, MutagenError):
        return "Could not confirm the Audiobookshelf edition.", None
