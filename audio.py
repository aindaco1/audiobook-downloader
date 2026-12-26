"""Use the same validation for local files and staged downloads."""
from contextlib import contextmanager
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
import time

import requests

from net import Problem, Stalled
from progress import Transfer
import archive_org
import golden
import library
from library import destination
from select_books import full_title, valid_subtitle
import shelf


class InvalidAudio(Problem):
    pass


def recording_title(metadata):
    return full_title(metadata.get("title") or metadata.get("album") or "", metadata.get("subtitle"))


def require_probe():
    if not shutil.which("ffprobe"):
        raise Problem("Install FFmpeg to check or save audio. On macOS run brew install ffmpeg.")


def gapless_samples(value):
    """Read the AAC encoder delay, end padding and playable sample count."""
    fields = value.split()
    if len(fields) >= 4 and all(re.fullmatch("[0-9a-fA-F]{8,16}", s) for s in fields[1:4]):
        delay, padding, samples = (int(s, 16) for s in fields[1:4])
        if delay and samples:
            return delay, padding, samples


def padded_clock(gapless, rate, first, last, end):
    """A Nero index on the padded AAC clock must agree at both ends to the sample."""
    delay, _, samples = gapless
    return (round(first * rate) == delay and round(end * rate) == delay + sum(gapless)
            and last < (delay + samples) / rate)


def playback_timing(stream, tags, duration, chapters):
    # Unedited Nero files include encoder delay and padding in the stream duration.
    gapless = gapless_samples(tags.get("itunsmpb", ""))
    rate = int(stream.get("sample_rate", 0))
    # Some Nero HE-AAC files count packets at the core rate, but express
    # decoder delay at twice that rate. A remux makes this delay an MP4 edit.
    if (gapless and stream.get("profile") in ("HE-AAC", "HE-AACv2")
            and stream["codec_name"] == "aac" and rate and rate % 2 == 0
            and stream.get("time_base") == f"1/{rate // 2}"
            and gapless[0] == 2 * stream.get("start_pts", 0)
            and sum(gapless) == stream.get("duration_ts")):
        return round((2 * sum(gapless) - gapless[0]) / rate, 6), 0
    if gapless and stream["codec_name"] == "aac" and rate and stream.get("time_base") == f"1/{rate}":
        delay, padding, samples = gapless
        if delay == stream.get("start_pts") and sum(gapless) == stream.get("duration_ts"):
            playable = round(samples / rate, 6)
            if chapters and padded_clock(gapless, rate, float(chapters[0]["start_time"]),
                                         float(chapters[-1]["start_time"]), float(chapters[-1]["end_time"])):
                return playable, float(chapters[0]["start_time"])
            return playable, 0
    return duration, 0


def audiobook_tags(path):
    """ffprobe can omit the MP4 ©nrt and ©pub fields. Never assume composer means narrator."""
    if not shutil.which("exiftool"):
        from mutagen.mp4 import MP4
        from mutagen import MutagenError
        try:
            tags = MP4(path)
            return {label: tags[key][0] for key, label in
                    [("©nrt", "Narrator"), ("©pub", "Publisher"), ("©day", "ReleaseDate")] if tags.get(key)}
        except (MutagenError, OSError, ValueError):
            return {}
    try:
        result = subprocess.run(["exiftool", "-j", "-ItemList:Narrator", "-ItemList:Publisher",
                                 "-ItemList:ReleaseDate", str(path)], capture_output=True,
                                timeout=15, check=True)
        return json.loads(result.stdout)[0]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return {}


def verify_stored_audio(path, expected, played):
    """MP4 edit lists can omit real packets from the playback timeline."""
    source = ["-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-ignore_editlist", "1", "-i", str(path)]
    probe = subprocess.run(["ffprobe", *source, "-select_streams", "a:0", "-count_packets",
                            "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0"], capture_output=True)
    count = probe.stdout.strip()
    if probe.returncode or probe.stderr.strip() or count != str(expected).encode():
        actual = int(count) if count.isdigit() else played
        raise InvalidAudio(f"Incomplete audio stream. Read {actual} of {expected} packets. Try another recording.")
    if not shutil.which("ffmpeg"):
        raise InvalidAudio("Install FFmpeg to verify this edited audio stream.")
    decode = subprocess.run(["ffmpeg", "-nostdin", "-xerror", *source, "-map", "0:a:0", "-f", "null", "-"],
                            capture_output=True)
    if decode.returncode or decode.stderr.strip():
        raise InvalidAudio("Could not decode the complete audio stream. Try another recording.")


def inspect(path, *, full=False, ignore_edits=False):
    require_probe()
    path = Path(path).resolve()
    if not path.is_file():
        raise Problem(f"File does not exist: {path}")
    edits = ["-ignore_editlist", "1"] if ignore_edits else []
    result = subprocess.run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                             "-f", "mov", *edits, "-count_packets", "-show_format", "-show_streams",
                             "-show_chapters", "-of", "json", str(path)], capture_output=True)
    if result.returncode or result.stderr.strip():
        raise InvalidAudio("Invalid, incomplete or unreadable MP4 audio.")
    data = json.loads(result.stdout)
    streams = data["streams"]
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not audio or not int(audio.get("nb_read_packets", 0)):
        raise InvalidAudio("No readable audio stream.")
    if full and not audio.get("nb_frames", "").isdigit():
        raise InvalidAudio("No packet count to verify. File kept.")
    if audio.get("nb_frames", "").isdigit() and (full or int(audio["nb_read_packets"]) < int(audio["nb_frames"]) - 1):
        verify_stored_audio(path, int(audio["nb_frames"]), int(audio["nb_read_packets"]))
    if any(s["codec_type"] == "video" and not s["disposition"]["attached_pic"] for s in streams):
        raise InvalidAudio("Expected an audiobook, found a video track.")
    duration = float(audio.get("duration") or data["format"].get("duration") or 0)
    if not math.isfinite(duration) or duration <= 0:
        raise InvalidAudio("Invalid audio duration.")
    tags = {k.casefold(): v.strip() for source in (audio, data["format"])
            for k, v in source.get("tags", {}).items()}
    for field in ("title", "album"):
        if tags.get(field):
            tags[field] = full_title(tags[field])
    markers = data.get("chapters", [])
    encoded = duration
    duration, origin = playback_timing(audio, tags, encoded, markers)
    from book_metadata import english_line, work
    from select_books import language
    stream_language = audio.get("tags", {}).get("language")
    if not language(stream_language):
        stream_language = None
    extra = audiobook_tags(path)
    metadata = {"title": tags.get("title"), "author": tags.get("artist") or tags.get("author")
                or tags.get("album_artist"), "album": tags.get("album"), "date": tags.get("date") or extra.get("ReleaseDate"),
                "narrator": extra.get("Narrator") or tags.get("narrator") or tags.get("read_by"),
                "publisher": extra.get("Publisher") or tags.get("publisher"),
                "language": stream_language or language(tags.get("language")) or None,
                "cover": any(s["disposition"]["attached_pic"] for s in streams)}
    warnings = ["Unknown or missing " + name for name, value in metadata.items() if not value]
    if valid_subtitle(tags.get("subtitle")):
        metadata["subtitle"] = tags["subtitle"]
    comment = tags.get("comment")
    if comment and not english_line(comment):
        warnings.append("Missing English description")
    elif comment and (comment == tags.get("logline") or
                    comment == (work(recording_title(metadata), metadata["author"]) or {}).get("logline")):
        metadata["comment"] = comment
    elif not comment:
        warnings.append("Unknown or missing comment")
    if metadata["date"] and metadata["date"] == tags.get("original year"):
        metadata["published"] = True
    warning = tags.get("source warning") or tags.get("comment", "")
    if warning.startswith("Source MP3s contain damaged frames"):
        warnings.append(warning)
    chapters = []
    last = 0
    for i, ch in enumerate(markers, 1):
        start, end = float(ch["start_time"]), float(ch["end_time"])
        if origin:
            start = round(start - origin, 6)
            end = duration if i == len(markers) else round(end - origin, 6)
        elif i == len(markers) and duration < encoded and duration < end and abs(end - encoded) <= .001:
            end = duration
        name = ch.get("tags", {}).get("title", "").strip()
        if start < last - .1 or end <= start or end > duration + 1:
            warnings.append(f"Chapter {i} overlaps or has invalid timing")
        if start > last + 1:
            warnings.append(f"Gap before chapter {i} ({start-last:.1f}s)")
        if not name:
            warnings.append(f"Chapter {i} has no title")
        chapters.append({"title": name, "start": start, "end": end})
        last = end
    if not chapters:
        warnings.append("No embedded chapters")
    elif duration - last > 1:
        warnings.append(f"Unmarked tail ({duration-last:.1f}s)")
    else:
        from chapters import quality
        if reason := quality(dict(chapters=chapters, duration=duration)):
            warnings.append(reason + ". Check spoken headings.")
    return {"duration": duration, "codec": audio["codec_name"], "channels": audio["channels"],
            "kbps": round(int(audio.get("bit_rate", 0)) / 1000) or None,
            "stream_language": stream_language, "metadata": metadata, "chapters": chapters, "warnings": warnings}


@contextmanager
def direct(client, book, directory, progress):
    with tempfile.TemporaryDirectory(dir=directory, prefix=".m4b-") as temp:
        temporary = Path(temp) / "audio.part"
        checkpoint = None
        if book.soul:
            import soulseek
            if getattr(client, "workspace", None) and directory == library.staging():
                soulseek.download(book, temporary, progress, directory, shared=True)
            else:
                soulseek.download(book, temporary, progress, directory)
        else:
            checkpoint = receive(client, book, temporary, progress)
        yield temporary
        if checkpoint:
            # Publication or retention has taken ownership of the complete file.
            checkpoint.unlink(missing_ok=True)
            checkpoint.with_suffix(".json").unlink(missing_ok=True)


def receive(client, book, temporary, progress, *, part=False):
    """Retain partial HTTP files only for a queued app job, keyed to this exact media path."""
    import hashlib
    provider = golden if book.golden else shelf
    if book.archive:
        book = archive_org.refresh(client, book)
        provider = archive_org
    cache = getattr(client, "workspace", None)
    if not cache:
        stream(client, provider, book, temporary, progress, part)
        if book.archive:
            archive_org.verify(book, temporary)
        return
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
    if cache.is_symlink():
        raise Problem("Unsafe transfer directory.")
    key = hashlib.sha256(json.dumps([book.archive or book.golden, book.path, book.size]).encode()).hexdigest()
    path = cache / (key + ".part")
    marker = path.with_suffix(".json")
    for item in (path, marker):
        if item.is_symlink() or (item.exists() and (not item.is_file() or item.stat().st_nlink != 1)):
            raise Problem("Unsafe partial download.")
    from preferences import read
    meta = read(marker, {})
    if not (path.exists() and meta.get("complete") and path.stat().st_size == meta.get("length")):
        stream(client, provider, book, path, progress, part, marker, meta)
    if book.archive:
        try:
            archive_org.verify(book, path)
        except Problem:
            # A bad complete checkpoint would otherwise fail every retry.
            marker.unlink(missing_ok=True)
            raise
    # Keep the checkpoint across cancellation of verification or conversion.
    with path.open("rb") as src, temporary.open("xb") as dst:
        shutil.copyfileobj(src, dst, 1024 * 1024)
    return path


def stream(client, provider, book, path, progress, part, marker=None, meta=None):
    meta = meta or {}
    offset = path.stat().st_size if marker and path.exists() else 0
    validator = meta.get("validator")
    if not (validator and 0 < offset < meta.get("length", 0)):
        offset = 0
    try:
        client.media_range = (offset, validator) if offset else None
        try:
            response = provider.open_file(client, book, "GET", part=part)
        finally:
            client.media_range = None
        with response:
            length = int(response.headers["Content-Length"])
            if getattr(response, "status_code", 200) == 206:
                if (not offset or offset + length != meta["length"] or (book.size and book.size != meta["length"])
                        or response.headers.get("Content-Range") != f"bytes {offset}-{offset+length-1}/{meta['length']}"):
                    raise Problem("The server returned the wrong range of audio.")
                field = "ETag" if validator.startswith('"') else "Last-Modified"
                if response.headers.get(field, validator) != validator:
                    raise Problem("The source changed during resume.")
            else:
                # The origin ignored Range or rejected If-Range. Never splice two versions.
                offset = 0
            expected = offset + length
            if shutil.disk_usage(path.parent).free < length:
                raise Problem("Insufficient space for this transfer.")
            with path.open("ab" if offset else "wb" if marker else "xb") as out:
                if marker:
                    tag = response.headers.get("ETag", "")
                    if not tag.startswith('"'):
                        tag = response.headers.get("Last-Modified")
                    meta = dict(length=expected, validator=tag or (validator if offset else None))
                    marker.write_text(json.dumps(meta))
                last = 0
                start = time.monotonic()
                for chunk in response.iter_content(256 * 1024):
                    out.write(chunk)
                    if out.tell() > expected:
                        raise Problem("Received more data than expected.")
                    now = time.monotonic()
                    if now - last >= .25 or out.tell() == expected:
                        progress(Transfer(out.tell(), expected, (out.tell() - offset) / max(.001, now-start)))
                        last = now
                if out.tell() != expected:
                    raise Stalled("Incomplete transfer.")
            if marker:
                marker.write_text(json.dumps(dict(meta, complete=True)))
    except requests.RequestException:
        raise Stalled("Transfer interrupted.") from None


def download(client, book, directory=None, progress=lambda message: None, *, validate=None, check=None,
             artwork=False, metadata=False, names=False):
    client.transfer_book = book
    require_probe()
    dest = destination(book, directory)
    if dest.exists() or dest.is_symlink():
        raise Problem(f"Already exists: {dest.name}. Choose another directory with --output.")
    # Keep partial transfers outside the library and resume earlier Desktop jobs.
    staging = library.staging() if directory is None else dest.parent
    library.prepare(staging)
    if book.parts:
        library.prepare(dest.parent)
        from join_audio import assemble
        return assemble(client, book, dest, progress, artwork=artwork, metadata=metadata, names=names)
    if book.shelf or book.soul or book.archive or (book.golden and book.direct):
        transfer = direct(client, book, staging, progress)
    elif book.magnet and len(book.files) <= 1:
        import peer
        transfer = peer.transfer(book.release, staging, progress)
    else:
        raise Problem("No single-file download here. Use L to copy an available link.")
    with transfer as temporary:
        progress("Verifying audio and chapters…")
        try:
            report = inspect(temporary)
        except (Problem, OSError) as exc:
            # An automatic alternate must still pass the separate identity check.
            if validate or not temporary.is_file() or not temporary.stat().st_size:
                raise
            from recovery import retain
            failure = retain(client, book, directory, temporary, exc)
        else:
            if check:
                check(book, report)
            if validate:
                validate(temporary, report)
            dest = destination(book, directory, report["metadata"])
            library.prepare(dest.parent)
            publish(temporary, dest)
            return dest, report
    # The transport can now release its staging files, including torrent pieces.
    raise failure


def publish(temporary, dest):
    temporary.chmod(0o600)
    try:
        os.link(temporary, dest)
    except FileExistsError:
        raise Problem(f"Already exists: {dest.name}. No files replaced.") from None
    library.hide_extension(dest)
