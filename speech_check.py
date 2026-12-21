"""Optional local speech checks for unknown editions. Never save transcripts."""
import re
import subprocess
from pathlib import Path

from net import Problem


def infer_chapters(labels, cues):
    """Only renumber generic markers when every numbered announcement agrees."""
    if len(labels) != len(cues) or len(labels) < 5:
        return None
    for i, label in enumerate(labels, 1):
        if not re.fullmatch(rf"(chapter|capítulo)\s+0*{i}", label, re.I):
            return None
    numbers = []
    for cue in cues:
        match = re.match(r"^\s*(?:chapter|capítulo)\s+(\d+|[IVXLCDM]+)\b", cue, re.I)
        if not match:
            numbers.append(None)
        elif match[1].isdigit():
            numbers.append(int(match[1]))
        else:
            roman = [dict(I=1,V=5,X=10,L=50,C=100,D=500,M=1000)[ch] for ch in match[1].upper()]
            numbers.append(sum(-v if v < nxt else v for v,nxt in zip(roman, roman[1:]+[0])))
    if 1 not in numbers:
        return None
    first = numbers.index(1)
    epilogue = bool(re.match(r"^\s*(epilogue|epílogo)\b", cues[-1], re.I))
    count = len(cues) - first - int(epilogue)
    if first not in (1, 2) or count < 4 or any(numbers[:first]):
        return None
    if numbers[first:first+count] != list(range(1, count+1)):
        return None
    spanish = labels[0].casefold().startswith("capítulo")
    lead = "Preliminares" if spanish else "Front Matter"
    before = [lead] if first == 1 else [lead + " 1", lead + " 2"]
    after = ["Epílogo" if spanish else "Epilogue"] if epilogue else []
    return {"before": before, "count": count, "after": after,
            "prefix": "Capítulo" if spanish else "Chapter"}


def suggest(path, report, *, check_numbers=True):
    try:
        import numpy as np
        import torch
        import whisper
    except ImportError:
        raise Problem("Speech analysis requires openai-whisper and a local multilingual base.pt.") from None
    weights = Path.home() / ".cache/whisper/base.pt"
    if not weights.is_file():
        raise Problem("Local Whisper base.pt is unavailable. No model was downloaded.")
    torch.set_num_threads(min(torch.get_num_threads(), 4))
    model = whisper.load_model(str(weights), device="cpu")

    def mel(start, length):
        result = subprocess.run(["ffmpeg","-v","error","-nostdin","-ss",str(start),
                                 "-protocol_whitelist","file","-i",str(path),"-t",str(length),
                                 "-map","0:a:0","-ar","16000","-ac","1","-f","s16le","-"],
                                capture_output=True)
        if result.returncode or not result.stdout:
            raise Problem("Could not read a speech sample.")
        samples = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.
        return whisper.log_mel_spectrogram(whisper.pad_or_trim(samples))

    if report["duration"] < 300:
        return {}
    languages = []
    for fraction in (.11, .51, .89):
        _, scores = model.detect_language(mel(report["duration"] * fraction, 30))
        lang = max(scores, key=scores.get)
        if lang not in ("en","es") or scores[lang] < .95:
            return {}
        languages.append(lang)
    if len(set(languages)) != 1:
        return {}
    changes = {}
    if not report["metadata"].get("language"):
        changes["language"] = {"en":"eng", "es":"spa"}[lang]
    chapters = report["chapters"]
    if check_numbers and 5 <= len(chapters) <= 255 and all(re.fullmatch(r"(chapter|capítulo)\s+\d+", c["title"], re.I)
                                           for c in chapters):
        options = whisper.DecodingOptions(language=lang, without_timestamps=True, fp16=False, sample_len=15)
        cues = [model.decode(mel(c["start"], 14), options).text for c in chapters]
        plan = infer_chapters([c["title"] for c in chapters], cues)
        if plan:
            changes["chapters"] = plan
    return changes
