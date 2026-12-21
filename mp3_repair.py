"""Recognize two reversible MP3 transport defects after a strict decode fails."""
from io import BytesIO

from mutagen.mp3 import HeaderNotFoundError, MPEGFrame


def _walk(data, info, end):
    """Stop at the first broken frame boundary, never resync past missing audio."""
    data.seek(info.frame_offset)
    frames = 0
    while data.tell() < end:
        start = data.tell()
        try:
            frame = MPEGFrame(data)
        except HeaderNotFoundError:
            return frames, start, False
        if (frame.layer, frame.sample_rate, frame.channels) != (3, info.sample_rate, info.channels):
            return frames, start, False
        if data.tell() > end:
            # A tiny header with incomplete side information contains no audio payload.
            side = (17 if frame.channels == 1 else 32) if frame.version == 1 else (9 if frame.channels == 1 else 17)
            return frames, start, end - start < min(32, 4 + side)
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


def scan(path, info):
    """Return (complete frame count, optional single cut). Refuse ambiguous damage."""
    if info.layer != 3 or not 0 < path.stat().st_size <= 128 * 1024**2:
        return 0, None
    raw = path.read_bytes()
    with BytesIO(raw) as data:
        tagged = raw[-128:-125] == b"TAG"
        end = len(raw) - (128 if tagged else 0)
        frames, pos, fragment = _walk(data, info, end)
        if frames < 8:
            return 0, None
        if pos == end:
            return frames, None
        if tagged and fragment and raw[pos:pos+2] == b"\xff\xfb":
            return 0, (pos, end - pos)
        return 0, _duplicate(raw, info.frame_offset, pos, end)
