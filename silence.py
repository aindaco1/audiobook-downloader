"""Shorten exceptional pauses by copying complete AAC packets on their original clock."""
from dataclasses import dataclass
import json
import math
import subprocess

import preferences
from speech_check import pauses


def intervals(gaps, markers, duration, rate, origin=0):
    # A tape click can split one long gap. Require at least five seconds of
    # quiet on either side and one continuous 30-second span per run.
    runs = []
    for start, end in gaps:
        if runs and 0 <= start - runs[-1][1] <= .08:
            first, _, longest = runs[-1]
            runs[-1] = first, end, max(longest, end - start)
        else:
            runs.append((start, end, end - start))
    for start, end, longest in runs:
        if not 0 <= start < end <= duration or longest < 30 or end - start >= duration:
            continue
        # Leave a natural pause and round inward to whole AAC-LC frames.
        first = origin + math.ceil(((start + 1.5) * rate - origin) / 1024) * 1024
        stop = origin + math.floor(((end - 1.5) * rate - origin) / 1024) * 1024
        if first < stop and not any(first <= c[k] * rate <= stop for c in markers for k in ("start", "end")):
            yield first, stop


@dataclass
class Trim:
    rate: int
    cuts: list

    @property
    def samples(self):
        return sum(b - a for a, b in self.cuts)

    @property
    def seconds(self):
        return self.samples / self.rate

    def shift(self, time):
        return time - sum(b - a for a, b in self.cuts if b <= time * self.rate) / self.rate

    def filter(self):
        # noise's drop expression only discards packets. No noise is added.
        drop = "+".join(f"between(pts,{a},{b-1})" for a, b in self.cuts)
        shift = "".join(f"-{b-a}*gte(TS,{b})" for a, b in self.cuts)
        return f"noise=drop='{drop}',setts=ts='TS{shift}'"

    def matches(self, original, result):
        """Prove every omitted frame and compare all retained hashes and times."""
        removed = 0
        remaining = iter(self.cuts)
        cut = next(remaining)
        clock = False
        for line in original:
            if line.startswith(b"#"):
                if line.startswith(b"#tb "):
                    clock = line.strip() == f"#tb 0: 1/{self.rate}".encode()
                if next(result, None) != line:
                    return False
                continue
            stream, dts, pts, length, rest = line.split(b",", 4)
            tick = int(pts)
            if not clock or int(stream) or tick != int(dts):
                return False
            if cut and tick >= cut[0]:
                if tick != cut[0] or int(length) != 1024:
                    return False
                removed += 1024
                cut = next(remaining, None) if tick + 1024 == cut[1] else (tick + 1024, cut[1])
                continue
            other = next(result, b"").split(b",", 4)
            if (len(other) != 5 or other[0] != stream or other[3:] != [length, rest]
                    or int(other[1]) != tick - removed or int(other[2]) != tick - removed):
                return False
        return not cut and removed == self.samples and next(result, None) is None


def plan(path, report, markers, progress):
    if (report["duration"] < 30 or report["codec"] != "aac" or len(markers) > 255
            or not preferences.settings()["trimSilence"]):
        return
    progress("Checking for long pauses…")
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-select_streams", "a", "-read_intervals", "%+#1", "-show_entries",
            "packet=pts,duration:stream=profile,sample_rate,time_base,start_pts",
            "-of", "json", str(path)], capture_output=True, check=True, timeout=20)
        data = json.loads(probe.stdout)
        if len(data["streams"]) != 1 or not data.get("packets"):
            return
        stream, first = data["streams"][0], data["packets"][0]
        rate = int(stream["sample_rate"])
        if (stream.get("profile") != "LC" or stream.get("start_pts") != 0 or first.get("duration") != 1024
                or stream.get("time_base") != f"1/{rate}" or rate <= 0):
            return
        duration = report["duration"]
        cuts = list(intervals(pauses(path, -52, 5, duration), markers, duration, rate, first["pts"]))
        if 0 < len(cuts) <= 32:
            return Trim(rate, cuts)
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        progress("Could not check pauses. Keeping the original audio.")
