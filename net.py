"""One small client. Only explicitly selected metadata may go into the cache."""
import hashlib
import preferences
import json
import os
import re
import tempfile
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests

ARCHIVE = "https://archive.org"
MAX_AUDIO_BYTES = 12_000_000_000
BAY = "https://audiobookbay.lu"
GOLDEN = "https://goldenaudiobooks.com"
MEDIA = "https://ipaudio.club"
DOMAIN = "165-227-9-167.nip.io"  # DROPLET_DOMAIN in iamgoingtoread.web.app
API = f"https://books.{DOMAIN}/api"
FILES = f"https://files.{DOMAIN}"
USER_AGENT = "M4BFinder/1.0 (personal audiobook search)"


class Problem(Exception):
    """A message safe to display, without request URLs or temporary keys."""


class Stalled(Problem):
    """No transfer progress. A different source can be tried safely."""


class Expired(Problem):
    pass


def retry_delay(header):
    try:
        if header.isdecimal():
            return max(1, int(header))
        return max(1, int(parsedate_to_datetime(header).timestamp() - time.time()) + 1)
    except (ValueError, TypeError, OverflowError):
        return 900


def archive_redirect(original, current, location):
    """Only the selected file may travel to an Archive storage mirror."""
    try:
        url = urljoin(current, location)
        target = urlsplit(url)
    except ValueError:
        raise Problem("Invalid Internet Archive redirect.") from None
    path = original.removeprefix(ARCHIVE + "/download/")
    if (target.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)*archive\.org", target.netloc)
            or target.query or target.fragment
            or not re.fullmatch(r"/(?:download|(?:[0-9]+/)?items)/" + re.escape(path), target.path)):
        raise Problem("Unexpected Internet Archive mirror or file.")
    return url


class Client:
    def __init__(self, cache=None):
        self.cache = Path(cache or preferences.CACHE)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.rules = None
        self.next_bay = 0
        self.blocked = {}
        self.unavailable = {}
        self.key = None
        self.media_range = self.workspace = None
        self.warnings = []
        self.skipped_audio = []
        self.peers = {}
        self.transfer_book = None
        self.notify = lambda line: None

    def store(self, path, data):
        self.cache.mkdir(mode=0o700, exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile("w", dir=self.cache, delete=False, encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False)
        os.replace(out.name, path)

    def pause(self, source, reason, seconds):
        notice = f"{reason} Retry in {seconds//60}:{seconds%60:02}."
        self.unavailable[source] = notice
        self.blocked[urlsplit(ARCHIVE if source == "archive" else BAY).netloc] = notice
        try:
            self.store(self.cache / f"{source}-retry.json", [time.time() + seconds, reason])
        except OSError:
            pass
        return notice

    def cooldown(self, source):
        try:
            until, reason = json.loads((self.cache / f"{source}-retry.json").read_text())
            remaining = int(until - time.time()) + 1
            if remaining > 0:
                return f"{reason} Retry in {remaining//60}:{remaining%60:02}."
        except (OSError, ValueError, TypeError, OverflowError):
            pass

    def cached(self, name, load, ttl=900, *, search_source=None):
        path = self.cache / (hashlib.sha256(name.encode()).hexdigest() + ".json")
        try:
            if time.time() - path.stat().st_mtime < ttl:
                return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            value = load()
        except Problem as exc:
            # A stale listing can still be shown when its provider goes offline.
            if search_source:
                self.unavailable[search_source] = str(exc)
            # Previously parsed public listings remain useful during an outage.
            if name.startswith(("search-v1-", "book-v3-", "shelf-v4")):
                if not path.exists():
                    legacy = name.replace("book-v3-", "book-v2-").replace("shelf-v4", "shelf-v3")
                    path = self.cache / (hashlib.sha256(legacy.encode()).hexdigest() + ".json")
                try:
                    date = path.stat().st_mtime
                    if time.time() - date < 30 * 86400:
                        old = json.loads(path.read_text(encoding="utf-8"))
                        source = "Shelf" if name.startswith("shelf-") else "AudioBook Bay"
                        notice = f"{source}: {exc} Using cached listings from {time.strftime('%Y-%m-%d', time.localtime(date))}."
                        if notice not in self.warnings:
                            self.warnings.append(notice)
                        return old
                except (OSError, ValueError):
                    pass
            raise
        try:
            self.store(path, value)
        except OSError:
            self.warnings.append("Cache unavailable. Continuing without it.")
        return value

    def request(self, url, method="GET", *, prefix=0):
        archive = url.startswith((ARCHIVE + "/advancedsearch.php?", ARCHIVE + "/metadata/", ARCHIVE + "/download/"))
        if not archive and not url.startswith((BAY + "/", API + "/", FILES + "/", GOLDEN + "/", MEDIA + "/")):
            raise Problem("Unexpected source host.")
        host = urlsplit(url).netloc
        if host in self.blocked:
            raise Problem(self.blocked[host])
        if url.startswith((GOLDEN + "/", MEDIA + "/")) and not url.endswith("/robots.txt"):
            origin = "https://" + host
            rules = RobotFileParser()
            rules.parse(self.cached(origin + "/robots", lambda: self.read(origin + "/robots.txt").splitlines(), 86400))
            if not rules.can_fetch(USER_AGENT, url):
                raise Problem("Path excluded by the site's crawl rules.")
        source = "archive" if archive else "bay" if url.startswith(BAY + "/") else None
        if source:
            wait = self.cooldown(source)
            if wait:
                raise Problem(wait)
        if source == "bay":
            if url != BAY + "/robots.txt":
                if self.rules is None:
                    lines = self.cached("bay-robots", self.robots)
                    self.rules = RobotFileParser()
                    self.rules.parse(lines)
                if not self.rules.can_fetch(USER_AGENT, url):
                    raise Problem("Path excluded by the site's crawl rules.")
            time.sleep(max(0, self.next_bay - time.monotonic()))
            self.next_bay = time.monotonic() + 2.0
        media = url.startswith((FILES + "/", MEDIA + "/", ARCHIVE + "/download/"))
        headers = {"Accept-Encoding": "identity"} if media else {}
        if prefix:
            headers.update({"Range": f"bytes=0-{prefix - 1}", "Accept-Encoding": "identity"})
        elif media and self.media_range:
            offset, validator = self.media_range
            headers.update({"Range": f"bytes={offset}-", "If-Range": validator})
        timeout = (4, 12) if url.startswith((BAY + "/", GOLDEN + "/")) else (6, 25)
        if (prefix or method == "HEAD") and url.startswith((MEDIA + "/", GOLDEN + "/")):
            timeout = (3, 4)
        try:
            target = url
            for hop in range(4):
                response = self.session.request(method, target, timeout=timeout, stream=True,
                                                allow_redirects=False, headers=headers)
                if not (archive and media and response.is_redirect):
                    break
                response.close()
                if hop == 3:
                    raise Problem("Too many Internet Archive redirects.")
                target = archive_redirect(url, target, response.headers["Location"])
        except requests.RequestException as exc:
            if source == "bay" and isinstance(exc, (requests.Timeout, requests.ConnectionError)):
                reason = "Connection timed out." if isinstance(exc, requests.Timeout) else "Connection unavailable."
                self.pause("bay", reason, 120)
            else:
                self.blocked[host] = f"Connection to {host} failed or timed out. Retry later."
            raise Stalled(self.blocked[host]) from None
        code = response.status_code
        if code == 200 or (code == 206 and "Range" in headers):
            return response
        response.close()
        if source and code in (429, 502, 503, 504):
            reason = "Rate limited (HTTP 429)." if code == 429 else f"Unavailable (HTTP {code})."
            raise Problem(self.pause(source, reason, retry_delay(response.headers.get("Retry-After", ""))))
        if code in (502, 503, 504):
            raise Stalled(f"{host} unavailable (HTTP {code}).")
        if code == 429:
            self.blocked[host] = f"{host} is rate limiting requests. Retry later."
            raise Stalled(f"{host} is rate limiting requests. Retry later.")
        if code in (401, 403) and url.startswith(FILES + "/"):
            raise Expired("Temporary link rejected.")
        raise Problem(f"{host} returned HTTP {code}.")

    def read(self, url, *, as_json=False):
        with self.request(url) as response:
            try:
                if as_json:
                    data = response.json()
                    if not isinstance(data, dict):
                        raise Problem("Unexpected JSON response.")
                    return data
                return response.content.decode("utf-8", "replace")
            except (ValueError, requests.RequestException):
                raise Problem("Could not read source response.") from None

    def robots(self):
        return self.read(BAY + "/robots.txt").splitlines()


def checked_audio(response, book, part):
    media = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
    length = response.headers.get("Content-Length", "")
    allowed = ("audio/mpeg", "audio/mp3") if part else ("audio/x-m4b", "audio/m4b", "audio/mp4", "audio/x-m4a")
    if media not in allowed + ("application/octet-stream",):
        response.close()
        raise Problem("The provider did not return an audio file.")
    if (not length.isascii() or not length.isdigit() or len(length) > 11
            or not 0 < int(length) <= MAX_AUDIO_BYTES or (book.size and book.size != int(length) and getattr(response, "status_code", 200) != 206)):
        response.close()
        raise Problem("The file size is unavailable or does not match the listing.")
    return response
