"""Small parallel reachability checks, independent of search and account login."""
from concurrent.futures import ThreadPoolExecutor
import socket
import time

import requests

from net import API, BAY, GOLDEN, USER_AGENT, Client
import soulseek

SITES = {
    "I Am Going To Read": API + "/library",
    "AudioBook Bay": BAY + "/robots.txt",
    "Golden Audiobooks": GOLDEN + "/robots.txt",
    "Soulseek": None,
    "Audnexus": "https://api.audnex.us/robots.txt",
    "Open Library": "https://openlibrary.org/robots.txt",
    "Audible metadata": "https://api.audible.com/robots.txt",
}


def probe(name):
    start = time.monotonic()
    url = SITES[name]

    def result(state, note=""):
        return dict(name=name, state=state, detail=note, ms=round(1000 * (time.monotonic() - start)))

    try:
        if not url:
            if not soulseek.ENABLED.is_file():
                return result("Off", "Enable in Settings")
            with socket.create_connection(("server.slsknet.org", 2416), timeout=5):
                return result("Reachable", "Login and peers not checked")
        if url.startswith(BAY):
            wait = Client().bay_wait()
            if wait:
                return result("Waiting", wait)
        with requests.get(url, headers={"User-Agent": USER_AGENT}, stream=True, timeout=(4, 5)) as response:
            status = response.status_code
            if status == 429:
                return result("Rate limited", "HTTP 429")
            if status in (401, 403, 451):
                return result("Access restricted", f"HTTP {status}")
            if status >= 500 or (status >= 400 and not url.endswith("/robots.txt")):
                return result("Unavailable", f"HTTP {status}")
            return result("Reachable", f"HTTP {status}")
    except (TimeoutError, requests.Timeout):
        return result("Timed out")
    except requests.exceptions.SSLError:
        return result("TLS error")
    except (OSError, requests.RequestException):
        return result("Unreachable")


def check():
    with ThreadPoolExecutor(len(SITES)) as workers:
        return list(workers.map(probe, SITES))


def describe(row):
    return " · ".join(filter(None, [row["name"], row["state"], row["detail"],
                                   f'{row["ms"]} ms' if row["ms"] else ""]))
