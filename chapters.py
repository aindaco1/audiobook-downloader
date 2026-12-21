"""Fill generic story and chapter labels only with recording-specific evidence."""
import hashlib
import re

import requests

from select_books import CATALOG, author_matches, norm

GENERIC = re.compile(r"(?:(?:chapter|cap[ií]tulo|track|pista|section|story|tale|cuento|relato|part|parte)\s*[.#:-]?\s*)?\d+\.?$", re.I)


def generic(title):
    return not title.strip() or bool(GENERIC.fullmatch(title.strip()))


ID_FIELDS = ("asin", "CDEK", "----:com.apple.iTunes:ASIN", "----:com.pilabor.tone:AUDIBLE_ASIN")


def identifier(tags):
    values = set()
    for key in ID_FIELDS:
        for value in tags.get(key, []):
            if isinstance(value, bytes):
                value = value.decode("ascii", "replace")
            text = str(value).strip().upper()
            if re.fullmatch(r"[A-Z0-9]{10}", text):
                values.add(text)
    return values.pop() if len(values) == 1 else None


def timeline(report):
    marks = [round(c["start"] * 1000) for c in report["chapters"]]
    marks.append(round(report["duration"] * 1000))
    return hashlib.sha256(",".join(map(str, marks)).encode()).hexdigest()


def fill(local, labels):
    # Preserve hand-edited names. A generic marker alone is never proof of a story.
    if not 2 <= len(local) == len(labels) <= 255:
        return
    current = [c["title"] for c in local]
    result = [new if generic(old) else old for old, new in zip(current, labels)]
    if result != current and any(not generic(new) and old != new for old, new in zip(current, result)):
        return {"titles": result}


def recorded(report, recipes, fingerprint):
    """A retagged file can keep the same audio and exact chapter boundaries."""
    marks = report["chapters"]
    if not any(generic(c["title"]) for c in marks):
        return
    key = timeline(report)
    for recipe in recipes:
        if (recipe.get("timeline_sha256") == key and recipe.get("packet_sha256")
                and recipe["packet_sha256"] == fingerprint()):
            return fill(marks, recipe["chapters"]["titles"])


def match(asin, report, data):
    """Use the recording's actual chapter boundaries, including split stories."""
    local = report["chapters"]
    if not asin or not isinstance(data, dict) or data.get("asin") != asin or data.get("isAccurate") is not True:
        return
    remote = data.get("chapters")
    if not isinstance(remote, list) or not 2 <= len(remote) <= len(local) <= 255:
        return
    runtime = data.get("runtimeLengthMs")
    if type(runtime) is not int or abs(runtime - report["duration"] * 1000) > 1000:
        return
    titles = []
    for row in remote:
        if not isinstance(row, dict):
            return
        start, length, title = (row.get(k) for k in ("startOffsetMs", "lengthMs", "title"))
        if type(start) is not int or type(length) is not int or start < 0 or length <= 0:
            return
        if not isinstance(title, str) or not title.strip() or not title.isprintable():
            return
        first = len(titles)
        if first >= len(local) or abs(start - local[first]["start"] * 1000) > 500:
            return
        # A published heading can span several consecutive listening points.
        last = first
        while local[last]["end"] * 1000 < start + length - 500:
            last += 1
            if last == len(local) or abs(local[last]["start"] - local[last-1]["end"]) > .001:
                return
        if abs(start + length - local[last]["end"] * 1000) > 500:
            return
        if last > first and generic(title):
            return
        for i in range(first, last+1):
            label = title.strip() + (f" · {i-first+1}" if last > first else "")
            if len(label.encode()) > 255:
                return
            titles.append(label)
    plan = fill(local, titles)
    if plan:
        return dict(plan, asin=asin)


def edition(tags, report):
    embedded = identifier(tags)
    if embedded or any(tags.get(k) for k in ID_FIELDS):
        return embedded
    # A recording without an ID still needs an exact author and title and a
    # complete timing match. Never send title, author or local paths.
    metadata = report.get("metadata", {})
    for ref in CATALOG["chapter_editions"]:
        if (norm(metadata.get("title")) == norm(ref["title"])
                and author_matches(metadata.get("author") or "", ref["author"])):
            return ref["asin"]


def suggest(tags, report):
    asin = edition(tags, report)
    if not asin or not any(generic(c["title"]) for c in report["chapters"]):
        return None
    try:
        # Only the public edition identifier leaves this machine.
        with requests.get(f"https://api.audnex.us/books/{asin}/chapters", timeout=(4, 8),
                          allow_redirects=False) as response:
            if response.status_code == 200:
                return match(asin, report, response.json())
    except (requests.RequestException, ValueError):
        pass  # Missing or unavailable chapter metadata never blocks a local repair.
    return None
