"""Exercise the packaged engine offline with two generated MP3s and private test state."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(app, home):
    os.environ.update(M4B_HOME=str(home), M4B_CACHE=str(home/"Cache"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mutagen.mp4 import MP4
    from book_metadata import FREE, LANGUAGE
    import join_audio
    import library
    from select_books import Book

    resources = app/"Contents/Resources"
    engine = resources/"BookEngine/BookEngine"
    env = dict(os.environ, PATH=f"{resources}/Media/bin:/usr/bin:/bin:/usr/sbin:/sbin")

    def run(action, **fields):
        output = subprocess.check_output([engine], text=True, env=env, timeout=60,
                                         input=json.dumps(dict(action=action, **fields)) + "\n")
        return json.loads(output.splitlines()[-1])

    archive = home / "Backups"
    archive.mkdir()
    (home/"settings.json").write_text(json.dumps(dict(download=str(home/"Books"), originals=str(archive),
                                                   artwork=False, sharing=False, names=False)))
    settings = run("settings")["settings"]
    assert settings["originals"] == str(archive)
    assert settings["wishlistIntervalHours"] == 12 and not settings["wishlistAutoCheck"]
    line = "Two stranded pilots have one orbit to find their way home."
    (home/"book-metadata.json").write_text(json.dumps([
        dict(title="Orbit", author="A. Writer", year=1981, logline=line, series="Flight", position=1.5)]))
    assert run("diagnostics")["message"] == "Ready"
    book = Book("1981 - Orbit", "A. Writer", narrator="Jo Ward & Mia Lee", parts=2, release="ga-" + "b"*16,
                golden="https://example.invalid/orbit/")
    dest = library.destination(book)
    sources = join_audio.original_folder(dest, book)
    assert sources.parent == archive / book.author
    sources.mkdir(parents=True)
    tracks = [sources/f"{n:03}.mp3" for n in (1, 2)]
    for n, path in enumerate(tracks, 1):
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        f"sine=frequency={n*350}:duration=2", "-metadata", "publisher=Orbit Press",
                        "-metadata", "album=Orbit", "-metadata", "artist=Writer, A.",
                        "-metadata", "genre=Science Fiction", "-f", "mp3", str(path)], check=True)
    # A Lyrics3v2 block between the last frame and ID3v1 used to break joins.
    body = b"LYRICSBEGININD0000210LYR00000ETT00005Orbit"
    with tracks[0].open("ab") as output:
        output.write(body + b"%06d" % len(body) + b"LYRICS200TAG" + bytes(125))
    digest = join_audio.fingerprint(tracks)
    marker = sources/"source.sha256"
    marker.write_text("wrong")
    ticket = "a"*24
    (home/"Cache").mkdir(exist_ok=True)
    (home/"Cache"/f"window-{ticket}.json").write_text(json.dumps(dict(ticket=ticket, books=[asdict(book)])))
    csv = home / "input.csv"
    run("wishlist", command="template", path=str(csv))
    assert csv.read_text() == "title,author\n"
    def load_wishes():
        return run("wishlist", command="import", path=str(csv))
    csv.write_text("title,author\nOrbit,A. Writer\nOrbit,\n")
    assert "line 3" in load_wishes()["error"]
    csv.write_text("title,author\nOrbit,A. Writer\nOrbit,Other Author\n")
    initial = load_wishes()
    wishes = initial["wishes"]
    assert len(initial["addedWishIDs"]) == len(wishes) == 2
    assert not load_wishes()["addedWishIDs"]
    assert "error" in run("get", id=0, ticket=ticket) and not dest.exists()
    assert run("wishlist")["wishes"] == wishes
    # A valid source checksum alone cannot establish a complete recording.
    second = tracks[1].read_bytes()
    tracks[1].write_bytes(tracks[0].read_bytes())
    marker.write_text(join_audio.fingerprint(tracks))
    assert "identical audio" in run("get", id=0, ticket=ticket)["error"] and not dest.exists()
    assert run("wishlist")["wishes"] == wishes
    tracks[1].write_bytes(second)
    assert join_audio.fingerprint(tracks) == digest
    marker.write_text(digest)
    result = run("get", id=0, ticket=ticket)
    assert result.get("previousPath") == str(dest) and not dest.exists(), result.get("error")
    dest = dest.with_name("Orbit.m4b")
    assert result.get("path") == str(dest), result.get("error")
    assert library._extension_flag(dest)
    assert result["verifiedBytes"] == dest.stat().st_size
    assert join_audio.fingerprint(tracks) == digest
    assert result["facts"]["Published"] == "1981" and result["facts"]["Comments"] == line
    assert result["facts"]["Title"] == "Orbit" and result["facts"]["Publisher"] == "Orbit Press"
    joined = MP4(dest)
    assert joined[LANGUAGE] == [b"English"] and result["facts"]["Language"] == "English"
    assert joined["©wrt"] == joined["©nrt"] == ["Jo Ward, Mia Lee"]
    probe = subprocess.check_output([resources/"Media/bin/ffprobe", "-v", "error", "-show_entries",
                                     "format_tags", "-of", "json", dest], env=env)
    fields = {k.lower(): v for k, v in json.loads(probe)["format"]["tags"].items()}
    assert fields["publisher"] == "Orbit Press" and fields["description"] == line
    assert fields["date"] == fields["year"] == "1981" and fields["genre"] == "Science Fiction"
    assert fields["series"] == "Flight" and fields["series-part"] == "1.5"
    assert fields["composer"] == "Jo Ward, Mia Lee" and fields["language"] == "English"
    print("Verified Audiobookshelf fields with the bundled FFprobe.")
    assert len(result["chapters"]) == 2 and join_audio.fingerprint(tracks) == digest
    assert set(result["removedWishIDs"]) == {w["id"] for w in wishes if w["author"] != "Other Author"}
    state = load_wishes()
    assert [w["author"] for w in state["wishes"]] == ["Other Author"]
    assert len(state["completedWishes"]) == 1
    exported = home / "active.csv"
    run("wishlist", command="export", path=str(exported))
    assert exported.read_text() == "title,author\nOrbit,Other Author\n"
    assert "error" in run("wishlist", command="export", path=str(exported))
    run("wishlist", command="add", title="Orbit", author=book.author)
    assert run("check", path=str(dest))["chapters"] == result["chapters"]
    assert len(run("wishlist")["wishes"]) == 2
    assert not run("wishlist", command="clearCompleted")["completedWishes"]
    assert len(run("wishlist")["wishes"]) == 2 and dest.is_file()
    import repair
    packet = repair.packet_hash(dest)
    damaged = MP4(dest)
    damaged["©grp"] = [book.author]
    damaged["desc"] = [line.replace("orbit ", "orbit\\n")]
    damaged.save()
    previous = repair.file_hash(dest)
    scan = run("maintenance", command="scan")
    row, = scan["audit"]
    assert row["repairable"] and repair.file_hash(dest) == previous
    assert "1 unchanged" in run("maintenance", command="scan")["auditSummary"]
    update = run("maintenance", command="repair", selected={row["id"]: ""})
    assert "1 repaired" in update["auditSummary"], update.get("error")
    assert update["refreshed"][0]["verifiedBytes"] == 0 and len(run("wishlist")["wishes"]) == 2
    assert repair.file_hash(archive/book.author/dest.name) == previous
    assert repair.packet_hash(dest) == packet and "©grp" not in MP4(dest) and MP4(dest)["desc"] == [line]
    print("Verified read-only scan, cache, selected repair, backup and identical audio.")
    test = home/"Repair.m4b"
    test.write_bytes(dest.read_bytes())
    before = MP4(test)
    before["©nam"] = ["The Sky Of A City: null"]
    before[FREE+"SUBTITLE"] = [b"NULL"]
    before["©wrt"] = ["Old credit"]
    before["cprt"] = ["Old notice"]
    before.save()
    catalog = home/"book-metadata.json"
    catalog.write_text(json.dumps([dict(title="The Sky of a City", author=book.author, year=1981, logline=line)]))
    repaired = run("repair", path=str(test))
    assert "error" not in repaired and "Subtitle" not in repaired["facts"]
    after = MP4(test)
    assert FREE+"SUBTITLE" not in after
    assert after["©nam"] == after["©alb"] == ["The Sky of a City"]
    assert "cprt" not in after and after["©wrt"] == after["©nrt"] == ["Jo Ward, Mia Lee"]
    assert MP4(archive/test.name)["cprt"] == ["Old notice"]
    print("Verified packaged joins, tags, backup, Wishlist CSV round-trip and independent history clearing.")

    # Simulate a saved transfer whose first repair failed. A changed copy or
    # a standalone inspection cannot stand in for the original file.
    import uuid
    retry = str(uuid.uuid4())
    task = dict(id=retry, stage="completed", path=str(test), verifiedBytes=0,
                edition=dict(title="The Sky of a City", author=book.author), pendingRepairSHA256=repair.file_hash(test))
    (home/"downloads.json").write_text(json.dumps([task]))
    run("wishlist", command="add", **task["edition"])
    clean = test.read_bytes()
    test.write_bytes(clean[:-1] + bytes([clean[-1] ^ 1]))
    assert "changed" in run("repair", path=str(test), repairID=retry)["error"]
    test.write_bytes(clean)
    assert run("check", path=str(test))["verifiedBytes"] == 0
    verified = run("repair", path=str(test), repairID=retry)
    assert verified["verifiedBytes"] == len(clean) and len(verified["removedWishIDs"]) == 1
    print("Verified that only the matching transfer can complete a wish on retry.")

    # Seed a completed checkpoint, then discard the search ticket before recovery.
    import soulseek
    tone = home / "tone.m4b"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=40",
                    "-af", "volume=0:enable='between(t,3,37)'", "-movie_timescale", "44100",
                    "-c:a", "aac", "-f", "ipod", tone], check=True)
    tags = MP4(tone)
    tags["©pub"] = ["Orbit Press"]
    tags["desc"] = ["Dos pilotos atrapados en el espacio buscan la manera de regresar a casa."]
    tags[FREE+"SUBTITLE"] = [b"null"]
    tags.save()
    # Exercise actual inference with no access to a user's Python or model cache.
    request = dict(path=str(tone), duration=40, labels=[], discover=False)
    speech = subprocess.run([engine, "--speech-check"], env=dict(env, HOME=str(home)),
                            input=json.dumps(request), text=True, capture_output=True, check=True, timeout=60)
    assert json.loads(speech.stdout) == {}
    print("Verified offline speech worker rejects a non-speech fixture.")
    raw = bytearray(tone.read_bytes())
    pos = raw.index(b"mdat")
    raw[pos-4:pos] = bytes(4)
    title = "The Sky of a City: A View from the Moon"
    catalog.write_text(json.dumps([dict(title=title, author=book.author, year=1981, logline=line)]))
    transfer = Book("A._Writer__-_8_-_The_Sky_of_a_City:_A_View_From_The_Moon (Ward) 96k 01.02.10 {125mb}",
                    book.author, narrator="Jo Ward", soul="fixture",
                    path="fixture.m4b", size=len(raw))
    soulseek.partial_path(transfer, library.staging()).write_bytes(raw)
    page = home / "Cache" / f"window-{ticket}.json"
    page.write_text(json.dumps(dict(ticket=ticket, books=[asdict(transfer)])))
    job = dict(id=0, ticket=ticket, job=str(uuid.uuid4()))
    assert run("get", **job).get("retained")
    page.unlink()
    assert run("recover", mode="verify", **job).get("retained")
    assert not library.destination(transfer).exists()
    result = run("recover", mode="repair", **job)
    assert result.get("path") == str(library.destination(transfer)), result.get("error")
    stem = "The Sky of a City - A View from the Moon"
    assert Path(result["path"]).stem == stem
    recovered = MP4(result["path"])
    assert result["facts"]["Title"] == "The Sky of a City"
    assert result["facts"]["Subtitle"] == "A View from the Moon"
    assert recovered["©nam"] == recovered["©alb"] == ["The Sky of a City"]
    assert recovered[FREE+"SUBTITLE"] == [b"A View from the Moon"]
    assert result["facts"]["Comments"] == line
    assert recovered["desc"] == [line]
    assert "Trimmed" in result["facts"]["Originals"] and 8 < MP4(result["path"]).info.length < 10
    assert (archive/book.author/f"{stem}.m4b").read_bytes() == tone.read_bytes()
    assert (archive/book.author/f"{stem} (before recovery).m4b").read_bytes() == raw
    print("Verified local recovery, index repair, silence trimming and preservation of both originals.")


if __name__ == "__main__":
    if len(sys.argv) != 2 or not __debug__:
        sys.exit('Run without -O and pass the path to Audiobook Downloader.app')
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(), Path(directory).resolve())
