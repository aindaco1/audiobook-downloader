"""Small parallel provider checks. Never send personal titles or share during a test login."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import socket
import time

import requests

import covers
from net import API, ARCHIVE, BAY, GOLDEN, USER_AGENT, Client, Problem, Stalled
import soulseek

SITES = {
    "I Am Going To Read": ("shelf", API + "/library"),
    "AudioBook Bay": ("bay", BAY + "/robots.txt"),
    "Golden Audiobooks": ("golden", GOLDEN + "/robots.txt"),
    "Internet Archive": ("archive", ARCHIVE + "/robots.txt"),
    "Soulseek": ("soulseek", None),
    "Audnexus": (None, "https://api.audnex.us/robots.txt"),
    "Open Library": (None, "https://openlibrary.org/robots.txt"),
    "Audible metadata": (None, covers.AUDIBLE_CATALOGS),
}
SOURCES = {source: name for name, (source, _) in SITES.items() if source}
AUTOMATIC = SOURCES.keys() - {"archive"}


def check_http(url, *, catalog=False):
    options = dict(headers={"User-Agent": USER_AGENT})
    if catalog:
        # Audible can deny robots.txt while the catalog used for covers works.
        options.update(headers=covers.HEADERS, allow_redirects=False,
                       params=covers.catalog_params("Pride and Prejudice", "Jane Austen", limit=1))
    try:
        with requests.get(url, stream=True, timeout=(4, 5), **options) as response:
            status = response.status_code
            if status == 429:
                return "Rate limited", "HTTP 429"
            if status in (401, 403, 451):
                return "Access restricted", f"HTTP {status}"
            if catalog:
                if status != 200:
                    return "Unavailable", f"HTTP {status}"
                try:
                    data = json.loads(covers.read_limited(response, 256 * 1024))
                except (ValueError, RecursionError):
                    return "Unavailable", "Invalid catalog response"
                products = data.get("products") if isinstance(data, dict) else None
                if (isinstance(products, list) and products and isinstance(products[0], dict)
                        and products[0].get("asin") and products[0].get("title")):
                    return "Reachable", "catalog returned metadata"
                return "Unavailable", "No catalog metadata"
            if status >= 500 or (status >= 400 and not url.endswith("/robots.txt")):
                return "Unavailable", f"HTTP {status}"
            return "Reachable", f"HTTP {status}"
    except (TimeoutError, requests.Timeout):
        return "Timed out", ""
    except requests.exceptions.SSLError:
        return "TLS error", ""
    except (OSError, requests.RequestException):
        return "Unreachable", ""


def probe(name, *, search_only=False):
    start = time.monotonic()
    source, url = SITES[name]

    def result(state, note=""):
        return dict(name=name, source=source, state=state, detail=note, ms=round(1000 * (time.monotonic() - start)))

    try:
        if name == "Audible metadata":
            for region, catalog in url.items():
                state, note = check_http(catalog, catalog=True)
                if state in ("Reachable", "Rate limited"):
                    break
            return result(state, f"{region} {note}".strip())
        if source == "soulseek":
            if not soulseek.ENABLED.is_file():
                return result("Off", "Enable in Settings")
            if search_only:
                # Opening Search must not sign in or compete with the app's session.
                from aioslsk.settings import ServerSettings
                server = ServerSettings()
                with socket.create_connection((server.hostname, server.port), timeout=4):
                    return result("Reachable", "Server reachable. Login not tested.")
            async def verify():
                async with soulseek.session(probe=True):
                    return result("Reachable", "Login and reply verified · test session closed")
            try:
                return asyncio.run(verify())
            except soulseek.Busy:
                label, files = asyncio.run(soulseek.session_info(verify=True))
                if files is not None:
                    return result("Reachable", f"{label} · server reports {files} shared files")
                return result("In use", label)
            except Stalled as exc:
                return result("Stalled", str(exc))
            except Problem as exc:
                return result("Unavailable", str(exc))
        if source in ("bay", "archive"):
            wait = Client().cooldown(source)
            if wait:
                return result("Waiting", wait)
        return result(*check_http(url))
    except TimeoutError:
        return result("Timed out")
    except OSError:
        return result("Unreachable")


def check(*, search_only=False):
    names = SOURCES.values() if search_only else SITES
    with ThreadPoolExecutor(len(names)) as workers:
        return list(workers.map(lambda name: probe(name, search_only=search_only), names))


def describe(row):
    return " · ".join(filter(None, [row["name"], row["state"], row["detail"],
                                   f'{row["ms"]} ms' if row["ms"] else ""]))
