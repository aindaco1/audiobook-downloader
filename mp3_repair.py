"""Recover verifiable MP3 splits and narrowly identifiable frame defects."""
from io import BytesIO

from mutagen.mp3 import HeaderNotFoundError, MPEGFrame, VBRIHeader, VBRIHeaderError


def stitch(files, tracks, target):
    """Recover one constant-rate MPEG-2 stream split mid-frame with repeated bytes."""
    info = tracks[0].info
    if (info.version != 2 or info.layer != 3 or not tracks[0].tags
            or info.frame_offset != tracks[0].tags.size):
        return
    frame = 72 * info.bitrate // info.sample_rate
    boundaries = [0]
    previous = b""
    with target.open("xb") as output:
        for path, track in zip(files, tracks):
            if not track.tags or not 0 < path.stat().st_size <= 128 * 1024**2:
                return
            raw = path.read_bytes()
            if not raw.startswith(b"ID3") or raw[-128:-125] != b"TAG":
                return
            data = raw[track.tags.size:-128]
            if not previous:
                header = data[:3]
                if not frame or len(header) != 3 or header[2] & 2:  # padded frames vary in length
                    return
            else:
                anchor = previous[-256:]
                start = data.find(anchor, 0, 4096)
                overlap = start + len(anchor)
                if (start < 0 or len(set(anchor)) < 32 or data.find(anchor, start+1, 4096) >= 0
                        or previous[-overlap:] != data[:overlap] or overlap >= len(data)):
                    return
                # A piece beginning inside the bit reservoir can produce a false
                # sync word. Only use frame positions proved by the whole stream.
                boundary = output.tell() - overlap
                boundary += -boundary % frame
                if boundary <= boundaries[-1]:
                    return
                boundaries.append(boundary)
                data = data[overlap:]
            # Every frame must start exactly on the recovered byte grid.
            offset = -output.tell() % frame
            for i, byte in enumerate(header):
                column = data[(offset+i) % frame::frame]
                if column.count(byte) != len(column):
                    return
            modes = data[(offset+3) % frame::frame]
            if any((mode >= 192) != (info.channels == 1) for mode in modes):
                return
            output.write(data)
            previous = data[-4096:]
        end = output.tell()
        tail = end % frame
        if tail:
            # Accept only a partial repeat of the final identical padding frames.
            pad = previous[-tail-frame:-tail]
            if len(pad) != frame or not previous.endswith(pad * 8 + pad[:tail]):
                return
            end -= tail
            output.truncate(end)
        if end > boundaries[-1]:
            return [pos // frame * 576 for pos in [*boundaries, end]], bool(tail)


def _restore_sync(data, previous, start, end):
    """Restore only the fixed MPEG sync bits, never a frame's encoded payload."""
    data.seek(previous)
    prior = data.read(4)
    data.seek(start)
    header = data.read(4)
    if (len(header) != 4 or header[2:] != prior[2:] or header[1] & 31 != prior[1] & 31
            or header[:2] == prior[:2]):
        return False
    # Both neighbours must agree on the entire header and frame length.
    following = start + (start - previous)
    data.seek(following)
    if following + 4 > end or data.read(4) != prior:
        return False
    data.seek(start)
    data.write(prior[:2])
    data.seek(start)
    return True


def _walk(data, info, end, restore=False):
    """Stop at the first broken frame boundary, never resync past missing audio."""
    data.seek(info.frame_offset)
    previous = info.frame_offset
    frames = repaired = 0
    while data.tell() < end:
        start = data.tell()
        try:
            frame = MPEGFrame(data)
        except HeaderNotFoundError:
            if not (restore and frames >= 8 and repaired < 16 and _restore_sync(data, previous, start, end)):
                return frames, start, False
            frame = MPEGFrame(data)
            repaired += 1
        if (frame.layer, frame.sample_rate, frame.channels) != (3, info.sample_rate, info.channels):
            return frames, start, False
        if data.tell() > end:
            # A tiny header with incomplete side information contains no audio payload.
            side = (17 if frame.channels == 1 else 32) if frame.version == 1 else (9 if frame.channels == 1 else 17)
            return frames, start, end - start < min(32, 4 + side)
        previous = start
        frames += 1
    return frames, end, False


def _duplicate(data, first, pos, end):
    # The parser may notice the repeat one frame after the actual insertion.
    anchor = data[pos:pos+256]
    if len(set(anchor)) < 32:
        return
    earlier = data.rfind(anchor, max(first, pos-2_000_000), pos)
    if earlier < 0 or pos - earlier < 1024:
        return
    size = pos - earlier
    left = earlier
    while left > max(first, earlier-2048) and data[left-1] == data[left-1+size]:
        left -= 1
    if left + 2*size < end and data[left:left+size] == data[left+size:left+2*size]:
        return left, size


def _displaced(raw, info, end):
    """Recognize a four-byte displacement between two 4 KiB block ends.

    The unscaled VBRI index must independently confirm the displaced region
    and every recovered seek point. The payload placement is a reconstruction.
    """
    start = info.frame_offset
    if info.version != 1 or info.encoder_info != "FhG" or raw[start+36:start+40] != b"VBRI":
        return
    data = BytesIO(raw)
    data.seek(start + 36)
    try:
        index = VBRIHeader(data)
    except VBRIHeaderError:
        return
    step = index.toc_frames
    if (not step or index.toc_scale_factor != 1 or index.bytes != end - start
            or len(index.toc) != index.frames // step or index.frames > index.bytes // 24):
        return
    data.seek(start)
    cuts = []
    previous = checkpoint = start
    shifted = False
    for i in range(index.frames):
        pos = data.tell()
        if raw[pos:pos+2] != b"\xff\xfb":
            if len(cuts) == 2 or i < 8:
                return
            # One extra word, then one missing word. Both changes must be
            # inside frame payloads, clear of the header and side information.
            cut = pos // 4096 * 4096 - 1
            pos += -4 if cuts else 4
            if not previous + 36 <= cut <= pos - 8 or raw[pos:pos+2] != b"\xff\xfb":
                return
            cuts.append(cut)
            data.seek(pos)
        try:
            frame = MPEGFrame(data)
        except HeaderNotFoundError:
            return
        if (frame.layer, frame.sample_rate, frame.channels) != (3, info.sample_rate, info.channels):
            return
        previous = pos
        if (i+1) % step == 0:
            checkpoint += index.toc[i // step]
            if data.tell() != checkpoint + (4 if len(cuts) == 1 else 0):
                return
            shifted |= len(cuts) == 1
    if len(cuts) == 2 and shifted and data.tell() == end:
        a, b = cuts
        return raw[:a] + raw[a+4:b] + raw[a:a+4] + raw[b:], index.frames


def _lyrics3(raw, start, end):
    """Validate a Lyrics3v2 tag starting exactly after the last MPEG frame."""
    if end - start < 34 or not raw.startswith(b"LYRICSBEGIN", start) or raw[end-9:end] != b"LYRICS200":
        return False
    size = raw[end-15:end-9]
    stop = end - 15
    if not size.isdigit() or int(size) != stop - start:
        return False
    pos = start + 11
    while pos < stop:
        field, length = raw[pos:pos+3], raw[pos+3:pos+8]
        if not field.isalpha() or not field.isupper() or not length.isdigit():
            return False
        pos += 8 + int(length)
    return pos == stop


def scan(path, info, *, restored=None):
    """Return (complete frame count, optional single cut). Refuse ambiguous damage."""
    if info.layer != 3 or not 0 < path.stat().st_size <= 128 * 1024**2:
        return 0, None
    raw = path.read_bytes()
    with BytesIO(raw) as data:
        tagged = raw[-128:-125] == b"TAG"
        end = len(raw) - (128 if tagged else 0)
        frames, pos, fragment = _walk(data, info, end, restore=restored is not None)
        if frames < 8:
            return 0, None
        if restored is not None and _lyrics3(raw, pos, end):
            # FFmpeg can send these trailing text fields to the audio decoder.
            # Keep any ID3v1 tag. The caller rechecks frames and decodes strictly.
            with restored.open("xb") as output:
                output.write(data.getbuffer()[:pos])
                output.write(raw[end:])
            return frames, None
        if pos == end:
            if restored is not None and data.getvalue() != raw:
                with restored.open("xb") as output:
                    output.write(data.getbuffer())
            return frames, None
        if tagged and fragment and raw[pos:pos+2] == b"\xff\xfb":
            return 0, (pos, end - pos)
        if restored is not None and (result := _displaced(raw, info, end)):
            fixed, count = result
            with restored.open("xb") as output:
                output.write(fixed)
            return count, None
        return 0, _duplicate(raw, info.frame_offset, pos, end)
