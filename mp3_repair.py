"""Recover narrowly identifiable MP3 defects only after a strict decode fails."""
from io import BytesIO

from mutagen.mp3 import HeaderNotFoundError, MPEGFrame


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
        if pos == end:
            if restored is not None and data.getvalue() != raw:
                with restored.open("xb") as output:
                    output.write(data.getbuffer())
            return frames, None
        if tagged and fragment and raw[pos:pos+2] == b"\xff\xfb":
            return 0, (pos, end - pos)
        return 0, _duplicate(raw, info.frame_offset, pos, end)
