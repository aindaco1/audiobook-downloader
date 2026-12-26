"""Compare and recheck a safe diff before a selected or opted-in server update."""
import hashlib
import json
import math
from pathlib import Path
import re
import time
import uuid
from urllib.parse import urlsplit

from mutagen import MutagenError
from mutagen.mp4 import MP4
import requests

import audio
import book_metadata as meta
import chapters
import library
from net import Problem
import preferences
import repair
from select_books import canonical_author, nfc, norm, without_edition_label

MATCH = "Audiobookshelf matches"
SERVICE = "Audiobook Downloader - Audiobookshelf"
UNAVAILABLE = "Audiobookshelf unavailable. Check the address, library ID and API key."
NOT_INDEXED = "No unique Audiobookshelf file. Rescan the server library."
STALE = "Audiobookshelf file differs. Rescan the server library."
QUEUED = "Queued for automatic sync"


def enabled():
    return (preferences.HOME / "audiobookshelf.on").is_file()


def automatic():
    # Older connections have an empty flag and remain comparison-only.
    value = preferences.read(preferences.HOME / "audiobookshelf.on", None)
    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value) else None


def pending():
    return preferences.HOME / "Shelf Sync"


def configure(auto):
    if not enabled() or type(auto) is not bool:
        raise Problem("Connect to Audiobookshelf before changing automatic sync.")
    if auto == bool(automatic()):
        return
    # Rotate the consent ID so outstanding work cannot move to another server.
    preferences.save_json(preferences.HOME / "audiobookshelf.on", uuid.uuid4().hex if auto else None)
    if not auto:
        for entry in pending().glob("*.json"):
            entry.unlink(missing_ok=True)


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
            if enabled():
                configure(False)
            if vault.get_password(SERVICE, "library") is not None:
                vault.delete_password(SERVICE, "library")
            flag.unlink(missing_ok=True)
            return
        data = {k: request[k].strip() for k in ("url", "libraryID", "password")}
        Server(**data).items()
        if enabled():
            configure(False)
        vault.set_password(SERVICE, "library", json.dumps(data))
        flag.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flag.touch(mode=0o600)
        if request.get("automatic") is True:
            configure(True)
    except Problem:
        raise
    except Exception:
        raise Problem("Could not access the Audiobookshelf connection in Keychain.") from None


def missing_suffix(tags, current, author):
    """Only restore a dropped suffix for one writer on the same identified recording."""
    authors = current["authors"]
    asin = chapters.identifier(tags)
    reader = meta.first(tags, "©nrt")
    return (len(authors) == len(tags["©ART"]) == 1 and asin and asin == current.get("asin")
            and meta.first(tags, "©nam") == current.get("title")
            and norm(reader) not in ("", "various")
            and norm(reader) == norm(", ".join(current.get("narrators") or []))
            and re.fullmatch(r"[\w.’' -]+,? (?:Jr|Sr)\.?", author, re.I)
            and norm(author).rsplit(" ", 1)[0] == norm(authors[0]["name"])
            and not norm(authors[0]["name"]).endswith((" jr", " sr")))


def padded_chapters(tags, report, old, rate):
    """Recognize the raw AAC index only when every named boundary is accounted for."""
    local = report["chapters"]
    gapless = audio.gapless_samples(meta.first(tags, meta.FREE+"iTunSMPB"))
    if not rate or not gapless or not old or len(old) != len(local):
        return False
    delay, _, samples = gapless
    if (local[0]["start"] != 0 or local[-1]["end"] != report["duration"]
            or round(report["duration"] * rate) != samples
            or not audio.padded_clock(gapless, rate, old[0]["start"], old[-1]["start"], old[-1]["end"])):
        return False
    return all(a["title"] == b["title"] and round((a["start"] - b["start"]) * rate) == delay
               and (i == len(old)-1 or round((a["end"] - b["end"]) * rate) == delay)
               for i, (a, b) in enumerate(zip(old, local)))


def differences(tags, report, media, rate=0):
    """Only offer missing fields, proven export errors and generic server indexes."""
    current = media["metadata"]
    values = {}
    title = meta.first(tags, "©nam")
    author = meta.first(tags, "©ART")
    sub = meta.first(tags, meta.FREE+"SUBTITLE")
    if not title or not author:
        raise Problem("Check the author on Audiobookshelf.")
    byline = ", ".join(a["name"] for a in current["authors"])
    single = len(current["authors"]) == len(tags["©ART"]) == 1
    # The watcher may have indexed the original before repair. Only move
    # toward the composed spelling, never infer a missing accent from search.
    different = norm(author) != norm(byline)
    if different and not (single and canonical_author(byline) == author) and not missing_suffix(tags, current, author):
        raise Problem("Check the author on Audiobookshelf.")
    if different or (single and byline != author and nfc(byline) == author):
        values["authors"] = [dict(name=author)]
    if current.get("title") != title:
        if norm(without_edition_label(current.get("title") or "")) not in (norm(title), norm(title+" "+sub)):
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
    genres = meta.subjects(tags.get("©gen", []))
    if genres and not meta.subjects(current.get("genres") or []):
        values["genres"] = genres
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
        if (not (all(chapters.generic(c["title"]) for c in old) or padded_chapters(tags, report, old, rate))
                or chapters.quality(report)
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

    def compare(self, path, report, book, approved=None, current=None):
        relative = Path(nfc(path.relative_to(library.root()).as_posix()))
        def same_path(item):
            name = nfc(item["relPath"])
            if name in (relative.as_posix(), relative.parent.as_posix()):
                return True
            # Each author can be a separate source folder within the same library.
            # In that layout relPath loses the author. Require the full suffix too.
            return (item.get("isFile") is True and name == relative.name
                    and nfc(item.get("path", "")).endswith("/" + relative.as_posix()))
        matches = [i["id"] for i in self.items() if not i.get("isMissing") and same_path(i)]
        if len(matches) != 1 or not re.fullmatch(r"[\w-]+", matches[0]):
            raise Problem(NOT_INDEXED)
        route = "items/" + matches[0]
        item = self.call(route+"?expanded=1")
        media = item["media"]
        files = media["audioFiles"]
        if (item["id"] != matches[0] or item.get("libraryId") != self.library or not same_path(item)
                or item.get("isMissing") or item.get("isInvalid") or item.get("mediaType") != "book" or len(files) != 1
                or nfc(files[0]["metadata"]["filename"]) != nfc(path.name)
                or files[0]["metadata"]["size"] != path.stat().st_size
                or not math.isclose(media["duration"], report["duration"], abs_tol=.1)):
            raise Problem(STALE)
        rate = book.info.sample_rate if book.info.codec.startswith("mp4a.40.") else 0
        changes = differences(book.tags or {}, report, media, rate)
        if "authors" in changes.get("metadata", {}):
            # Audiobookshelf may remove the original author when the last book moves.
            author, = media["metadata"]["authors"]
            if not re.fullmatch(r"[\w-]+", author["id"]):
                raise Problem("Check the author on Audiobookshelf.")
            profile = self.call("authors/" + author["id"])
            if (profile["id"] != author["id"] or profile["libraryId"] != self.library
                    or profile["name"] != author["name"] or any(profile[k] for k in ("asin", "description", "imagePath"))):
                raise Problem("Review the existing author profile on Audiobookshelf.")
        if not changes:
            return MATCH, None
        state = [self.base, self.library, item["id"], item.get("updatedAt"), files[0]["metadata"], media["metadata"],
                 media.get("chapters"), changes]
        token = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
        if approved:
            if approved != token:
                raise Problem("Server details changed. Scan again before syncing.")
            for key, data in changes.items():
                if current and not current():
                    raise Problem("File or connection changed. Scan again before syncing.")
                if key == "metadata":
                    self.call(route+"/media", "PATCH", {key: data})
                else:
                    self.call(route+"/chapters", "POST", {key: data})
            return self.compare(path, report, book)
        fields = list(changes.get("metadata", {}))
        if "chapters" in changes:
            fields.append("chapters")
        return "Audiobookshelf differs · " + ", ".join(fields), token


def check(server, path, report, approved=None, current=None):
    try:
        server = server or account()
        return server.compare(path, report, MP4(path), approved, current)
    except Problem as error:
        return str(error), None
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, OSError, MutagenError):
        return "Could not confirm the Audiobookshelf edition.", None


def enqueue(path, report, digest=None):
    """Only verified saves reach this point. A server outage must not fail the save."""
    try:
        consent = automatic()
        if not consent or path.is_symlink() or not path.resolve().is_relative_to(library.root().resolve()):
            return
        stamp = library.media_stamp(path)
        digest = digest or repair.file_hash(path)
        if stamp != library.media_stamp(path):
            raise Problem("File changed before sync. Scan the library.")
        key = hashlib.sha256((str(path) + digest).encode()).hexdigest()
        summary = {k: report[k] for k in ("chapters", "duration", "warnings")}
        preferences.save_json(pending() / (key + ".json"), dict(
            path=str(path), stamp=stamp, digest=digest, report=summary, consent=consent, created=time.time()))
        return QUEUED
    except (OSError, Problem, ValueError, KeyError):
        return "Could not queue Audiobookshelf sync. Scan the library."


def flush():
    """Retry delayed indexing across app launches. Never write from a scan or a stale selection."""
    consent = automatic()
    if not consent:
        return {}
    synced = review = waiting = 0
    server = account()
    if not server:
        return {}
    server.items()
    for entry in sorted(pending().glob("*.json")):
        try:
            job = preferences.read(entry, {})
            path = Path(job["path"])
            def current():
                return (job["consent"] == consent == automatic() and not path.is_symlink()
                        and path.resolve().is_relative_to(library.root().resolve())
                        and list(library.media_stamp(path)) == job["stamp"])

            if not current():
                raise Problem("File or connection changed.")
            status, token = check(server, path, job["report"])
            if token:
                if repair.file_hash(path) != job["digest"] or not current():
                    raise Problem("File changed.")
                # Only write the diff reconstructed from the verified file itself.
                status, _ = check(server, path, audio.inspect(path), token, current)
            if status == MATCH:
                synced += 1
            elif status in (NOT_INDEXED, STALE, UNAVAILABLE) and time.time() - job["created"] < 86400:
                waiting += 1
                continue
            else:
                review += 1
        except (Problem, KeyError, TypeError, ValueError, IndexError, MutagenError):
            review += 1
        except OSError:
            waiting += 1
            continue
        entry.unlink(missing_ok=True)
    return dict(shelfSummary=f"{synced} in sync · {waiting} waiting · {review} to review in Scan & Repair")
