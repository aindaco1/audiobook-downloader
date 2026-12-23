"""Check for repeated audio before encoding a multipart audiobook."""
from array import array
from collections import Counter, defaultdict
from math import sqrt
from statistics import correlation
import hashlib
import mmap
import subprocess

from net import Problem


def check_pcm(pcm, offsets, channels):
    """Catch exact copies, including short tracks with different tags."""
    lengths = Counter(b-a for a, b in zip(offsets, offsets[1:]))
    if len(lengths) == len(offsets)-1:
        return
    seen = {}
    stride = channels * 3
    with pcm.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        for i, (start, end) in enumerate(zip(offsets, offsets[1:]), 1):
            if lengths[end-start] < 2:
                continue
            with memoryview(data)[start*stride:end*stride] as samples:
                key = hashlib.sha256(samples).digest()
                if key in seen and any(samples):
                    raise Problem(f"Tracks {seen[key]} and {i} contain identical audio. No files joined. Originals retained.")
                seen[key] = i


def envelope(path, demuxer):
    # Analysis only. A damaged track can still identify a repeated recording.
    # Never send these samples to the encoder. The join requires its own strict decode.
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file", "-f", demuxer, "-i", str(path),
           "-map", "0:a:0", "-af", "aformat=channel_layouts=mono,aresample=4000,aeval=abs(val(0)),aresample=20",
           "-f", "f32le", "-"]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if result.returncode or len(result.stdout) % 4:
        raise Problem("Could not check for duplicate audio. Originals retained.")
    return array("f", (sqrt(max(0, x)) for x in array("f", result.stdout)))


def signatures(levels):
    # At 20 Hz, index 16 rises/falls spaced 100 ms apart, at both phases.
    bits = 0
    for i in range(3, len(levels)):
        bits = ((bits << 1) | (levels[i] > levels[i-3])) & 0xffffffff
        if i >= 34:
            yield i, bits & 0x55555555


def match(levels, index, previous):
    # Spread seven six-second probes across the track. Shared intros, quiet
    # passages and similar titles are insufficient. Allow small tape speed drift.
    hits = defaultdict(list)
    for part in range(7):
        start = (len(levels) - 120) * (2*part + 1) // 14
        clip = levels[start:start+120]
        if min(clip) >= .7 * max(clip):
            continue
        votes = Counter()
        for pos, key in signatures(clip):
            matches = index.get(key, ())
            if len(matches) < 100:
                votes.update((track, offset-pos) for track, offset in matches)
        for (track, offset), _ in votes.most_common(16):
            if offset < 0:
                continue
            sample = previous[track][offset:offset+120]
            if len(sample) == 120 and min(sample) < .7 * max(sample) and correlation(clip, sample) >= .8:
                hits[track].append((start, offset))
                break
    for track, points in hits.items():
        if len(points) >= 5 and all(abs((y-b) - (x-a)) <= .04*(x-a) + 2
                                    for (a, b), (x, y) in zip(points, points[1:])):
            return track


def repeated(files, tracks, demuxer, progress):
    # Compare shorter excerpts to longer sides regardless of filename order.
    order = sorted((i for i, t in enumerate(tracks) if t.info.length >= 45),
                   key=lambda i: -tracks[i].info.length)
    if len(order) < 2:
        return
    index, previous = defaultdict(list), {}
    for i in order:
        progress(f"Checking track {i+1} for repeated audio…")
        levels = envelope(files[i], demuxer)
        if len(levels) < 900:
            continue
        other = match(levels, index, previous) if previous else None
        if other is not None:
            yield i+1, other+1
            continue
        previous[i] = levels
        for pos, key in signatures(levels):
            bucket = index[key]
            if len(bucket) < 100:
                bucket.append((i, pos))
