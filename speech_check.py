"""Optional on-device speech checks. Only structured marker plans leave the worker."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

WEIGHTS = Path.home() / ".cache/whisper/base.pt"
HEADING = re.compile(r"^\s*(?:(?:book|libro)\s+(\w+)[\s.,:–—-]+)?(chapter|cap[ií]tulo)[\s.:–—-]+(\w+(?:[- ]\w+)?)", re.I)
WORDS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
SPANISH = "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def number(text):
    word, *rest = text.lower().replace("-", " ").split()
    if word.isdecimal():
        return int(word)
    if rest and rest[0] in ("hundred", "thousand"):
        return
    if word in WORDS:
        return WORDS.index(word)
    if word in SPANISH:
        return SPANISH.index(word)
    if word in TENS:
        units = WORDS.index(rest[0]) if rest and rest[0] in WORDS[1:10] else 0
        return (TENS.index(word) + 2) * 10 + units
    if re.fullmatch(r"c{0,2}(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", word):
        roman = [dict(i=1,v=5,x=10,l=50,c=100)[ch] for ch in word]
        return sum(-v if v < nxt else v for v,nxt in zip(roman, roman[1:]+[0]))


def infer_chapters(labels, cues):
    """Only renumber generic markers when every numbered announcement agrees."""
    if len(labels) != len(cues) or len(labels) < 5:
        return None
    for i, label in enumerate(labels, 1):
        if not re.fullmatch(rf"(chapter|capítulo)\s+0*{i}", label, re.I):
            return None
    numbers = [number(m[3]) if (m := HEADING.match(cue)) else None for cue in cues]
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


def candidates(path, duration):
    """Bound the number of clips. A short book heading can precede a longer pause."""
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror",
        "-protocol_whitelist", "file", "-i", str(path), "-map", "0:a:0",
        "-af", "silencedetect=n=-39dB:d=1.5", "-f", "null", "-"],
        capture_output=True, check=True, timeout=300)
    pauses = [(float(end), float(length)) for end, length in re.findall(
        rb"silence_end:\s*([\d.]+)\s*\|\s*silence_duration:\s*([\d.]+)", result.stderr)
        if 1 < float(end) < duration - 10]
    clips = set()
    for i, (end, length) in enumerate(pauses):
        if length >= 2.5:
            clips.add(end)
            if i and end - length - pauses[i-1][0] < 4:
                clips.add(pauses[i-1][0])
    return [0] + [round(end - .3, 3) for end in sorted(clips)] if len(clips) <= 300 else []


def headings(clips):
    for start, cue in clips:
        if heading := HEADING.match(cue):
            lang = "es" if heading[2].lower().startswith("cap") else "en"
            division = (number(heading[1]) or 0) if heading[1] else None
            yield start, (lang, number(heading[3]), division)


def spoken_plan(clips, duration, language):
    """Accept only a consecutive run from Chapter 1, never silence by itself."""
    starts, titles = [], []
    book = 0
    spanish = language == "es"
    for start, (lang, n, division) in headings(clips):
        # Overlapping clips can hear "Book III. Chapter 19." and then just "Chapter 19."
        if lang != language:
            return
        if (starts and n == len(starts) and division is None and " · " in titles[-1]
                and 0 < start - starts[-1] < 6):
            continue
        if n != len(starts) + 1:
            return
        if starts and start - starts[-1] < 15:
            return
        label = ("Capítulo " if spanish else "Chapter ") + str(n)
        if division is not None:
            book += 1
            if division != book:
                return
            label = ("Libro " if spanish else "Book ") + f"{book} · {label}"
        starts.append(start)
        titles.append(label)
    if len(starts) < 4 or starts[0] > 600 or duration - starts[-1] > duration / 3:
        return
    if starts[0] > 0:
        starts.insert(0, 0)
        titles.insert(0, "Preliminares" if spanish else "Front Matter")
    if len(starts) <= 255:
        return dict(starts=starts, titles=titles)


def discover_plan(starts, duration, language, cue):
    clips = [(start, cue(start, 14)) for start in starts]
    plan = spoken_plan(clips, duration, language)
    if plan:
        return plan
    # A long clip starting at a disc announcement may also hear the next
    # chapter. Retry shorter clips independently, keeping all earlier evidence.
    heard = list(headings(clips))
    if not heard:
        return
    short = [(start, cue(start, 7)) for start in starts]
    plan = spoken_plan(short, duration, language)
    if plan:
        confirmed = list(headings(short))
        if all(any(label == other and start <= t < start + 14 for t, other in confirmed)
               for start, label in heard):
            return plan


def analyze(path, duration, labels, discover):
    import numpy as np
    import torch
    import whisper

    torch.set_num_threads(min(torch.get_num_threads(), 4))
    model = whisper.load_model(str(WEIGHTS), device="cpu")

    def mel(start, length):
        result = subprocess.run(["ffmpeg","-v","error","-nostdin","-ss",str(start),
                                 "-protocol_whitelist","file","-i",str(path),"-t",str(length),
                                 "-map","0:a:0","-ar","16000","-ac","1","-f","s16le","-"],
                                capture_output=True, check=True, timeout=20)
        samples = np.frombuffer(result.stdout, dtype="<i2").astype(np.float32) / 32768.
        return whisper.log_mel_spectrogram(whisper.pad_or_trim(samples))

    languages = []
    for fraction in (.11, .51, .89):
        _, scores = model.detect_language(mel(duration * fraction, 30))
        lang = max(scores, key=scores.get)
        if lang not in ("en","es") or scores[lang] < .95:
            return {}
        languages.append(lang)
    if len(set(languages)) != 1:
        return {}
    changes = {"language": {"en":"eng", "es":"spa"}[lang]}
    options = whisper.DecodingOptions(language=lang, without_timestamps=True, fp16=False, sample_len=15)

    def cue(start, length=14):
        result = model.decode(mel(start, length), options)
        return result.text if result.avg_logprob >= -.8 and result.no_speech_prob < .5 else ""

    plan = None
    if discover:
        plan = discover_plan(candidates(path, duration), duration, lang, cue)
    elif 5 <= len(labels) <= 255 and all(re.fullmatch(r"(chapter|capítulo)\s+\d+", c["title"], re.I)
                                       for c in labels):
        plan = infer_chapters([c["title"] for c in labels], [cue(c["start"]) for c in labels])
    if plan:
        changes["chapters"] = plan
    return changes


def suggest(path, report, *, check_numbers=True, discover=False):
    from net import Problem
    if report["duration"] < 300:
        return {}
    if not WEIGHTS.is_file():
        raise Problem("Local Whisper base.pt is unavailable. No model was downloaded.")
    # The frozen engine excludes Torch. Use the local Python environment in isolation.
    python = "/opt/homebrew/bin/python3.11"
    if not getattr(sys, "frozen", False) and importlib.util.find_spec("whisper"):
        python = sys.executable
    request = dict(path=str(path), duration=report["duration"], discover=discover,
                   labels=report["chapters"] if check_numbers else [])
    try:
        result = subprocess.run([python, "-I", str(Path(__file__).with_suffix(".py"))],
            input=json.dumps(request), text=True, capture_output=True, check=True, timeout=900)
        changes = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Problem("Local speech analysis unavailable. Check the Whisper installation.") from None
    if report["metadata"].get("language"):
        changes.pop("language", None)
    return changes


if __name__ == "__main__":
    print(json.dumps(analyze(**json.load(sys.stdin))))
