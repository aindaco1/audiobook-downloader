"""Generated, time-varying audio only. Duplicate detection must never cut tracks."""
from array import array
from pathlib import Path
from random import Random
import subprocess
import tempfile
import unittest

from mutagen.mp3 import MP3

import duplicate_tracks
import join_audio
from net import Problem


class Duplicates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def track(self, name, seed, *, start=0, length=60, speed=1, intro=0):
        rng = Random(seed)
        shared = Random(99)
        samples = array("h")
        for i in range((start + length) * 10):
            scale = (shared if i < intro*10 else rng).randrange(400, 18000)
            samples.extend([scale, scale, 0, -scale, -scale, 0, 0, 0] * 100)
        path = self.root / (name + ".mp3")
        subprocess.run(["ffmpeg", "-v", "error", "-f", "s16le", "-ar", "8000", "-ac", "1",
                        "-i", "pipe:0", "-af", f"asetrate={round(8000*speed)},aresample=22050",
                        "-ac", "2" if speed == 1 else "1", "-b:a", "64k", str(path)],
                       input=samples[start*8000:].tobytes(), check=True)
        return path

    def test_reencoded_excerpt_with_drift_stops_join_in_either_order(self):
        long = self.track("long", 11, length=100)
        short = self.track("short", 11, start=17, speed=1.018)
        for files in ([long, short], [short, long]):
            with self.assertRaisesRegex(Problem, "repeated audio"):
                join_audio.decode(files, self.root / "output.pcm", str)
            self.assertFalse((self.root / "output.pcm").exists())

    def test_same_opening_and_silence_do_not_identify_a_recording(self):
        files = [self.track(str(i), i, intro=15) for i in (1, 2)]
        self.assertFalse(list(duplicate_tracks.repeated(files, list(map(MP3, files)), "mp3", str)))
        self.assertIsNone(duplicate_tracks.match([0.0]*1200, {}, {}))
        pcm = self.root / "silence.pcm"
        pcm.write_bytes(bytes(6000))
        duplicate_tracks.check_pcm(pcm, [0, 1000, 2000], 1)
