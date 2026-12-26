"""Fill generic story and chapter labels only with recording-specific evidence."""
import hashlib
import re
import subprocess

import requests

from select_books import CATALOG, author_matches, norm

GENERIC = re.compile(r"(?:(?:chapter|cap[ií]tulo|track|pista|section|story|tale|cuento|relato|part|parte)\s*[.#:-]?\s*)?\d+\.?$", re.I)


TRACK = re.compile(r"(?:(?:.+?\s*[-–—:]\s*)?(?:track|pista|file)\s*[.#:-]?\s*)?0*\d{1,3}\.?", re.I)
FRAGMENT = re.compile(r"(?:(.+?)\s+[-–—:]\s+)?fragmento?\s*[.#:-]?\s*0*([1-9]\d{0,2})\.?", re.I)
PART = re.compile(r"(?:part|parte)\s+0*\d{1,3}", re.I)
NUMBERED = re.compile(r"^(chapter|cap[ií]tulo)\s*[.#:-]?\s*0*([1-9]\d*)\b", re.I)
TIMED_TRACK = re.compile(r"(?:chapter|cap[ií]tulo)\s+0*1\s+[-–—]\s+\d{1,3}:[0-5]\d:[0-5]\d", re.I)


def generic(title):
    title = title.strip()
    return not title or bool(GENERIC.fullmatch(title) or TRACK.fullmatch(title) or TIMED_TRACK.fullmatch(title))


def track_list(markers):
    """Only plain numbered source tracks can give way to a different timeline."""
    if markers and all(PART.fullmatch(c.get("title", "").strip()) for c in markers):
        return True
    for marker in markers:
        title = marker.get("title")
        if title is None or title.strip() and not TRACK.fullmatch(title.strip()):
            return False
    return True


def missing(report):
    """A single filename is a conversion artifact, not an authored heading."""
    markers = report["chapters"]
    if not markers:
        return True
    if len(markers) != 1 or "title" not in markers[0]:
        return False
    title = markers[0]["title"].strip()
    return track_list(markers) or bool(TIMED_TRACK.fullmatch(title) or re.fullmatch(
        r"(?:chapter|cap[ií]tulo)\s+0*1|.+\.(mp3|m4[ab]|aac|wav|flac|ogg|opus)", title, re.I))


def quality(report):
    """Triage only. A suspicious layout is never evidence for a new start."""
    marks = report["chapters"]
    if missing(report):
        return "Missing chapter headings"
    if not all(generic(c.get("title", "")) for c in marks):
        return ""
    if track_list(marks):
        return "Source track boundaries"
    if not all(NUMBERED.fullmatch(c["title"].strip()) for c in marks):
        return ""
    duration = report["duration"]
    spans = [b["start"] - a["start"] for a, b in zip(marks, marks[1:])]
    if duration >= 3600 and duration / len(marks) >= 1800:
        return "Unusually long numbered chapters"
    if len(marks) >= 80 and duration / len(marks) <= 180:
        return "Many short numbered chapters"
    if len(spans) >= 4 and duration >= 1800:
        typical = sorted(spans)[len(spans)//2]
        if sum(abs(s-typical) <= max(1, typical*.025) for s in spans) >= .8*len(spans):
            return "Regularly spaced track boundaries"
    return ""


def standardize(markers):
    """Preserve authored subtitles, credits, part labels and story names."""
    only_tracks = track_list(markers)
    fragments = [FRAGMENT.fullmatch(c["title"].strip()) for c in markers]
    # Strip a repeated book title only if it is common to the entire list.
    shared = len(fragments) > 1 and all(fragments) and len({m[1] for m in fragments}) == 1
    labels = []
    number = 0
    for marker, fragment in zip(markers, fragments):
        old = marker["title"]
        title = old.strip()
        match = NUMBERED.match(title)
        if fragment and (not fragment[1] or shared):
            number = int(fragment[2])
            title = f"Chapter {number}"
        elif match:
            number = int(match[2])
            name = "Chapter" if match[1].lower() == "chapter" else "Capítulo"
            title = f"{name} {number}" + title[match.end():]
        elif only_tracks or not title or TRACK.fullmatch(title):
            number += 1
            title = f"Chapter {number}"
        else:
            title = old
        labels.append(title)
    return labels


def normalize(markers):
    labels = standardize(markers)
    if labels != [c["title"] for c in markers]:
        for marker, label in zip(markers, labels):
            marker["title"] = label
        return labels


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


def subtitle(old, new):
    """Keep the recording's chapter number when the table supplies just a name."""
    if not generic(old):
        return old
    chapter = NUMBERED.fullmatch(old.strip().rstrip("."))
    if not chapter or generic(new) or " · " in new:
        return new
    if re.match(r"^(?:opening|closing|end|credits?|introduction|foreword|preface|prologue|"
                r"epilogue|afterword|acknowledg[e]?ments|part|book|prólogo|epílogo|parte|libro)\b", new, re.I):
        return new
    name = new
    if re.match(r"^(?:chapter|cap[ií]tulo)\b", new, re.I):
        from speech_check import number
        heading = re.fullmatch(r"(?:chapter|cap[ií]tulo)\s+(\w+(?:[ -]\w+)?)\s*[.:–—-]\s*(.+)", new, re.I)
        if not heading or str(number(heading[1])) != chapter[2]:
            return old
        name = heading[2]
    prefix = "Chapter" if chapter[1].lower() == "chapter" else "Capítulo"
    label = f"{prefix} {chapter[2]}: {name}"
    return label if len(label.encode()) <= 255 else old


def fill(local, labels):
    # Preserve hand-edited names. A generic marker alone is never proof of a story.
    if not 2 <= len(local) == len(labels) <= 255:
        return
    current = [c["title"] for c in local]
    result = [subtitle(old, new) for old, new in zip(current, labels)]
    if result != current and any(not generic(new) and old != new for old, new in zip(current, result)):
        return {"titles": result}


def same_recording(recipe, key):
    # FFmpeg 8 and 9 can report different final packet lengths for gapless AAC.
    # Accept only complete fingerprints measured on the same known recording.
    return key and key in (recipe.get("packet_sha256"), recipe.get("alternative_packet_sha256"))


def unmarked(report, recipes, fingerprint):
    """Restore a known recording even if artwork or other tags have changed."""
    marks = report["chapters"]
    # A previous offline pass may already have renamed a track list to Chapter N.
    if not track_list(marks) and not missing(report) and not all(NUMBERED.fullmatch(m.get("title", "")) for m in marks):
        return
    candidates = [r for r in recipes if r.get("packet_sha256") and r.get("chapters", {}).get("starts")
                  and abs(r.get("duration", -1) - report["duration"]) < .001]
    if candidates:
        key = fingerprint()
        return next((r for r in candidates if same_recording(r, key)), None)


def recorded(report, recipes, fingerprint):
    """A retagged file can keep the same audio and exact chapter boundaries."""
    marks = report["chapters"]
    if not any(generic(c["title"]) for c in marks):
        return
    key = timeline(report)
    for recipe in recipes:
        if (recipe.get("timeline_sha256") == key and recipe.get("packet_sha256")
                and "starts" not in recipe["chapters"] and same_recording(recipe, fingerprint())):
            return fill(marks, recipe["chapters"]["titles"])


def validated(asin, data, duration, tolerance_ms):
    """Accept only complete, safe chapter labels for this exact edition."""
    if not asin or not isinstance(data, dict) or data.get("asin") != asin or data.get("isAccurate") is not True:
        return
    remote, runtime = data.get("chapters"), data.get("runtimeLengthMs")
    if not isinstance(remote, list) or not 2 <= len(remote) <= 255:
        return
    if type(runtime) is not int or abs(runtime - duration * 1000) > tolerance_ms:
        return
    rows = []
    for row in remote:
        if not isinstance(row, dict):
            return
        start, length, title = (row.get(k) for k in ("startOffsetMs", "lengthMs", "title"))
        if type(start) is not int or type(length) is not int or start < 0 or length <= 0:
            return
        if not isinstance(title, str) or not title.strip() or not title.isprintable() or len(title.encode()) > 255:
            return
        rows.append((start, length, title.strip()))
    return rows


def match(asin, report, data):
    """Use the recording's actual chapter boundaries, including split stories."""
    local = report["chapters"]
    remote = validated(asin, data, report.get("duration", 0), 1000)
    if not remote or not 2 <= len(local) <= 255:
        return
    # A short collection heading can share a track with the following story.
    # Combine their labels only. Every resulting boundary still has to match.
    if len(remote) > len(local):
        grouped = []
        for start, length, title in remote:
            if (grouped and grouped[-1][1] <= 5000 and not generic(title) and not generic(grouped[-1][2])
                    and grouped[-1][0] + grouped[-1][1] == start
                    and not any(abs(c["start"] * 1000 - start) <= 500 for c in local)):
                offset, prefix_length, prefix = grouped.pop()
                start, length, title = offset, prefix_length + length, f"{prefix} · {title}"
            grouped.append((start, length, title))
        remote = grouped
    titles = []
    for start, length, title in remote:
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
            label = title + (f" · {i-first+1}" if last > first else "")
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
    # complete timing match. Prefer an existing catalog entry.
    metadata = report.get("metadata", {})
    for ref in CATALOG["chapter_editions"]:
        if (norm(metadata.get("title")) == norm(ref["title"])
                and author_matches(metadata.get("author") or "", ref["author"])):
            return ref["asin"]


def table(asin):
    if not isinstance(asin, str) or not re.fullmatch(r"[A-Z0-9]{10}", asin):
        return None
    try:
        # Only the public edition identifier leaves this machine.
        with requests.get(f"https://api.audnex.us/books/{asin}/chapters", timeout=(4, 8),
                          allow_redirects=False) as response:
            if response.status_code == 200:
                return response.json()
    except (requests.RequestException, ValueError):
        pass  # Missing or unavailable chapter metadata never blocks a local repair.
    return None


def suggest(tags, report):
    if not any(generic(c["title"]) for c in report["chapters"]):
        return
    asin = recording(tags, report)
    if asin:
        return match(asin, report, table(asin))


def recording(tags, report, lookup=None):
    asin = edition(tags, report)
    if asin or any(tags.get(k) for k in ID_FIELDS):
        return asin
    def first(key):
        return (tags.get(key) or [""])[0]
    if first("©nam") and first("©ART"):
        from covers import catalog_asin
        return (lookup or catalog_asin)(first("©nam"), first("©ART"), report["duration"], first("©nrt"))


def enrich(tags, markers, duration):
    """Fill only labels. An existing timeline is never moved to fit a catalog."""
    report = dict(chapters=markers, duration=duration,
                  metadata=dict(title=(tags.get("©nam") or [""])[0], author=(tags.get("©ART") or [""])[0]))
    plan = suggest(tags, report)
    if plan:
        for marker, label in zip(markers, plan["titles"]):
            marker["title"] = label
    return plan


def quiet_boundary(path, second):
    """A catalog timestamp must fall inside a real pause in this file."""
    offset = max(0, second - 3)
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-xerror", "-protocol_whitelist", "file",
           "-ss", str(offset), "-i", str(path), "-t", "6", "-map", "0:a:0",
           "-af", "silencedetect=n=-38dB:d=0.65", "-f", "null", "-"]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=12)
    except (subprocess.TimeoutExpired, OSError):
        return False
    gaps = re.findall(rb"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", result.stderr)
    return not result.returncode and any(
        float(end) - float(length) + .08 <= second - offset <= float(end) - .08
        for end, length in gaps)


def recover(path, tags, report, lookup=None, *, progress=None):
    """Never derive chapter counts or boundaries from silence alone."""
    local = report["chapters"]
    if not quality(report):
        return
    if progress:
        progress("Checking published chapter times against this recording…")
    asin = recording(tags, report, lookup)
    data = table(asin)
    rows = validated(asin, data, report["duration"], 500)
    if not rows:
        return
    starts, titles, expected = [], [], 0
    for start, length, title in rows:
        if start != expected:
            return
        starts.append(start / 1000)
        titles.append(title)
        expected += length
    if expected != data["runtimeLengthMs"] or starts[-1] >= report["duration"]:
        return
    # Long numbered tracks sometimes already contain most of the right starts.
    # Keep those exact offsets. Require a real pause for every missing boundary.
    numbered = not missing(report) and not track_list(local)
    if numbered and all(generic(title) for title in titles):
        return
    for i, t in enumerate(starts[1:], 1):
        if numbered:
            anchor = min(local, key=lambda c: abs(c["start"] - t))["start"]
            if starts[i-1] < anchor < report["duration"] and abs(anchor - t) <= .15:
                starts[i] = anchor
                continue
        if t <= starts[i-1] or not quiet_boundary(path, t):
            return
    return dict(asin=asin, starts=starts, titles=titles)
