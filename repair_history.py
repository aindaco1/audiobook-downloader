"""Private, recording-specific results of verified repairs. Never transfer evidence."""
import book_metadata as meta
import chapters
import preferences
from net import Problem
from select_books import norm

FIELDS = ("©nam", "©nrt", "©pub", "©day", "desc", meta.YEAR, meta.LOGLINE,
          meta.FREE+"SUBTITLE", meta.FREE+"SERIES", meta.FREE+"SERIES-PART")


def folder(report):
    # Avoid hashing another recording unless a repair of this length exists.
    return preferences.HOME / "Repair History" / str(round(report["duration"] * 1000))


def remember(digest, before, after, initial, tags, *, recovered):
    """Only persist verified changes, never a candidate or an unverified track list."""
    if not digest or not meta.SHA256.fullmatch(digest) or before["duration"] != after["duration"]:
        return
    try:
        path = folder(after) / (digest + ".json")
        prior = preferences.read(path, {})
        if (not isinstance(prior, dict) or prior.get("audio") != digest
                or prior.get("author") != meta.first(tags, "©ART")
                or prior.get("title") != meta.first(tags, "©nam")):
            prior = {}
        fields = prior.get("fields", {})
        if not isinstance(fields, dict):
            fields = {}
        for key in FIELDS:
            old, new = meta.first(initial, key), meta.first(tags, key)
            if new and old != new and len(new) <= 16384:
                fields[key] = [old, new]
        table = prior.get("table")
        markers = after["chapters"]
        if (recovered and markers and markers[0]["start"] == 0 and len(markers) <= 255
                and all(abs(a["end"]-b["start"]) < .001 for a, b in zip(markers, markers[1:]))):
            table = dict(starts=[m["start"] for m in markers], titles=[m["title"] for m in markers])
            # A joined track can end before the AAC padding. Reuse its labels
            # only at the exact same starts, without extending the last chapter.
            if abs(markers[-1]["end"] - after["duration"]) >= .001:
                table["labels_only"] = True
        if fields or table:
            preferences.save_json(path, dict(audio=digest, duration=after["duration"], author=meta.first(tags, "©ART"),
                                 title=meta.first(tags, "©nam"), fields=fields, table=table))
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        pass  # The installed copy and backup are already verified.


def recall(tags, report, fingerprint):
    directory = folder(report)
    if not directory.is_dir():
        return
    try:
        digest = fingerprint()
        row = preferences.read(directory / (digest + ".json"), {})
        if (row.get("audio") != digest or row.get("duration") != report["duration"]
                or not row.get("author") or norm(row["author"]) != norm(meta.first(tags, "©ART"))):
            return
        fields = row["fields"]
        title = meta.first(tags, "©nam")
        if norm(title) != norm(row["title"]) and title != fields.get("©nam", [None])[0]:
            return
        edits = {}
        for key in FIELDS:
            if key in fields:
                old, new = fields[key]
                if isinstance(fields[key], list) and isinstance(new, str) and new and meta.first(tags, key) in ("", old):
                    edits[key] = new
        table = row.get("table")
        if table:
            starts, names = table["starts"], table["titles"]
            if (not isinstance(starts, list) or not isinstance(names, list)
                    or not (1 <= len(starts) == len(names) <= 255) or starts[0] != 0
                    or not all(a < b for a, b in zip(starts, starts[1:]+[report["duration"]]))
                    or not all(isinstance(t, str) and t.strip() for t in names)
                    or not all(chapters.generic(m["title"]) for m in report["chapters"])):
                table = None
            elif table.get("labels_only"):
                table = dict(titles=names) if starts == [m["start"] for m in report["chapters"]] else None
        for key, value in edits.items():
            if key == "©nam":
                meta.set_title(tags, value)
            elif key == "©day" and value == edits.get(meta.YEAR) and meta.year(value):
                meta.set_publication(tags, value)
            else:
                tags[key] = [value.encode() if key.startswith("----:") else value]
        return table
    except (AttributeError, KeyError, TypeError, IndexError, ValueError, OSError, Problem):
        return
