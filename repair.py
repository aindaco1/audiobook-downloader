"""Repair an M4B on a temporary copy. Install only after verifying tags, chapters and audio packets."""
from contextlib import contextmanager
from functools import cache
import hashlib
from itertools import zip_longest
import json
import math
import os
import re
import shutil
import stat
import struct
import subprocess
import tempfile
from pathlib import Path

from mutagen import MutagenError
from mutagen.mp4 import MP4, Atoms

import audio
import book_metadata
import library_records
import library
import preferences
import repair_history
import silence
import speech_check
import chapters as chapter_names
from net import Problem
from select_books import CATALOG, Book, canonical_author, edition_title, filename_text, full_title, has_subtitle, norm, separate_byline, without_sequence

RECIPES = json.loads(Path(__file__).with_name("repairs.json").read_text(encoding="utf-8"))
TRIM_SKIPPED = "Could not verify the silence trim. Kept the full audio."


class SourceTags(MP4):
    """Read tags and sample rate even if the Nero index itself needs rebuilding."""
    def MP4Chapters(self, atoms, fileobj):
        return None


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        h.update(block)
    return h.hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return digest(stream)


def multiple_edits(path):
    """Return the playback instructions for a single audio track with several edits."""
    with Path(path).open("rb") as stream:
        movie = Atoms(stream)[b"moov"]
        tracks = list(movie.findall(b"trak"))
        if not any(c.name == b"edts" and c.datalength >= 40 for t in tracks for c in t.children):
            return
        tracks = [t for t in tracks if t[b"mdia", b"hdlr"].read(stream)[1][8:12] == b"soun"]
        if len(tracks) != 1:
            return
        track = tracks[0]
        try:
            edits = track[b"edts",]
        except KeyError:
            return
        if not 40 <= edits.datalength <= 1024**2:
            return
        ok, data = edits.read(stream)
        if not ok or data[4:8] != b"elst" or data[8:12] not in (bytes(4), b"\1\0\0\0"):
            return
        entry = struct.Struct(">QqI" if data[8] else ">IiI")
        count = int.from_bytes(data[12:16], "big")
        if (count < 2 or len(data) != 16 + count * entry.size or int.from_bytes(data[:4], "big") != len(data)
                or any(not length or start < 0 or rate != 65536 for length, start, rate in entry.iter_unpack(data[16:]))):
            return
        # The edit durations use movie ticks and their offsets use media ticks.
        # The trailing language and quality fields are not timing information.
        timing = bytearray(data)
        for atom in (movie[b"mvhd",], track[b"tkhd",], track[b"mdia", b"mdhd"]):
            if atom.datalength > 1024:
                raise Problem("Unexpected playback header. Original retained.")
            ok, header = atom.read(stream)
            if (not ok or len(header) < 24 or
                    (atom.name == b"mdhd" and (header[0], len(header)) not in ((0, 24), (1, 36)))):
                raise Problem("Incomplete playback header. Original retained.")
            timing.extend(header[:-4] if atom.name == b"mdhd" else header)
        return bytes(timing)


@contextmanager
def framehash(path, *, stored=False):
    # Stream hashes include packet boundaries, DTS, PTS, duration and codec configuration.
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-protocol_whitelist", "file",
           *(["-ignore_editlist", "1"] if stored else []),
           "-i", str(path), "-map", "0:a", "-c:a", "copy", "-fflags", "+bitexact", "-f", "framehash", "-hash", "sha256", "-"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        with proc.stdout:
            yield proc.stdout
        if proc.wait():
            raise Problem("Unable to check all original audio packets.")


def packet_hash(path):
    # At edit boundaries FFmpeg can replay decoder preroll with decreasing
    # timestamps. Hash the stored timeline and its exact playback edits together.
    timing = multiple_edits(path)
    with framehash(path, stored=bool(timing)) as stream:
        packets = digest(stream)
    return hashlib.sha256(timing + bytes.fromhex(packets)).hexdigest() if timing else packets


def rescaled_packets(left, right):
    """HE-AAC can switch from the core clock to the output clock during a remux."""
    clocks = None
    for a, b in zip_longest(left, right):
        if not a or not b:
            return False
        if a.startswith(b"#tb 0: 1/") and b.startswith(b"#tb 0: 1/") and a != b:
            clocks = int(a.split(b"/")[1]), int(b.split(b"/")[1])
            if min(clocks) <= 0:
                return False
        elif clocks and a.startswith(b"0,") and b.startswith(b"0,"):
            # Cross-multiply DTS, PTS and duration. Everything else, including
            # codec configuration, packet sizes and hashes, must match exactly.
            x, y = a.split(b",", 4), b.split(b",", 4)
            if (len(x) != 5 or len(y) != 5 or x[4] != y[4] or
                    any(int(x[i])*clocks[1] != int(y[i])*clocks[0] for i in (1, 2, 3))):
                return False
        elif a != b:
            return False
    return clocks is not None


def timed_chapters(marks, duration):
    ends = [t for t, _ in marks[1:]] + [duration]
    if not marks or len(marks) > 255 or marks[0][0] != 0 or any(not t < e for (t, _), e in zip(marks, ends)):
        raise Problem("Chapter timing does not match this recording.")
    return [dict(title=name, start=start, end=end) for (start, name), end in zip(marks, ends)]


def chapter_plan(report, rule):
    chapters = [dict(c) for c in report["chapters"]]
    if not rule:
        return chapters
    titles = rule.get("titles")
    if titles is None:
        numbered = [rule.get("prefix", "Chapter") + f" {n+1}" for n in range(rule["count"])]
        titles = rule["before"] + numbered + rule["after"]
    if "starts" in rule:
        if len(rule["starts"]) != len(titles):
            raise Problem("Missing chapter times for this edition.")
        return timed_chapters(list(zip(rule["starts"], titles)), report["duration"])
    if len(chapters) != len(titles):
        raise Problem("Chapter count differs from the verified edition.")
    for ch, title in zip(chapters, titles):
        ch["title"] = title
    if "first_start" in rule:
        i = len(rule["before"])
        chapters[i-1]["end"] = chapters[i]["start"] = rule["first_start"]
    if "titles" not in rule and 0 < report["duration"] - chapters[-1]["end"] < .1:
        chapters[-1]["end"] = report["duration"]
    return chapters


def recording_credits(tags, report, fingerprint):
    """Match a cataloged performance even after a tag or jacket edit."""
    title = norm(book_metadata.first(tags, "©nam"))
    author = norm(canonical_author(book_metadata.first(tags, "©ART")))
    candidates = [r for r in CATALOG["recordings"]
                  if abs(r["duration"] - report["duration"]) < .001 and norm(r["title"]) == title
                  and any(norm(name) == author for name in [r["author"], *r.get("aliases", [])])]
    if candidates:
        key = fingerprint()
        matches = [r for r in candidates if chapter_names.same_recording(r, key)]
        if matches:
            return matches[0] if len(matches) == 1 else None
    info = book_metadata.work(title, author) or {}
    return book_metadata.private_credits(info, "packet_sha256", fingerprint)


def reconcile_reader(tags, initial, recording, source):
    """Prefer a verified performance to a search result for another edition."""
    if not recording:
        if source and source.narrator:
            book_metadata.standardize(tags, [source.narrator])
        return
    # Normalization can copy Narrator to Composer. Check both original fields
    # before allowing apply_credits to replace a known misattribution.
    wrong = recording.get("misattributed_reader")
    wrong_pub = recording.get("misattributed_publisher")
    reader = tags.get("©nrt")
    # Some conversions credit the print publisher in a freeform field only.
    publisher = book_metadata.FREE + "PUBLISHER"
    if (wrong_pub and not reader and initial.get("©wrt") == [recording["narrator"]]
            and not initial.get("©pub") and tags.get("©pub") == [wrong_pub]
            and tags.get(publisher) == [wrong_pub.encode()]):
        tags.setdefault(book_metadata.FREE + "ORIGINAL PUBLISHER", []).extend(tags.pop(publisher))
        tags["©pub"] = [recording["publisher"]]
    if not reader or initial.get("©nrt") != reader or initial.get("©wrt") != reader:
        return
    if (wrong_pub and reader in ([wrong], [recording["narrator"]])
            and initial.get("©pub") == tags.get("©pub") == [wrong_pub]):
        tags["©pub"] = [recording["publisher"]]
    if wrong and reader == [wrong] and book_metadata.first(tags, "©pub") in ("", recording["publisher"]):
        del tags["©nrt"]


def recording_labels(recording, report):
    """Only relabel a verified sequence of tracks with its original boundaries."""
    markers = report["chapters"]
    if (recording.get("timeline_sha256") == chapter_names.timeline(report)
            and len(markers) == recording["chapter_count"] + 2
            and (chapter_names.track_list(markers) or all(
                c["title"] == f"Chapter {i}" for i, c in enumerate(markers, 1)))):
        return dict(before=["Opening Credits"], count=recording["chapter_count"], after=["End Credits"])


def chapter_metadata(chapters):
    lines = [";FFMETADATA1"]
    for c in chapters:
        title = "".join("\\"+ch if ch in "\\=;#\n" else ch for ch in c["title"])
        lines += ["[CHAPTER]", "TIMEBASE=1/1000000", f"START={round(c['start']*1e6)}",
                  f"END={round(c['end']*1e6)}", "title=" + title]
    return ("\n".join(lines)+"\n").encode()


def single_edit(data):
    """A single, normal-speed edit with an explicit starting sample."""
    if len(data) not in (28, 36) or data[4:8] != b"elst" or data[12:16] != b"\0\0\0\1":
        return
    width = 8 if data[8] == 1 else 4
    if len(data) == 20 + 2*width and data[-4:] == b"\0\1\0\0":
        return width, int.from_bytes(data[16:16+width], "big"), int.from_bytes(data[16+width:-4], "big")


def movie_clock(source):
    """Reuse the original clock to avoid rounding an existing playback edit."""
    with source.open("rb") as stream:
        atoms = Atoms(stream)
        if b"moov.trak.edts" in atoms:
            edit = single_edit(atoms[b"moov.trak.edts"].read(stream)[1])
            data = atoms[b"moov.mvhd"].read(stream)[1]
            offset = 20 if data[0] == 1 else 12
            scale = int.from_bytes(data[offset:offset+4], "big")
            if edit and 500 <= scale < 2**31:
                return scale, edit
    return SourceTags(source).info.sample_rate, None


def chapter_clock(scale, duration, edit=None):
    """Keep QuickTime chapter ticks within signed 32 bits without rounding an audio edit."""
    ticks = max(math.ceil(duration * scale), edit[1] if edit else 0)
    if ticks < 2**31:
        return scale, edit
    # Only the movie duration uses this clock. The delay is in audio samples.
    common = math.gcd(scale, edit[1]) if edit else scale
    minimum = math.ceil(ticks / (2**31 - 1))
    for divisor in range(minimum, min(common, scale // 1000) + 1):
        if common % divisor == 0:
            return scale // divisor, (edit[0], edit[1] // divisor, edit[2]) if edit else None
    # Some clocks are irreducible. Both indexes and packet timing must still verify.
    return scale, edit


def padded_aac_tail(stream, atoms, movie, media, wanted):
    """Did the muxer extend a partial last AAC frame to its full encoded end?"""
    length, scale = movie[2:]
    samples, rate = media[2:]
    try:
        timing = atoms[b"moov.trak.mdia.minf.stbl.stts"]
    except KeyError:
        return False
    # Require one run of full AAC frames. Never infer the end from a bitrate
    # or accept an edit that would hide an entire packet.
    if timing.datalength != 16:
        return False
    ok, data = timing.read(stream)
    if not ok:
        return False
    flags, runs, count, step = struct.unpack(">4I", data)
    if (flags, runs, step) != (0, 1, 1024) or count * step != samples:
        return False
    return (0 < samples * scale - wanted * rate < step * scale
            and length == (samples * scale + rate - 1) // rate)


def preserve_edits(target, tags, original, *, aac_clock=None):
    """Shorten matching container durations only. Never edit encoded samples."""
    values = tags.get("----:com.apple.iTunes:iTunSMPB")
    gapless = None
    if values and isinstance(values[0], bytes):
        gapless = audio.gapless_samples(values[0].decode("ascii", "replace"))
    if not original and not gapless:
        return
    with target.open("r+b") as stream:
        atoms = Atoms(stream)
        try:
            movie = atoms[b"moov.mvhd"]
            track = atoms[b"moov.trak.tkhd"]
            media = atoms[b"moov.trak.mdia.mdhd"]
            edits = atoms[b"moov.trak.edts"]
        except KeyError:
            return
        # Version 0 stores 32-bit times. Version 1 uses 64 bits.
        def header(atom, track=False):
            data = atom.read(stream)[1]
            width = 8 if data[0] == 1 else 4
            offset = 4 + 2 * width + (8 if track else 4)
            return (atom.offset + 8 + offset, width, int.from_bytes(data[offset:offset+width], "big"),
                    int.from_bytes(data[offset-4:offset], "big"))

        mv, tk, md = header(movie), header(track, True), header(media)
        edit = single_edit(edits.read(stream)[1])
        if not edit or not mv[3] or not md[3]:
            return
        width, length, delay = edit
        if mv[2] != length or tk[2] != length:
            return
        if original and original[2] == delay and original[1] == length - 1:
            # FFmpeg can round the tail up one movie tick when copying AAC.
            wanted = original[1]
        elif (original and original[2] == delay == 0 and aac_clock == mv[3]
              and original[1] < length and padded_aac_tail(stream, atoms, mv, md, original[1])):
            # Older QuickTime books can stop inside the last encoded frame.
            # Restore the exact source edit, then verify duration and every packet.
            wanted = original[1]
        elif gapless and delay == gapless[0] and md[2] == sum(gapless):
            scale, rate = mv[3], md[3]
            if gapless[2] * scale % rate or length * rate != sum(gapless[1:]) * scale:
                return
            wanted = gapless[2] * scale // rate
        else:
            return
        for offset, size in (mv[:2], tk[:2], (edits.offset + 8 + 16, width)):
            stream.seek(offset)
            stream.write(wanted.to_bytes(size, "big"))


def write_audio_language(target, code):
    # Change only the two packed ISO 639-2 bytes. Remuxing for a tag alone
    # would discard secondary chapter indexes and nonstandard metadata.
    packed = sum((ord(c) - 96) << shift for c, shift in zip(code, (10, 5, 0)))
    with target.open("r+b") as stream:
        for track in Atoms(stream)[b"moov"].findall(b"trak"):
            if track[b"mdia", b"hdlr"].read(stream)[1][8:12] != b"soun":
                continue
            header = track[b"mdia", b"mdhd"]
            ok, data = header.read(stream)
            if not ok or (data[:1], len(data)) not in ((b"\0", 24), (b"\1", 36)):
                break
            stream.seek(-4, os.SEEK_CUR)
            stream.write(packed.to_bytes(2, "big"))
            return
    raise Problem("Unsupported audio language header. Original retained.")


def write_copy(source, target, tags, chapters, language, remux, *, codec="aac", trim=None):
    if remux:
        timescale, original = movie_clock(source)
        if chapters:
            timescale, original = chapter_clock(timescale, chapters[-1]["end"], original)
        # Write both QuickTime text and Nero chapters. No audio encoder runs.
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-xerror", "-y", "-protocol_whitelist", "file",
               "-i", str(source), "-f", "ffmetadata", "-i", "pipe:0", "-map", "0:a:0",
               "-map_chapters", "1", "-movie_timescale", str(timescale), "-c:a", "copy"]
        if trim:
            cmd += ["-bsf:a", trim.filter()]
        if language:
            cmd += ["-metadata:s:a:0", "language=" + language]
        # FFmpeg's iPod muxer refuses Opus even when copying an existing MP4 stream.
        muxer = "mp4" if codec == "opus" else "ipod"
        result = subprocess.run(cmd + ["-f", muxer, str(target)],
                                input=chapter_metadata(chapters), capture_output=True)
        if result.returncode:
            raise Problem("Chapter stream copy failed. Original retained.")
    else:
        shutil.copyfile(source, target)
        if language:
            write_audio_language(target, language)
    write_tags(target, tags)
    if remux:
        preserve_edits(target, tags, original, aac_clock=timescale if codec == "aac" and not trim else None)


def audible_fields(payload):
    """Audible meta records have a key and a list of length-prefixed values."""
    count, = struct.unpack_from(">I", payload)
    offset, kept = 4, []
    for _ in range(count):
        start = offset
        _, length = struct.unpack_from(">BH", payload, offset)
        offset += 3
        key = payload[offset:offset+length].decode("latin1")
        offset += length
        values, = struct.unpack_from(">H", payload, offset)
        offset += 2
        for _ in range(values):
            size, = struct.unpack_from(">I", payload, offset)
            offset += 4 + size
        if not book_metadata.copyright_tag(key):
            kept.append(payload[start:offset])
    if offset != len(payload):
        raise ValueError
    return struct.pack(">I", len(kept)) + b"".join(kept)


def audible_tags(data, segment=False):
    """Keep the cover and chapter records, including their titles and timing."""
    offset, result = 0, bytearray()
    while offset < len(data):
        size, kind = struct.unpack_from(">I4s", data, offset)
        if not 8 <= size <= len(data) - offset:
            raise ValueError
        payload = data[offset+8:offset+size]
        if kind == b"meta":
            payload = audible_fields(payload)
        elif kind == b"tseg" and not segment:
            payload = audible_tags(payload, True)
        result.extend(struct.pack(">I4s", len(payload)+8, kind))
        result.extend(payload)
        offset += size
    return bytes(result)


def extra_copyright(path, *, remove=False):
    """Check copyright outside the iTunes tag list. Only edit a staged copy."""
    with path.open("r+b" if remove else "rb") as stream:
        atoms = Atoms(stream)
        if b"moov.udta" not in atoms:
            return False
        found = False
        for atom in atoms[b"moov.udta"].children:
            replacement = b""
            if atom.name == b"tags":
                if atom.length > 32 * 1024 * 1024:
                    raise Problem("Oversized Audible metadata. Original retained.")
                ok, raw = atom.read(stream)
                if not ok or b"copyright" not in raw.lower():
                    continue
                try:
                    clean = audible_tags(raw)
                except (ValueError, struct.error):
                    raise Problem("Unreadable Audible metadata. Original retained.") from None
                if clean == raw:
                    continue
                replacement = struct.pack(">I4s", len(clean)+8, b"tags") + clean
            elif not book_metadata.copyright_tag(atom.name.decode("latin1")):
                continue
            found = True
            if remove:
                # Replace removed bytes with a free box so no media offsets move.
                space = atom.length - len(replacement)
                if not 8 <= space <= 32 * 1024 * 1024:
                    raise Problem("Unsupported metadata size. Original retained.")
                stream.seek(atom.offset)
                stream.write(replacement + struct.pack(">I4s", space, b"free") + bytes(space-8))
        return found


def write_tags(target, tags):
    book = MP4(target)
    if book.tags is None:
        book.add_tags()
    # Preserve original iTunes fields, including artwork and nonstandard narrator tags.
    book.tags.clear()
    book.tags.update(tags)
    book.save()
    extra_copyright(target, remove=True)


def verify_chapters(target, after, chapters, remux):
    actual = after["chapters"]
    if len(actual) != len(chapters):
        raise Problem("Chapter count changed.")
    for c, other in zip(chapters, actual):
        if c["title"] != other["title"] or any(abs(c[k]-other[k]) > .001 for k in ("start","end")):
            raise Problem("Chapter label or timestamp verification failed.")
    if remux and chapters and nero_titles(target, chapters) != [c["title"] for c in chapters]:
        raise Problem("Nero and QuickTime chapter indexes disagree.")


def nero_titles(path, markers):
    """Read the secondary index only when every start matches QuickTime."""
    if not markers:
        return
    try:
        with path.open("rb") as stream:
            _, raw = Atoms(stream)[b"moov", b"udta", b"chpl"].read(stream)
        if raw[8] != len(markers):
            return
        labels, offset = [], 9
        for c in markers:
            # Nero chpl uses 100 ns units regardless of the movie timescale.
            start = int.from_bytes(raw[offset:offset+8], "big") / 10_000_000
            end = offset + 9 + raw[offset+8]
            if end > len(raw) or abs(c["start"]-start) > .001:
                return
            label = raw[offset+9:end].decode("utf-8")
            if not label.isprintable() or not label.strip():
                return
            labels.append(label)
            offset = end
        return labels
    except (KeyError, IndexError, MutagenError, UnicodeDecodeError):
        return


def recover_index(path, before):
    """Require independent QuickTime evidence before rebuilding a damaged Nero index."""
    markers = before["chapters"]
    # Different demuxers either hide or expose the same zero-duration sample.
    visible = markers[-1] if markers and markers[-1]["start"] == markers[-1]["end"] else None
    if visible:
        markers = markers[:-1]
    if (not 2 <= len(markers) <= 255 or markers[0]["start"] != 0
            or any(not c["title"].isprintable() or not c["title"] or c["start"] >= c["end"]
                   or (i and c["start"] != markers[i-1]["end"]) for i, c in enumerate(markers))):
        return
    tail = before["duration"] - markers[-1]["end"]
    missing = tail > .1
    if tail < -.1 or (missing and len(markers) == 255) or (visible and not missing):
        return
    with path.open("rb") as stream:
        atoms = Atoms(stream)
        if b"moov.udta.chpl" not in atoms:
            return
        index = atoms[b"moov.udta.chpl"]
        if missing:
            # A Nero index has a nine-byte header and up to 255 short UTF-8 labels.
            if index.datalength > 9 + 255 * (9 + 255):
                return
            complete, nero = index.read(stream)
            if not complete:
                return
    # A corrupt chpl can itself produce plausible FFprobe results. Hide just
    # that box on a disposable copy, leaving all other offsets unchanged.
    with tempfile.TemporaryDirectory(prefix=".m4b-index-") as folder:
        probe = Path(folder) / "chapters.m4b"
        shutil.copyfile(path, probe)
        with probe.open("r+b") as stream:
            stream.seek(index.offset + 4)
            stream.write(b"free")
        book = MP4(probe)
        if book.chapters is not None:
            return
        table = audio.inspect(probe, ignore_edits=missing)["chapters"]
        tags = dict(book.tags or {})
        if not missing:
            return (tags, None) if table == markers else None
        # A zero-length final QuickTime sample can be hidden by the edit list.
        # Require its exact start and UTF-8 name in the surviving Nero bytes too.
        if table[:-1] != markers or (visible and table[-1] != visible):
            return
        last = table[-1]
        name = last["title"].encode()
        if (last["start"] != last["end"] or last["start"] != markers[-1]["end"]
                or not last["title"].isprintable() or not 0 < len(name) <= 255
                or struct.pack(">QB", round(last["start"] * 10_000_000), len(name)) + name not in nero):
            return
        return tags, dict(starts=[c["start"] for c in table], titles=[c["title"] for c in table])


def verify(source, target, tags, chapters, language, before, remux, *, trim=None):
    current = MP4(target)
    edited = multiple_edits(source)
    if edited and edited != multiple_edits(target):
        raise Problem("Playback edits changed. Original retained.")
    extended = (remux and before["chapters"] and chapters and
                chapters[-1]["end"] > before["chapters"][-1]["end"] + 1)
    after = audio.inspect(target, full=bool(trim or edited or extended))
    if current.tags != tags or extra_copyright(target):
        raise Problem("Tag or artwork verification failed.")
    if after["stream_language"] != (language or before["stream_language"]):
        raise Problem("Language verification failed.")
    if any(before[k] != after[k] for k in ("codec", "channels")):
        raise Problem("Audio format or duration changed.")
    verify_chapters(target, after, chapters, remux)
    if trim:
        if abs(before["duration"] - trim.seconds - after["duration"]) > .000001:
            raise Problem("Unexpected duration after trimming.")
        with framehash(source) as left, framehash(target) as right:
            if not trim.matches(left, right):
                raise Problem("Unexpected audio change outside the planned pauses.")
        after["trimmed"] = trim.seconds
        return None, after
    if before["duration"] != after["duration"]:
        raise Problem("Audio format or duration changed.")
    fingerprint = packet_hash(source)
    if fingerprint != packet_hash(target):
        if edited:
            raise Problem("Audio packet or timestamp mismatch. Original retained.")
        with framehash(source) as left, framehash(target) as right:
            if not rescaled_packets(left, right):
                raise Problem("Audio packet or timestamp mismatch. Original retained.")
    return fingerprint, after


def trimmed_copy(source, target, tags, markers, language, before, trim, progress):
    """An optional audio edit may never block a verified uncut book."""
    try:
        progress(f"Shortening long pauses by {trim.seconds:.1f} seconds…")
        shifted = [dict(c, start=trim.shift(c["start"]), end=trim.shift(c["end"])) for c in markers]
        tags = dict(tags)
        key = "----:com.apple.iTunes:iTunSMPB"
        if key in tags:
            # Keep encoder delay and tail padding, reducing only the playable count.
            value, = tags[key]
            samples = audio.gapless_samples(value.decode("ascii"))
            if not samples or abs(samples[2] - before["duration"] * trim.rate) > .5:
                raise Problem("Unknown gapless timing.")
            old = value.split()[3]
            new = f"{samples[2] - trim.samples:0{len(old)}X}".encode()
            tags[key] = [value.replace(old, new, 1)]
        write_copy(source, target, tags, shifted, language, True, trim=trim)
        progress("Checking every retained packet, chapter and the full audio decode…")
        return verify(source, target, tags, shifted, language, before, True, trim=trim)[1]
    except (Problem, OSError, MutagenError, ValueError, KeyError, IndexError):
        progress(TRIM_SKIPPED)
        target.unlink(missing_ok=True)


def normalize(tags, *, title="", author="", reader=""):
    """Return a consistent set of MP4 library fields, preserving edition details."""
    def first(key):
        return str((tags.get(key) or [""])[0]).strip()

    artist, album_artist = first("©ART"), first("aART")
    if not author or norm(author) == "unknown author":
        author = artist or album_artist
    narrator = book_metadata.narrators(tags.get("©nrt", []))
    # Some stores append the readers to the author. Never infer a narrator
    # from an uncorroborated composer or split a list of actual coauthors.
    if album_artist and artist.startswith(album_artist + ", "):
        rest = artist[len(album_artist) + 2:]
        if norm(rest) in (norm(narrator), norm(first("©wrt"))):
            author, narrator = album_artist, narrator or rest
    raw = first("©nam")
    title = filename_text(title)
    # A managed filename can still contain the series after a verified repair.
    if prefix := book_metadata.SERIES_TITLE.fullmatch(title):
        series, position, short = prefix.groups()
        if (book_metadata.series_title_matches(raw, short)
                and norm(book_metadata.first(tags, book_metadata.FREE + "SERIES")) == norm(series)
                and book_metadata.first(tags, book_metadata.FREE + "SERIES-PART") == position):
            title = raw
    subtitle = book_metadata.first(tags, book_metadata.FREE+"SUBTITLE")
    if raw != subtitle:
        raw = full_title(raw, subtitle)
    if not title:
        use_album = not raw or (not raw.isdecimal() and chapter_names.generic(raw))
        title = first("©alb") if use_album and first("©alb") else raw
    if raw and (library.component(raw, "").casefold() == title.casefold()
                or without_sequence(raw).casefold() == title.casefold() + "?"
                or (":" in raw and norm(raw) == norm(title))):
        title = raw  # retain punctuation that cannot appear in a filename
    title, author = separate_byline(title, author)
    author = canonical_author(author)
    title = edition_title(Book(title, author, narrator)) if title else ""
    # A short filename can omit the subtitle needed to identify the recording.
    if has_subtitle(raw, title) and any(library.confirmed_author(author, by) for by in (artist, album_artist)):
        title = edition_title(Book(raw, author, narrator))
    updated = dict(tags)
    updated.update({"stik": [2], "©gen": ["Audiobook"]})
    if title:
        book_metadata.set_title(updated, title)
        if len(tags.get("@sti", [])) == 1 and norm(edition_title(Book(first("@sti"), author))) == norm(title):
            updated["@sti"] = [title]
    for key, value in (("©ART", author), ("aART", author), ("©nrt", narrator)):
        if value:
            updated[key] = [value]
    for key in ("soar", "soaa"):
        if key in tags and author:
            updated[key] = [author]
    # Keep subject classifications available without allowing duplicate
    # freeform GENRE tags to override the standard iTunes musical genre.
    book_metadata.standardize(updated, [reader])
    extra = updated.pop(book_metadata.FREE+"GENRE", [])
    key = book_metadata.ORIGINAL_GENRE
    # A corrected player genre takes precedence over a stale import backup.
    visible = book_metadata.subjects(tags.get("©gen", []))
    saved = book_metadata.subjects(tags.get(key, []))
    genres = book_metadata.subjects([*(visible or saved), *extra])
    if not genres:
        updated.pop(key, None)
    elif genres != saved or extra:
        updated[key] = [g.encode() for g in genres]
    return updated


def confirm_credits(tags, credits, seconds, online, warnings):
    """Correct a conflicting solo credit only with matching spoken and catalog evidence."""
    reader = book_metadata.first(tags, "©nrt")
    publisher = book_metadata.first(tags, "©pub")
    if not credits:
        return False
    if publisher and norm(publisher) != norm(credits["publisher"]) and not (
            norm(publisher) == "penguin random house audio" and credits["publisher"] == "Random House Audio"):
        warnings.append("Spoken publisher differs from the file. Check the recording credits.")
        return False
    if book_metadata.apply_credits(tags, credits, online=online):
        return True
    if reader and norm(reader) != norm(credits["narrator"]):
        import covers
        asin = chapter_names.identifier(tags)
        if (online and asin and norm(publisher) in ("", norm(credits["publisher"]))
                and len(tags.get("©nrt", [])) == 1 and not re.search(r"[,;&]|\band\b", reader, re.I)
                and norm(reader) != "various"):
            edition = covers.catalog_product(book_metadata.first(tags, "©nam"), book_metadata.first(tags, "©ART"),
                                             seconds, credits["narrator"], asin=asin)
            if (edition and norm(edition.get("publisher_name", "")) == norm(credits["publisher"])
                    and len(edition.get("narrators", [])) == 1):
                tags["©nrt"] = [credits["narrator"]]
                tags.setdefault("©pub", [credits["publisher"]])
                book_metadata.standardize(tags)
                return True
        warnings.append("Spoken narrator differs from the file. Check the recording credits.")
    return False


def spoken_review(path, before, tags, *, names, planned, listen, lookup, progress, warnings, artwork=False):
    discover = names and not planned and bool(chapter_names.quality(before))
    closing = speech_check.credit_start(before)
    short = names and not planned and speech_check.short_credits(before)
    check_credits = names and before["duration"] >= 300 and not (
        book_metadata.first(tags, "©nrt") and book_metadata.first(tags, "©pub"))
    automatic = speech_check.BUNDLED and names and (
        closing is not None or check_credits or not before["metadata"].get("language") or
        (not planned and speech_check.numbered(before["chapters"])))
    if not (listen or discover or automatic):
        return {}, False
    progress("Checking spoken language and chapter headings locally…")
    try:
        composer = book_metadata.first(tags, "©wrt") if len(tags.get("©wrt", [])) == 1 else ""
        speech = speech_check.suggest(path, before, check_numbers=not planned, discover=discover,
                                      closing=closing, composer=composer, check_credits=check_credits)
    except Problem as exc:
        if listen:
            raise
        progress(str(exc))
        return {}, False
    if speech.pop("review", False) and not chapter_names.quality(before):
        warnings.append("Spoken chapter numbers differ. Check the existing chapter markers.")
    credits = speech.pop("credits", None)
    notice = speech.pop("performance", None)
    if lookup and notice and not credits:
        book_metadata.apply_performance(tags, notice, before["duration"], artwork)
    confirmed = confirm_credits(tags, credits, before["duration"], lookup, warnings)
    extend = short and confirmed and credits.get("extend_credits") and not speech.get("chapters")
    if not (listen or automatic):
        speech.pop("language", None)
    if discover and not speech.get("chapters"):
        progress("No verified chapter match. Keeping the existing timing.")
    return speech, extend


def run(path, *, dry_run=False, listen=False, names=False, artwork=False, lookup=False,
        source=None, progress=lambda msg: None, expected_sha256=None, maintenance=False):
    path = Path(path).expanduser().absolute()
    if path.is_symlink() or not path.is_file() or path.suffix.casefold() != ".m4b":
        raise Problem("Choose a regular .m4b file.")
    custom = preferences.settings().get("originals")
    if any(library.is_originals(d, custom) for d in path.parents):
        raise Problem("This is a backup. Choose the working copy.")
    if not shutil.which("ffmpeg"):
        raise Problem("Install FFmpeg before repairing files.")

    @cache
    def fingerprint():
        return packet_hash(path)

    progress("Checking tags, edition and chapter timing…")
    original = file_hash(path)
    if expected_sha256 is not None and original != expected_sha256:
        raise Problem("The downloaded file changed. Use Repair from the file picker to check it separately.")
    rule = RECIPES.get(original, {})
    before = audio.inspect(path)
    tracks = chapter_names.track_list(before["chapters"])
    if not names and tracks and rule.get("packet_sha256") and rule.get("chapters", {}).get("asin"):
        rule = {k: v for k, v in rule.items() if k != "chapters"}
    if not rule and names:
        rule = chapter_names.unmarked(before, RECIPES.values(), fingerprint) or {}
    rebuild = bool((rule.get("chapters") or {}).get("starts"))
    unreadable = None
    try:
        reader = SourceTags if rebuild else MP4
        tags = dict(reader(path).tags or {})
    except MutagenError as exc:
        unreadable = exc
    # A partially damaged index can parse successfully while hiding the final
    # sample. Try the same independent check, leaving readable tags alone on doubt.
    markers = before["chapters"]
    if unreadable or (not rule and markers and before["duration"] - markers[-1]["end"] > 1):
        try:
            recovered = None if rebuild else recover_index(path, before)
        except (MutagenError, audio.InvalidAudio):
            recovered = None
        if recovered:
            tags, plan = recovered
            if plan:
                rule = dict(rule, chapters=plan)
            progress("Rebuilding the damaged index from the embedded QuickTime chapters…")
            rebuild = True
        elif unreadable:
            raise Problem("Unreadable M4B metadata. Original retained.") from unreadable
    initial = dict(tags)
    if not rule:
        progress("Matching story and chapter titles to this recording…")
        plan = None if tracks else chapter_names.recorded(before, RECIPES.values(), fingerprint)
        if not plan and any(chapter_names.generic(c["title"]) for c in markers):
            plan = chapter_names.fill(markers, nero_titles(path, markers) or [])
        if plan:
            rule = {"chapters": plan}
    changes = {key: [value] for key, value in rule.get("tags", {}).items()}
    if len(tags.get("©pub", [])) > 1 and len(set(tags["©pub"])) == 1:
        changes.setdefault("©pub", tags["©pub"][:1])
    if "©day" in changes and tags.get("©day") and tags["©day"] != changes["©day"]:
        changes.setdefault("----:com.apple.iTunes:ORIGINAL YEAR", [tags["©day"][0].encode()])
    publisher = "----:com.apple.iTunes:publisher"
    if "©pub" in changes and publisher in tags:
        # An ebook credit in this field can mask the corrected audiobook publisher.
        tags.setdefault("----:com.apple.iTunes:ORIGINAL PUBLISHER", []).extend(tags.pop(publisher))
    tags.update(changes)
    managed = path.parent.parent == library.root()
    title = path.stem if managed or not (tags.get("©nam") or tags.get("©alb")) else ""
    if source and title == library.title_name(source):
        title = edition_title(source)  # Restore the listing's punctuation when the file lacks tags.
    author = path.parent.name if managed else ""
    # A numbered source label or a listing year can survive a verified join.
    if managed:
        short = norm(book_metadata.undated_listing(title))
        placeholder = re.fullmatch(r"(?:source|file|track) \d+", norm(title))
        raw = book_metadata.first(tags, "©nam")
        album = book_metadata.first(tags, "©alb")
        artist = book_metadata.first(tags, "©ART") or book_metadata.first(tags, "aART")
        if library.confirmed_author(author, artist):
            if placeholder and norm(raw) and (raw.isdecimal() or not chapter_names.generic(raw)):
                title = raw
            elif short and norm(raw) == short:
                title = raw
            elif short and norm(album) == short and norm(raw) in ("", norm(title)):
                title = album
    # A manually selected Archive item may contain a different recording.
    # Never turn its listing into apparent confirmation of the embedded credits.
    if source and source.archive:
        title = author = ""
    tags = normalize(tags, title=title, author=author, reader=before["metadata"].get("narrator"))
    if not rule:
        remembered = repair_history.recall(tags, before, fingerprint)
        if remembered and names:
            rule = {"chapters": remembered}
            progress("Reusing verified headings for this recording…")
    recording = recording_credits(tags, before, fingerprint)
    reconcile_reader(tags, initial, recording, source)
    if recording and names and not rule.get("chapters"):
        if plan := recording_labels(recording, before):
            rule = dict(rule, chapters=plan)
    tags = book_metadata.apply(tags, before["duration"], online=lookup, listed_title=title, recording=recording)
    if names and not rule.get("chapters"):
        if plan := chapter_names.recover(path, tags, before, progress=progress):
            rule = dict(rule, chapters=plan)
    warnings = []
    speech, extend = spoken_review(path, before, tags, names=names, planned=bool(rule.get("chapters")),
                                   listen=listen, lookup=lookup, progress=progress, warnings=warnings, artwork=artwork)
    rule = {**speech, **rule}
    if artwork:
        import covers
        image = covers.upgrade(tags, before["duration"], progress)
        if image:
            tags["covr"] = [image]
    chapters = chapter_plan(before, rule.get("chapters"))
    if extend:
        chapters[-1]["end"] = before["duration"]
    if labels := chapter_names.normalize(chapters):
        rule = dict(rule, chapters={**rule.get("chapters", {}), "titles": labels})
    if names and not (rule.get("chapters") or {}).get("asin") and len(chapters) > 1:
        if matched := chapter_names.enrich(tags, chapters, before["duration"]):
            rule = dict(rule, chapters={**rule.get("chapters", {}), **matched})
    code = book_metadata.tag_language(tags, before["stream_language"], book_metadata.embedded_language(tags),
                                      before["metadata"]["language"], rule.get("language"), source and source.lang)
    matched_title = book_metadata.first(tags, "©nam")
    book_metadata.audiobookshelf(tags, rule.get("chapters"))
    language = None if before["stream_language"] else code
    changes = {key: tags.get(key) for key in sorted(tags.keys() | initial.keys()) if tags.get(key) != initial.get(key)}
    remux = bool(rebuild or chapters != before["chapters"])
    if extra_copyright(path):
        changes["additional copyright"] = None
    summary = {"file": path.name, "original_sha256": original, "tags": list(changes),
               "language": language, "chapters": rule.get("chapters"), "status": "unchanged"}
    warnings.extend(book_metadata.field_warnings(tags))
    if warnings:
        summary["warnings"] = warnings
    if maintenance or (warnings and not dry_run):
        summary["report"] = dict(before, warnings=before["warnings"] + warnings)
    if dry_run and not maintenance:
        evidence = library_records.review(matched_title, book_metadata.first(tags, "©ART"),
                                          book_metadata.first(tags, book_metadata.YEAR))
        if evidence:
            summary["library_evidence"] = evidence
    trim = None if maintenance else silence.plan(path, before, chapters, progress)
    if trim:
        summary["trimmed"] = trim.seconds
    metadata_edit = changes or remux or language
    if not trim and not metadata_edit:
        return summary
    if dry_run:
        return dict(summary, status="preview")
    backup = library.originals(path) / path.name
    if backup.is_file() and not backup.is_symlink() and (managed or "covr" in changes):
        backup = backup.with_name(f"{path.stem} (before repair {original[:12]}).m4b")
    if backup.parent.is_symlink() or backup.exists() or backup.is_symlink():
        raise Problem("A backup already exists or its directory is a link. No files changed.")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".m4b-repair-") as directory:
        target = Path(directory) / path.name
        check = None
        report = trim and trimmed_copy(path, target, tags, chapters, language, before, trim, progress)
        if not report:
            summary.pop("trimmed", None)
            if not metadata_edit:
                raise Problem(TRIM_SKIPPED)
            try:
                progress("Writing a temporary copy without re-encoding…")
                write_copy(path, target, tags, chapters, language, remux, codec=before["codec"])
                progress("Verifying audio packets, timestamps, artwork and labels…")
                check, report = verify(path, target, tags, chapters, language, before, remux)
                if trim:
                    report["warnings"].append(TRIM_SKIPPED)
            except (MutagenError, IndexError, KeyError) as exc:
                raise Problem("M4B tag processing failed. Original retained.") from exc
        if file_hash(path) != original:
            raise Problem("Source changed during verification. Repair cancelled.")
        target.chmod(stat.S_IMODE(path.stat().st_mode))
        verified = library.media_stamp(target)
        library.prepare_originals(backup.parent)
        library.link_or_copy(path, backup, verify=lambda copy: file_hash(copy) == original)
        os.replace(target, path)
        library.hide_extension(path)
        repaired = file_hash(path)
        report["warnings"].extend(warnings)
        repair_history.remember(check, before, report, initial, tags,
                                recovered=bool(remux and rule.get("chapters")))
        trashed = library.finish_originals(backup, report, lambda: (
            file_hash(backup) == original and library.media_stamp(path) == verified),
            keep="Kept in M4B Originals" if maintenance else "")
        return dict(summary, status="verified", backup=None if trashed else str(backup),
                    packet_sha256=check, repaired_sha256=repaired, report=report)
