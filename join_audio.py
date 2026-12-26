"""Build one chaptered 128 kbps AAC audiobook from ordered audio tracks."""
import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

from mutagen import MutagenError
from mutagen.aac import AAC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover

import audio
import book_metadata
import chapters as chapter_names
import covers
import duplicate_tracks
import library
import golden
import mp3_repair
import repair
import repair_history
import silence
import soulseek
from net import API, FILES, Problem
from progress import Stage, Transfer
from select_books import Book, HASH, edition_title, language, norm


def tracks(client, book):
    if not HASH.fullmatch(book.shelf) or not 2 <= book.parts <= 255 or not book.size:
        raise Problem("Incomplete multi-file listing.")
    data = client.read(API + "/chapters?hash=" + book.shelf, as_json=True)
    rows = data.get("tracks")
    if not isinstance(rows, list) or len(rows) != book.parts:
        raise Problem("Track count differs from the shelf listing.")
    paths = []
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            raise Problem("Missing track URL.")
        url = urlsplit(row.get("url", ""))
        name = unquote(url.path[1:])
        path = PurePosixPath(name)
        if (url.scheme + "://" + url.netloc != FILES or url.query or url.fragment or
                not url.path.startswith("/") or path.is_absolute() or ".." in path.parts or
                path.suffix.lower() != ".mp3" or row.get("name") != path.name or
                (paths and path.parent != paths[0].parent)):
            raise Problem("Expected MP3 tracks in a single shelf folder.")
        paths.append(path)
    check_order(paths)
    return paths


def check_order(paths):
    # Verify the sequence supplied by the player. Never rely on lexicographic order.
    if len({p.parent for p in paths}) != 1:
        raise Problem("Expected MP3 tracks in a single folder.")
    tokens = [re.split(r"(\d+)", norm(p.stem)) for p in paths]
    if len({len(row) for row in tokens}) != 1:
        raise Problem("Inconsistent track names. Check the edition manually.")
    changing = [col for col in zip(*tokens) if len(set(col)) > 1]
    if (len(changing) != 1 or not all(n.isdecimal() and len(n) <= 6 for n in changing[0])
            or [int(n) for n in changing[0]] != list(range(1, len(paths) + 1))):
        raise Problem("Missing, duplicate or ambiguous track numbers. No files joined.")


def download_parts(client, book, folder, progress, peer_tracks=None):
    if peer_tracks:
        from soulseek_pool import request
        progress("Checking the complete Soulseek folder…")
        asyncio.run(request(book, progress))
        paths = peer_tracks
    else:
        paths = golden.tracks(client, book) if book.golden else tracks(client, book)
    if len(paths) != book.parts:
        raise Problem("Track count changed. Search again.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    files = []
    start = time.monotonic()
    done = 0
    for i, path in enumerate(paths, 1):
        target = folder / f"{i:03}.{book.track_format}"
        def update(item):
            if not isinstance(item, Transfer):
                progress(item)
                return
            if not book.size:
                progress(Stage(f"Downloading track {i} of {book.parts}", (i-1 + item.fraction) / book.parts))
                return
            total = done + item.done
            if total > book.size:
                raise Problem("Tracks exceed the listed size.")
            progress(Transfer(total, book.size, total / max(.001, time.monotonic() - start), item.peers, item.idle))
        if peer_tracks:
            progress(f"Downloading track {i} of {book.parts} from Soulseek…")
            soulseek.download_track(client, path, target, update)
        else:
            audio.receive(client, Book(target.name, path=str(path), golden=book.golden), target, update, part=True)
        done += target.stat().st_size
        files.append(target)
    if book.size and done != book.size:
        raise Problem("Combined size differs from the source listing.")
    return files


def fingerprint(files):
    return hashlib.sha256(b"".join(bytes.fromhex(repair.file_hash(path)) for path in files)).hexdigest()


def grouped_numbers(tracks, groups):
    """A verified group retains the number of its first original track."""
    if (not isinstance(groups, list) or len(groups) != len(tracks)
            or not all(type(n) is int and n > 0 for n in groups)):
        return False
    start, total = 1, sum(groups)
    for track, count in zip(tracks, groups):
        number = str(track.get("TRCK"))
        if (not re.fullmatch(rf"0*{start}/0*{total}", number) or not track.get("TALB")
                or str(track.get("TIT2")) != f"{number} - {track['TALB']}"):
            return False
        start += count
    return True


def decode(files, pcm, progress, damaged=(), *, recover=True, reconstructed=None, groups=None):
    """Decode independent tracks separately unless exact overlaps prove a continuous stream."""
    if not 2 <= len(files) <= 255 or not shutil.which("ffmpeg"):
        raise Problem("Joining requires FFmpeg and 2–255 ordered tracks.")
    reader, demuxer = {".mp3": (MP3, "mp3"), ".m4b": (MP4, "mov"),
                       ".m4a": (MP4, "mov"), ".aac": (AAC, "aac")}[files[0].suffix.lower()]
    try:
        tracks = [reader(f) for f in files]
    except MutagenError as exc:
        raise Problem("Unreadable audio track. Originals retained.") from exc
    rates = {t.info.sample_rate for t in tracks}
    layouts = {t.info.channels for t in tracks}
    if not layouts <= {1, 2} or min(rates) <= 0:
        raise Problem("Expected mono or stereo tracks with valid sample rates.")
    rate, channels = max(rates), max(layouts)
    if len(rates) > 1 and rate not in (44100, 48000):
        rate = 48000 if rate > 44100 else 44100
    for key in ("©alb", "©ART") if reader is MP4 else ("TALB", "TPE1"):
        if len({norm(str(t[key])) for t in tracks if t.get(key)}) > 1:
            raise Problem("Conflicting album or artist tags. No files joined.")
    with tempfile.TemporaryDirectory(dir=pcm.parent) as scratch:
        continuous = Path(scratch) / "continuous.mp3"
        joined = None
        if reader is MP3 and recover and not damaged and not reconstructed:
            joined = mp3_repair.stitch(files, tracks, continuous)
            if joined:
                rate, channels = tracks[0].info.sample_rate, tracks[0].info.channels
        grouped = reader is MP3 and grouped_numbers(tracks, groups)
        for i, track in enumerate(tracks, 1):
            if reader is MP4:
                index, total = (track.get("trkn") or [(0, 0)])[0]
            else:
                match = re.fullmatch(r"(\d+)(?:/(\d+))?", str(track.get("TRCK")))
                index, total = (int(match[1]), int(match[2] or 0)) if match else (0, 0)
            if not grouped and not joined and (index not in (0, i) or total not in (0, len(tracks))):
                raise Problem("File order conflicts with embedded track numbers.")
        required = sum(t.info.length for t in tracks) * (channels * rate * 3 + 16_000)
        if shutil.disk_usage(pcm.parent).free < required * 1.1 + 512_000_000:
            raise Problem("Insufficient space for the temporary audio and AAC M4B.")
        repeats = dict(duplicate_tracks.repeated(files, tracks, demuxer, progress))
        if repeats:
            pairs = ", ".join(f"{i} matches {j}" for i, j in sorted(repeats.items())[:10])
            raise Problem(f"Possible repeated audio between tracks ({pairs}). No files joined. Originals retained.")
        if joined:
            offsets, padding = joined
            run_ffmpeg(["-f", "mp3", "-i", str(continuous), "-map", "0:a:0", "-f", "s24le", str(pcm)],
                       offsets[-1] / rate, "Decoding overlapping MP3 tracks", progress)
            with pcm.open("rb") as stream:
                if stream.seek(0, os.SEEK_END) != offsets[-1] * channels * 3:
                    raise Problem("Rejoined MP3 sample count differs. Originals retained.")
                if padding:
                    stream.seek(-4 * 576 * channels * 3, os.SEEK_END)
                    if any(stream.read()):
                        raise Problem("Incomplete MP3 tail contains audio. Originals retained.")
            duplicate_tracks.check_pcm(pcm, offsets, channels)
            return rate, channels, offsets, tracks, list(range(1, len(files)+1))
    offsets = [0]
    repaired = []
    with pcm.open("xb", buffering=0) as stream:
        for i, f in enumerate(files, 1):
            info = tracks[i-1].info
            convert = ["-ar", str(rate)] if info.sample_rate != rate else []
            if info.channels != channels:
                convert += ["-af", "pan=stereo|c0=c0|c1=c0"]
            action = "Converting" if convert else "Decoding"
            progress(Stage(f"{action} track {i} of {len(files)}", (i-1)/len(files)))
            strict = [] if i in damaged else ["-xerror"]
            def attempt(path, decoder=()):
                stream.seek(offsets[-1] * 3 * channels)
                stream.truncate()
                proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *strict, "-protocol_whitelist", "file",
                                       *decoder, "-f", demuxer, "-i", str(path), "-map", "0:a:0", *convert, "-f", "s24le", "-"],
                                      stdout=stream, stderr=subprocess.PIPE)
                end, extra = divmod(stream.tell(), 3 * channels)
                if not (proc.returncode or (proc.stderr and strict) or extra or end <= offsets[-1]):
                    return end

            expected = (reconstructed or {}).get(str(i))
            end = None if expected else attempt(f)
            if end is None and reader is MP3 and (recover or expected) and strict:
                progress(f"Checking track {i} for recoverable frame damage…")
                fixed = pcm.parent / f"restored-{i}.mp3"
                frames, cut = mp3_repair.scan(f, info, restored=fixed)
                if cut:
                    fixed = corrected_tracks(files, pcm.parent, [(i, *cut)])[i-1]
                if expected and (not fixed.is_file() or repair.file_hash(fixed) != expected):
                    raise Problem("Reconstructed track differs from the verified repair. Originals retained.")
                count = mp3_repair.scan(fixed, info)[0] if fixed.is_file() else 0
                if count and (not frames or frames == count):
                    progress(f"Repairing track {i} on a temporary copy · checking audio…")
                    if info.encoder_info == "FhG" and info.version == 1:
                        # Both decoders must recover the indexed sample count. The
                        # first VBRI frame is an index and carries no audio.
                        samples = round((count - 1) * 1152 * rate / info.sample_rate)
                        for decoder in ("mp3", "mp3float"):
                            end = attempt(fixed, ("-c:a", decoder))
                            if end is None or abs(end - offsets[-1] - samples) > 1:
                                raise Problem("Repaired track failed sample verification. Originals retained.")
                    else:
                        end = attempt(fixed)
                    repaired.append(i)
            if end is None:
                raise Problem(f"Could not decode track {i} cleanly. Originals retained.")
            offsets.append(end)
    duplicate_tracks.check_pcm(pcm, offsets, channels)
    return rate, channels, offsets, tracks, repaired


def scene_titles(tracks):
    """Use a complete, ordered set of ID3 act and scene headings at the track starts."""
    from speech_check import number
    titles = []
    previous = (0, 0, "")
    for i, track in enumerate(tracks, 1):
        heading = re.fullmatch(r"(?:(\d+)\s*[-–—]\s*)?(?:Act (\d+|[ivxl]+)[, ]+Scene (\d+|[ivxl]+)([ab]?)|Epilogue)",
                               str(track.get("TIT2") or "").strip(), re.I)
        if not heading or (heading[1] and int(heading[1]) != i):
            return
        if heading[2] is None:
            return titles + ["Epilogue"] if titles and i == len(tracks) else None
        act, scene = number(heading[2]), number(heading[3])
        suffix = heading[4].lower()
        if not act or not scene or (act, scene, suffix) <= previous:
            return
        previous = act, scene, suffix
        titles.append(f"Act {act}, Scene {scene}{suffix}")
    return titles or None


def chapter_plan(rate, offsets, rule, reports=(), tracks=()):
    if rule:
        marks = [(offsets[i-1] / rate + seconds, label) for i, seconds, label in rule["markers"]]
    elif reports:
        marks = []
        for i, report in enumerate(reports):
            start = offsets[i] / rate
            local = report["chapters"]
            if not local or local[0]["start"] > 0:
                marks.append((start, f"Chapter {len(marks)+1}"))
            for chapter in local:
                title = chapter["title"]
                if chapter_names.generic(title):
                    title = f"Chapter {len(marks)+1}"
                marks.append((start + chapter["start"], title))
    else:
        titles = scene_titles(tracks) if len(tracks) == len(offsets) - 1 else None
        marks = [(samples / rate, titles[i] if titles else f"Chapter {i+1}") for i, samples in enumerate(offsets[:-1])]
    chapters = repair.timed_chapters(marks, offsets[-1] / rate)
    chapter_names.normalize(chapters)
    return chapters


def run_ffmpeg(args, duration, label, progress, metadata=None):
    """Read FFmpeg's elapsed media time while encoding or verifying long books."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-progress", "pipe:1", *args]
    progress(Stage(label, 0))
    with tempfile.TemporaryFile() as stdin:
        if metadata:
            stdin.write(metadata)
            stdin.seek(0)
        with subprocess.Popen(cmd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              text=True) as proc:
            try:
                for line in proc.stdout:
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us" and value.isdecimal():
                        progress(Stage(label, min(1, int(value) / (duration * 1e6))))
            except BaseException:
                proc.kill()
                raise
            if proc.wait():
                raise Problem(f"{label} failed. Originals retained.")


def aac_options():
    encoders = subprocess.check_output(["ffmpeg", "-v", "quiet", "-encoders"], text=True)
    # AudioToolbox can hold the target bitrate even for mono speech.
    if " aac_at " in encoders:
        return ["-c:a", "aac_at", "-aac_at_mode", "cbr", "-aac_at_quality", "2"]
    return ["-c:a", "aac"]


def encode(pcm, target, rate, channels, chapters, language, progress):
    output_rate = rate if rate in (44100, 48000) else 44100
    clock, _ = repair.chapter_clock(output_rate, chapters[-1]["end"])
    cmd = ["-f", "s24le",
           "-ar", str(rate), "-ac", str(channels), "-i", str(pcm), "-f", "ffmetadata", "-i", "pipe:0",
           "-map", "0:a", "-map_chapters", "1", "-movie_timescale", str(clock),
           *aac_options(), "-b:a", "128k", "-ar", str(output_rate), "-metadata:s:a:0", "language=" + language,
           "-f", "ipod", str(target)]
    run_ffmpeg(cmd, chapters[-1]["end"], "Encoding 128 kbps AAC", progress,
               repair.chapter_metadata(chapters))
    return output_rate


def rules():
    return json.loads(Path(__file__).with_name("joins.json").read_text())


def track_credits(track):
    if isinstance(track, MP4):
        return book_metadata.first(track, "©alb"), book_metadata.first(track, "©ART") or book_metadata.first(track, "aART")
    return str(track.get("TALB") or ""), str(track.get("TPE1") or track.get("TPE2") or "")


def album_credits(book, tracks, tags, album, artist):
    """Strip listing labels only when the source tracks corroborate the book."""
    listed = edition_title(book)
    author = library.confirmed_author(book.author, artist)
    credits = {(norm(a), norm(by)) for a, by in map(track_credits, tracks)}
    if not norm(album) or not norm(author) or credits != {(norm(album), norm(artist))}:
        return listed, book.author or artist
    if norm(book_metadata.undated_listing(listed)) == norm(album):
        return album, author
    prefix = book_metadata.SERIES_TITLE.fullmatch(listed)
    if prefix and book_metadata.compatible_series(tags, prefix):
        series, position, short = prefix.groups()
        if book_metadata.series_title_matches(album, short):
            tags[book_metadata.FREE+"SERIES"] = [series.encode()]
            tags[book_metadata.FREE+"SERIES-PART"] = [position.encode()]
            return album, author
    return listed, author


def comment_reader(tracks):
    """Some tape transfers repeat only a reading credit in the ID3 comment."""
    reader = None
    for track in tracks:
        if not track.tags:
            return
        names = {m[1] for frame in track.tags.getall("COMM") for line in frame.text
                 if (m := book_metadata.READ_BY.fullmatch(line.strip()))}
        if len(names) != 1 or (reader and reader not in names):
            return
        reader = names.pop()
    return reader


def tags_for(book, tracks, rule, cover=None):
    first = tracks[0]
    album, artist = track_credits(first)
    if isinstance(first, MP4):
        fields = ("©ART", "aART", "©pub", "©day", "©gen", "covr", "desc", "ldes",
                  book_metadata.ORIGINAL_GENRE, *chapter_names.ID_FIELDS)
        tags = {k: first[k] for k in first if k in fields or
                (k.startswith("----:") and norm(k.rsplit(":", 1)[1]) in book_metadata.BOOK_FIELDS)}
        readers = [v for track in tracks for v in track.get("©nrt", [])]
        if readers:
            tags["©nrt"] = readers
        title, author = album_credits(book, tracks, tags, album, artist)
        return repair.normalize(tags, title=title, author=author, reader=book.narrator)
    title = rule.get("title") or album or book.title
    author = rule.get("author") or artist or book.author
    readers = [name for track in tracks if track.tags for frame in track.tags.getall("TXXX")
               if norm(frame.desc) in ("narrator", "narrators", "read by") for name in frame.text]
    values = {"©nam": title, "©alb": title, "©ART": author, "aART": author,
              "©day": rule.get("year") or first.get("TDOR") or first.get("TDRC"),
              "©pub": rule.get("publisher") or first.get("TPUB"),
              "©nrt": rule.get("narrator") or book.narrator
              or book_metadata.narrators(readers) or comment_reader(tracks)}
    tags = {key: [str(value)] for key, value in values.items() if value}
    if rule.get("genre") or first.get("TCON"):
        tags["©gen"] = [rule["genre"]] if rule.get("genre") else first["TCON"].genres
    if first.tags:
        for frame in first.tags.getall("TXXX"):
            if key := book_metadata.BOOK_FIELDS.get(norm(frame.desc)):
                values = book_metadata.subtitle_values(frame.text) if key == "SUBTITLE" else frame.text
                if values:
                    tags.setdefault(book_metadata.FREE+key, [str(v).encode() for v in values])
    if first.get("TIT3"):
        tags.setdefault(book_metadata.FREE+"SUBTITLE", [str(first["TIT3"]).encode()])
    if rule.get("damaged"):
        warning = "Source MP3s contain damaged frames. " + rule.get("damage_note", "Some speech may be missing.")
        tags[book_metadata.WARNING] = [warning.encode()]
    if cover:
        tags["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
    else:
        for pic in first.tags.getall("APIC") if first.tags else ():
            if pic.mime in ("image/jpeg", "image/png") or (
                    pic.mime.lower() == "image/jpg" and pic.data.startswith(b"\xff\xd8\xff")):
                fmt = MP4Cover.FORMAT_PNG if pic.mime == "image/png" else MP4Cover.FORMAT_JPEG
                tags["covr"] = [MP4Cover(pic.data, imageformat=fmt)]
                break
    title, author = album_credits(book, tracks, tags, title, author)
    return repair.normalize(tags, title=title, author=author)


def finalize(target, tags, chapters, rate, channels, language, progress):
    progress("Verifying metadata, artwork and both chapter indexes…")
    repair.write_tags(target, tags)
    info = audio.inspect(target)
    stream = MP4(target)
    # AAC may pad the final frame. The two chapter tables must keep the source times.
    if (info["codec"] != "aac" or info["channels"] != channels or stream.tags != tags
            or stream.info.sample_rate != rate or not info["kbps"]
            or abs(info["duration"] - chapters[-1]["end"]) > 1024/rate + .001
            or (language != "und" and info["stream_language"] != language)):
        raise Problem("Joined audio or metadata failed verification. Originals retained.")
    repair.verify_chapters(target, info, chapters, True)
    run_ffmpeg(["-protocol_whitelist", "file", "-i", str(target), "-map", "0:a:0", "-f", "null", "-"],
               info["duration"], "Verifying audio", progress)
    return info


def listing(book):
    return next((r for r in rules().values() if matches_source(r, book)), None)


def review_join(target, report, tags, progress, *, artwork=False):
    """Review the encoded timeline once. A second AAC encode is never necessary."""
    initial = tags.copy()
    warnings = []
    remembered = repair_history.recall(tags, report, lambda: repair.packet_hash(target))
    plan = remembered or chapter_names.recover(target, tags, report, progress=progress)
    heard, _ = repair.spoken_review(target, report, tags, names=True, planned=bool(plan),
                                    listen=False, lookup=True, progress=progress, warnings=warnings, artwork=artwork)
    plan = plan or heard.get("chapters")
    markers = repair.chapter_plan(report, plan)
    book_metadata.audiobookshelf(tags, plan)
    if tags != initial or markers != report["chapters"]:
        copy = target.with_name("reviewed.m4b")
        remux = markers != report["chapters"]
        repair.write_copy(target, copy, tags, markers, None, remux)
        digest, checked = repair.verify(target, copy, tags, markers, None, report, remux)
        repair_history.remember(digest, report, checked, initial, tags, recovered=bool(plan and plan.get("starts")))
        target, report = copy, checked
    report["warnings"].extend(warnings)
    return target, report


def matches_source(rule, book):
    if book.golden:
        return bool(book.release and rule.get("golden") == book.release)
    return bool(book.shelf and rule.get("shelf") == book.shelf)


def corrected_tracks(files, root, edits):
    """Recheck each byte cut and apply it to a scratch copy only."""
    result = files.copy()
    for number, start, count in edits:
        source = files[number - 1]
        data = source.read_bytes()
        end = start + count
        # A repeated block or the incomplete last frame before an ID3v1 tag.
        duplicate = data[start:end] == data[end:end + count]
        fragment = count < 32 and data[start:start+2] == b"\xff\xfb" and (
            len(data) - end == 128 and data[end:end+3] == b"TAG")
        if not 0 <= start < end <= len(data) or not (duplicate or fragment):
            raise Problem("Source repair did not match. Originals retained.")
        copy = root / f"corrected-{number}.mp3"
        copy.write_bytes(data[:start] + data[end:])
        result[number - 1] = copy
    return result


def original_folder(dest, book):
    folder = library.originals(dest)
    name = f"{dest.stem} [{(book.shelf or book.release)[:12]}]"
    # Reuse verified MP3 sets from the original flat layout.
    if folder.parent == library.DESKTOP / "M4B Originals" and (folder.parent / name).is_dir():
        return folder.parent / name
    return folder / name


def keep_sources(client, book, backup, progress, peer_tracks):
    # Stage beside the originals so publishing the set never crosses volumes.
    library.prepare_originals(backup.parent)
    with tempfile.TemporaryDirectory(dir=backup.parent, prefix=".m4b-tracks-") as temp:
        folder = Path(temp) / "sources"
        downloaded = download_parts(client, book, folder, progress, peer_tracks)
        key = fingerprint(downloaded)
        (folder / "source.sha256").write_text(key + "\n")
        if backup.is_symlink() or backup.exists():
            raise Problem("Originals folder is occupied. No files replaced.")
        folder.rename(backup)
        return [backup / p.name for p in downloaded], key


def publish(target, dest):
    target.chmod(0o600)
    os.link(target, dest)  # exclusive even if another download finished during verification
    target.unlink()


def assemble(client, book, dest, progress, *, artwork=False, metadata=False, names=False):
    peer_tracks = soulseek.tracks(book) if book.soul else None
    if book.collection or not (peer_tracks or HASH.fullmatch(book.shelf) or
                               (book.golden and re.fullmatch(r"ga-[0-9a-f]{16}", book.release))):
        raise Problem("Only an individual book from a known source can be joined.")
    backup = original_folder(dest, book)
    if backup.parent.is_symlink() or backup.is_symlink():
        raise Problem("Choose a regular originals folder.")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".m4b-join-") as temp:
        root = Path(temp)
        reused = backup.exists()
        if reused:
            files = [backup / f"{i:03}.{book.track_format}" for i in range(1, book.parts+1)]
            if not (backup / "source.sha256").is_file() or any(p.is_symlink() or not p.is_file() for p in files):
                raise Problem("Incomplete or unrelated originals folder. No files changed.")
            key = fingerprint(files)
            if key != (backup / "source.sha256").read_text().strip():
                raise Problem("Originals changed. No files joined.")
        else:
            files, key = keep_sources(client, book, backup, progress, peer_tracks)
        rule = rules().get(key, {})
        if (rule and not matches_source(rule, book)) or (listing(book) and not rule):
            raise Problem("The recording changed. Its verified chapter map cannot be applied.")
        pcm, target = root / "audio.pcm", root / "joined.m4b"
        if rule.get("edits"):
            progress("Repairing verified source defects on temporary copies…")
        inputs = corrected_tracks(files, root, rule.get("edits", ()))
        private = book_metadata.work(edition_title(book), book.author) or {}
        groups = private.get("track_groups") if private.get("tracks_sha256") == key else None
        rate, channels, offsets, source_tags, repaired = decode(
            inputs, pcm, progress, rule.get("damaged", ()), recover=not rule,
            reconstructed=rule.get("reconstructed"), groups=groups)
        if fingerprint(files) != key:
            raise Problem("Tracks changed during processing. No files joined.")
        if rule.get("damaged") and repair.file_hash(pcm) != rule["pcm_sha256"]:
            raise Problem("Recovered samples differ from the checked recording. Originals retained.")
        reports = [audio.inspect(f) for f in files] if isinstance(source_tags[0], MP4) else []
        plan = chapter_plan(rate, offsets, rule, reports, source_tags)
        tags = tags_for(book, source_tags, rule)
        if reports:
            hints = [r["metadata"]["language"] or book_metadata.embedded_language(t)
                     for r, t in zip(reports, source_tags)]
        else:
            hints = [str(t.get("TLAN") or "") for t in source_tags]
        languages = set(filter(None, map(language, hints)))
        recorded = "mul" if len(languages) > 1 else next(iter(languages), "")
        code = book_metadata.tag_language(tags, recorded, rule.get("language"), book.lang) or "und"
        if metadata:
            progress("Checking publication and recording details…")
            tags = book_metadata.apply(tags, plan[-1]["end"], online=True, tracks_sha256=key)
            matched = chapter_names.enrich(tags, plan, plan[-1]["end"]) if names else None
        if artwork:
            image = covers.upgrade(tags, plan[-1]["end"], progress)
            if image:
                tags["covr"] = [image]
        if metadata:
            book_metadata.audiobookshelf(tags, matched)
        output_rate = encode(pcm, target, rate, channels, plan, code, progress)
        report = finalize(target, tags, plan, output_rate, channels, code, progress)
        if metadata and names and not rule and not matched and report["duration"] >= 300:
            target, report = review_join(target, report, tags, progress, artwork=artwork)
            plan = report["chapters"]
        if metadata:
            report["warnings"].extend(book_metadata.field_warnings(tags))
        if metadata and (trim := silence.plan(target, report, plan, progress)):
            shorter = root / "trimmed.m4b"
            edited = repair.trimmed_copy(target, shorter, tags, plan, None, report, trim, progress)
            if edited:
                edited["warnings"].extend(w for w in report["warnings"] if w not in edited["warnings"])
                target, report = shorter, edited
            else:
                report["warnings"].append(repair.TRIM_SKIPPED)
        verified = library.media_stamp(target)
        publish(target, dest)
        library.hide_extension(dest)
        def unchanged():
            marker = backup / "source.sha256"
            return (set(backup.iterdir()) == {*files, marker}
                    and all(not p.is_symlink() and p.is_file() for p in [*files, marker])
                    and marker.read_text().strip() == key and fingerprint(files) == key
                    and library.media_stamp(dest) == verified)

        keep = "Kept existing source tracks" if reused else ""
        if repaired:
            label = "track" if len(repaired) == 1 else "tracks"
            keep = f"Kept source tracks · Repaired MP3 {label} " + ", ".join(map(str, repaired))
        elif groups or rule.get("edits") or rule.get("damaged"):
            keep = "Kept source tracks after audio repair"
        library.finish_originals(backup, report, unchanged, keep=keep)
        return dest, report
