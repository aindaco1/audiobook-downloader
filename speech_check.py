"""On-device speech checks. Only structured marker plans leave the worker."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

BUNDLED = getattr(sys, "frozen", False)
MEDIA = Path(sys.executable).parent.parent / "Media"
MODEL = MEDIA / "ggml-base.bin"
SPEECH = MEDIA / "lib/libSpeech.dylib"
WEIGHTS = Path.home() / ".cache/whisper/base.pt"
HEADING = re.compile(r"^\s*(?:(?:book|libro|part|parte)\s+(\w+)[\s.,:–—-]+"
                     r"(?:(?!(?:chapter|cap[ií]tulo)\b)[^\W_]+[ .,:–—-]+){0,6})?"
                     r"(chapter|cap[ií]tulo)[\s.:–—-]+(\w+(?:[- ]\w+)?)", re.I)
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


def pauses(path, level, seconds, duration, *, offset=0):
    """Read only the detector's output, never text from source metadata."""
    result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-xerror",
        *(["-ss", str(offset)] if offset else []),
        "-protocol_whitelist", "file", "-i", str(path), "-map", "0:a:0",
        "-af", f"silencedetect=n={level}dB:d={seconds},ametadata=print:file=-", "-f", "null", "-"],
        capture_output=True, check=True, timeout=300)
    # A trailing silence has no following audio frame to carry its end tag.
    edges = re.findall(rb"^lavfi\.silence_(start|end)=([\d.]+)$", result.stdout, re.M)
    start = None
    for edge, time in edges:
        if edge == b"start":
            start = float(time)
        elif start is not None:
            yield offset + start, offset + float(time)
            start = None
    if start is not None:
        yield offset + start, duration


def candidates(path, duration, *, tapes=False):
    """Bound the number of clips. A short book heading can precede a longer pause."""
    level, minimum = (-29, .6) if tapes else (-39, 1.5)
    gaps = [(start, end) for start, end in pauses(path, level, minimum, duration) if 1 < end < duration - 4]
    clips = set()
    for i, (start, end) in enumerate(gaps):
        if tapes:
            # Cassette noise masks quiet gaps. Prefer short, isolated announcements.
            if i+1 < len(gaps):
                a, b = gaps[i+1]
                # A short pause can split the number from a separately spoken title.
                split = (i+2 < len(gaps) and .3 <= gaps[i+2][0]-b <= 3.5
                         and gaps[i+2][1]-gaps[i+2][0] >= 1.2)
                if end-start >= 1.35 and .3 <= a-end <= 3.5 and (b-a >= .85 or (b-a >= .65 and split)):
                    clips.add(end)
            if end-start >= 2.4 and (end < 180 or end > duration-2400):
                clips.add(end)
        elif end - start >= 2.5:
            clips.add(end)
            if i and start - gaps[i-1][1] < 4:
                clips.add(gaps[i-1][1])
    if tapes and len(clips) < 300:
        # A part heading can run directly into the chapter announcement.
        longest = sorted((a-b, b) for a, b in gaps if b-a >= 3.5 and b not in clips)
        clips.update(end for _, end in longest[:min(30, 300-len(clips))])
    return [0] + [round(end - .3, 3) for end in sorted(clips)] if len(clips) <= 300 else []


def headings(clips):
    for start, cue in clips:
        if heading := HEADING.match(cue):
            lang = "es" if heading[2].lower().startswith("cap") else "en"
            division = (number(heading[1]) or 0) if heading[1] else None
            part = bool(re.match(r"\s*part(?:e)?\b", cue, re.I))
            lettered = re.fullmatch(r"(\d+)([a-z])", heading[3].split()[0], re.I)
            n = int(lettered[1]) if lettered else number(heading[3])
            yield start, (lang, n, division, part, lettered[2].upper() if lettered else "")


def spoken_plan(clips, duration, language):
    """Accept only a consecutive run from Chapter 1, never silence by itself."""
    starts, titles = [], []
    book = previous = 0
    parts = None
    resets = None
    spanish = language == "es"
    suffix = ""
    for start, (lang, n, division, part, letter) in headings(clips):
        # Overlapping clips can hear "Book III. Chapter 19." and then just "Chapter 19."
        if lang != language:
            return
        if starts and (n, letter) == (previous, suffix) and division is None:
            gap = start - starts[-1]
            if " · " in titles[-1] and 0 < gap < 6:
                continue
            if " · " not in titles[-1] and 0 < gap < 4:
                # Both clips include the same announcement. Use the closer pause.
                starts[-1] = start
                continue
        if starts and start - starts[-1] < 15:
            return
        label = ("Capítulo " if spanish else "Chapter ") + str(n) + letter
        if division is not None:
            if division != book+1 or (parts is not None and part != parts):
                return
            if book and resets is None:
                resets = n == 1
            if (not book and starts and n == 1) or (book and starts and n == 1 and not resets):
                return
            parts, book = part, division
            prefix = ("Parte" if spanish else "Part") if part else ("Libro" if spanish else "Book")
            label = f"{prefix} {book} · {label}"
            if resets:
                previous = 0
        elif parts or resets:
            prefix = ("Parte" if spanish else "Part") if parts else ("Libro" if spanish else "Book")
            label = f"{prefix} {book} · {label}"
        if letter:
            expected = chr(ord(suffix) + 1) if suffix else "A"
            if not previous or n != previous or letter != expected or division is not None:
                return
        elif n != previous + 1:
            return
        previous, suffix = n, letter
        starts.append(start)
        titles.append(label)
    # A numbered opening part can follow an author's introduction and foreword.
    intro = max(600, duration / 10) if titles and " · " in titles[0] else 600
    if len(starts) < 4 or starts[0] > intro or duration - starts[-1] > duration / 3:
        return
    if starts[0] > 0:
        starts.insert(0, 0)
        titles.insert(0, "Preliminares" if spanish else "Front Matter")
    if len(starts) <= 255:
        return dict(starts=starts, titles=titles)


END = re.compile(r"^(?:this concludes (?:the |our )?(?:reading|recording|production)|"
                 r"this has been (?:a|an) .{1,55} (?:production|presentation)\b|"
                 r"the end[.! ,]+you(?:['’]ve| have) been listening|you have been listening to )", re.I)
PREVIEW = re.compile(r"^(?:and now[,.]? )?(?:(?:please )?(?:enjoy|listen to) (?:a |this |an )?(?:free )?(?:preview|sample|excerpt)|"
                     r"(?:a |an )?(?:preview|sample|excerpt) (?:of|from)|publisher[’']?s? preview)\b", re.I)


def act_plan(clips, duration, title, author, cue):
    """Require two readings of each numbered act naming the same play and writer."""
    pattern = re.compile(rf"act (\w+) of {re.escape(words(title))} by {re.escape(words(author))}\b")
    starts, labels = [], []
    for start, text in clips:
        if not words(text).startswith("act "):
            continue
        n = len(starts) + 1
        if starts and start - starts[-1] < 15:
            return
        for reading in (text, cue(start, 10, 50)):
            match = pattern.match(words(reading))
            if not match or number(match[1]) != n:
                return
        starts.append(start)
        labels.append(f"Act {n}")
    if 4 <= len(starts) <= 254 and starts[0] < 600 and duration - starts[-1] <= duration / 3:
        if starts[0]:
            starts.insert(0, 0)
            labels.insert(0, "Front Matter")
        return dict(starts=starts, titles=labels)


def discover_plan(starts, duration, language, cue, *, title="", author=""):
    clips = [(start, cue(start, 14)) for start in starts]
    if language == "en" and title and author:
        if acts := act_plan(clips, duration, title, author, cue):
            return acts
    ends = [t for t, s in clips if t > duration*.6 and END.match(s)]
    if ends:
        if len(ends) != 1 or not END.match(cue(ends[0], 7)):
            return
        end = ends[0]
        extras = [(t, s) for t, s in clips if t > end]
        previews = [t for t, s in extras if PREVIEW.match(s)]
        if (len(previews) > 1 or (previews and (previews[0]-end < 5 or not PREVIEW.match(cue(previews[0], 7))))
                or any(not previews or t < previews[0] for t, _ in headings(extras))):
            return
        plan = sequence([(t, s) for t, s in clips if t < end], end, language, cue)
        if plan and len(plan["starts"]) + 1 + len(previews) <= 255:
            plan["starts"].extend([end, *previews])
            plan["titles"].append("Closing Credits")
            if previews:
                plan["titles"].append("Publisher Preview")
            return plan
        return
    return sequence(clips, duration, language, cue)


def isolated_numbers(clips, language, cue):
    """Require the same number alone in a short clip and at the start of the longer one."""
    def isolated(text):
        words = text.strip(" .,!?:").casefold().replace("-", " ").split()
        if (len(words) == 1 and (words[0].isdecimal() or words[0] in WORDS + SPANISH + TENS)
                or len(words) == 2 and words[0] in TENS and words[1] in WORDS[1:10]):
            return number(" ".join(words))

    prefix = "Capítulo" if language == "es" else "Chapter"
    for start, text in clips:
        n = isolated(re.split(r"[.,!?:]", text, 1)[0])
        if n is not None and n == isolated(cue(start, 2)):
            yield start, f"{prefix} {n}"


def read_sequence(clips, duration, language, cue):
    if not any(headings(clips)):
        clips = isolated_numbers(clips, language, cue)
    return spoken_plan(clips, duration, language)


def sequence(clips, duration, language, cue):
    starts = [t for t, _ in clips]
    plan = read_sequence(clips, duration, language, cue)
    heard = list(headings(clips))
    if not plan and not heard:
        return
    # A short heading can disappear into the following sentence. Each retry
    # must stand on its own and agree with every previously heard number.
    for length in (4, 7):
        if plan:
            break
        short = [(start, cue(start, length)) for start in starts]
        confirmed = list(headings(short))
        if all(any(label == other and start <= t < start + 14 for t, other in confirmed)
               for start, label in heard):
            plan = spoken_plan(short, duration, language)
        heard.extend(confirmed)
    if plan and len(plan["starts"]) < 255:
        label = "Epílogo" if language == "es" else "Epilogue"
        epilogue = re.compile(r"^" + label + r"\b", re.I)
        ends = [t for t, text in clips if t > plan["starts"][-1] + 15 and epilogue.match(text)]
        if len(ends) == 1 and epilogue.match(cue(ends[0], 4)):
            plan["starts"].append(ends[0])
            plan["titles"].append(label)
    return plan


def credit_start(report):
    """Use a named closing marker, never a guessed offset inside the story."""
    return next((c["start"] for c in reversed(report["chapters"])
                 if 0 < report["duration"] - c["start"] <= 180
                 and re.fullmatch(r"(?:\d{1,3}-\d{1,3} )?(?:the end|(?:end |closing )?credits|outro)",
                                  c["title"].strip(), re.I)), None)


def short_credits(report):
    """Only inspect a short uncovered ending after a final, named credit."""
    if not report["chapters"]:
        return False
    last = report["chapters"][-1]
    return (last["title"].strip().casefold() in ("credits", "end credits", "closing credits")
            and 1 < report["duration"] - last["end"] <= 30
            and 0 < last["start"] < last["end"] and report["duration"] - last["start"] <= 90)


# This module also runs in an isolated interpreter without the project imports.
def words(value):
    folded = unicodedata.normalize("NFKD", value.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in folded if not unicodedata.combining(c))))


def performance_credit(title, author, opening, duration, cue):
    """A repeated performance notice can identify a reader, never a timeline."""
    if not title or not author or duration < 300:
        return
    book = f"{words(title)} by {words(author)} "
    notice = re.escape(book) + (r"(?:copyright \d{4} .{1,120}? )?(?:read|narrated) by "
                                r"(\w+(?: \w+){1,3}) performance copyright (\d{4}) by\b")
    first = re.match(notice, words(opening))
    if first:
        # Overlapping windows keep the notice intact even over closing music.
        for offset in range(30, 121, 15):
            last = re.search(r"\b" + notice, words(cue(duration - offset, 30, 110)))
            if last and first.groups() == last.groups():
                return dict(reader=first[1], year=first[2])


def penguin_credits(title, author, composer, opening, closing):
    """Compare the spoken book and reader to a single embedded spelling."""
    if not title or not author or not re.fullmatch(r"[^\W\d_]+ [^\W\d_]+", composer):
        return
    intro = re.fullmatch(r"penguin random house audio presents (.+) narrated by (\w+ \w+)", words(opening))
    end = re.fullmatch(r"this is (\w+ \w+) we hope you have enjoyed this unabridged production of (.+)",
                       words(closing))
    if not intro or not end:
        return
    book = words(title)
    writer = words(author)
    if not book or not writer or intro[1] not in (f"{book} by {writer}", f"{book} a novel by {writer}"):
        return
    # A second transcription can hear an author's z as s. Require the exact
    # title and the exact opening byline before allowing that substitution.
    alternate = intro[1].removesuffix(writer) + writer.replace("z", "s")
    if end[2] != intro[1] and (writer.count("z") != 1 or end[2] != alternate):
        return
    name = words(composer)
    result = {"narrator": composer, "publisher": "Random House Audio"}
    if intro[2] != name or end[1] != name:
        # Two approximate surnames are only a candidate. Require independent
        # confirmation of the complete name from the embedded edition ID.
        given, surname = name.split(" ", 1)
        for heard in (intro[2], end[1]):
            first, last = heard.split()
            if (first != given or min(len(last), len(surname)) < 5 or
                    last[0] != surname[0] or last[-3:] != surname[-3:]):
                return
        result["confirm_reader"] = True
    return result


def penguin_ending(labels, duration, closing, cue):
    """Require a continuation of the credit notice through the end of the file."""
    if not labels or closing != labels[-1]["start"] or not short_credits(dict(chapters=labels, duration=duration)):
        return {}
    end = labels[-1]["end"]
    tail = cue(end, duration - end, 110)
    if not re.fullmatch(r"(?:copyright \d{4}\b.{0,120}?)?production copyright,? \d{4}[.,]? "
                        r"penguin random house\b.{0,240}\ball rights reserved[.!]?", tail, re.I):
        return {}
    result = {"extend_credits": True}
    # Overlap the final notice to separate translation, original and audio dates.
    notice = cue(max(closing, end - 15), 30, 110)
    dates = re.search(r"\btext copyright (\d{4})\b.{0,80}?\boriginally published in \w+ as "
                      r".{1,125}?\bcopyright (\d{4})\b", notice, re.I)
    if dates and dates[2] < dates[1] and re.match(r"copyright " + dates[2] + r"\b", tail, re.I):
        result["translation_year"], result["original_year"] = dates.groups()
    return result


def random_house_credits(title, author, opening, closing):
    """Match an explicit reading credit with the reader's closing self-identification."""
    if not title or not author:
        return
    by = r" by " + re.escape(author) + r"[.,]"
    first = re.match(r'Random House Audio presents ["“]?' + re.escape(title) +
                     r'["”]?(, \d+(?:st|nd|rd|th) Anniversary Edition)?' + by +
                     r"(?: with [^.!?]{1,140}\.)? Read for you by ([\w’'-]+(?: [\w’'-]+){1,3})\.", opening, re.I)
    if not first:
        return
    edition, reader = first.groups()
    last = re.match(r"This is " + re.escape(reader) + r"\. We hope you have enjoyed this unabridged production of "
                    r'["“]?([^.,!?“”"]{1,120})["”]?' + re.escape(edition or "") + by, closing, re.I)
    if not last:
        return
    # The opening must match exactly. Only a repeated anniversary edition
    # and author can corroborate a minor spelling difference in the outro.
    from difflib import SequenceMatcher
    expected, heard = ("".join(s.casefold().split()) for s in (title, last[1]))
    if expected != heard and (not edition or len(expected) < 10 or SequenceMatcher(None, expected, heard).ratio() < .85):
        return
    return {"narrator": reader, "publisher": "Random House Audio"}


def spoken_credits(title, opening, closing, composer="", author=""):
    """Require the same title and named reader in two explicit production credits."""
    if not title:
        return
    credit = (r'["“]?' + re.escape(title) + r'["”]? by ([\w’., \x27-]{2,80}?)[, ]+narrated by '
              r"([\w’'-]+(?: [\w’'-]+){1,3})[.!?]")
    intro = r"Recorded Books(?: Incorporated|,? Inc\.?)? presents an unabridged recording of "
    first = re.match(intro + credit, opening, re.I)
    last = re.match(r"The end[.! ,]+you(?:['’]ve| have) been listening to " + credit, closing, re.I)
    if not first or not last or first[1].casefold() != last[1].casefold():
        return
    if author and words(author) != words(first[1]):
        return
    reader = first[2]
    if reader != last[2]:
        # Two spoken credits can differ in the spelling of a given name.
        # Require an identical surname and use only the file's actual spelling.
        def spelling(name):
            given, rest = name.casefold().split(" ", 1)
            given = re.sub(r"([bcdfghjklmnpqrstvwxyz])\1e?$", r"\1", given.replace("y", "i"))
            return given, rest
        if (not re.fullmatch(r"[\w’'-]{3,}(?: [\w’'-]+){1,3}", composer)
                or not spelling(reader) == spelling(last[2]) == spelling(composer)):
            return
        reader = composer
    return {"narrator": reader, "publisher": "Recorded Books"}


def native_recognizer():
    import ctypes as c
    recognize = c.CDLL(str(SPEECH)).recognize
    recognize.argtypes = (c.c_char_p, c.c_char_p, c.c_int, c.c_char_p, c.c_int)
    recognize.restype = c.c_char_p

    def read(samples, language=None, limit=15):
        text = recognize(bytes(MODEL), samples, len(samples) // 4, language and language.encode(), limit)
        if text is None:
            raise RuntimeError("Local speech inference failed.")
        return text.decode().strip()
    return read


def python_recognizer():
    import numpy as np
    import torch
    import whisper

    torch.set_num_threads(min(torch.get_num_threads(), 4))
    model = whisper.load_model(str(WEIGHTS), device="cpu")

    def read(samples, language=None, limit=15):
        mel = whisper.log_mel_spectrogram(whisper.pad_or_trim(np.frombuffer(samples, dtype="<f4").copy()))
        if language is None:
            _, scores = model.detect_language(mel)
            lang = max(scores, key=scores.get)
            return lang if scores[lang] >= .95 else ""
        options = whisper.DecodingOptions(language=language, without_timestamps=True, fp16=False, sample_len=limit)
        result = model.decode(mel, options)
        return result.text if result.avg_logprob >= -.8 and result.no_speech_prob < .5 else ""
    return read


def numbered(labels):
    return 5 <= len(labels) <= 255 and all(
        re.fullmatch(r"(chapter|capítulo)\s+\d+", c["title"], re.I) for c in labels)


def analyze(path, duration, labels, discover, title="", closing=None, composer="", author="", review=False,
            check_credits=False):
    recognize = native_recognizer() if BUNDLED else python_recognizer()

    def clip(start, length):
        return subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(start),
                               "-protocol_whitelist", "file", "-i", str(path), "-t", str(length),
                               "-map", "0:a:0", "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
                              capture_output=True, check=True, timeout=20).stdout

    languages = []
    for fraction in (.11, .51, .89):
        lang = recognize(clip(duration * fraction, 30))
        if lang not in ("en", "es"):
            return {}
        languages.append(lang)
    if len(set(languages)) != 1:
        return {}
    changes = {"language": {"en":"eng", "es":"spa"}[lang]}

    def cue(start, length=14, limit=15):
        return recognize(clip(start, length), lang, limit)

    plan = None
    if numbered(labels):
        cues = [cue(c["start"]) for c in labels]
        plan = infer_chapters([c["title"] for c in labels], cues)
        heard = [(i, number(m[3])) for i, s in enumerate(cues, 1) if (m := HEADING.match(s))]
        conflict = review and sum(n != i for i, n in heard if n) >= 2
        discover = not plan and (discover or conflict)
    if discover:
        replacing = len(labels) > 1
        starts = candidates(path, duration, tapes=True) if replacing else candidates(path, duration)

        def heading_cue(start, length, limit=15):
            text = cue(start, length, limit)
            # Retry an empty or clipped heading. Never replace a heard number.
            if replacing and length == 14 and (not text or (
                    not HEADING.match(text) and re.search(r"\b(?:chapter|cap[ií]tulo)\b", text, re.I))):
                return cue(start, 8) or cue(start, 5) or text
            return text

        plan = discover_plan(starts, duration, lang, heading_cue, title=title if not replacing else "", author=author)
        if replacing and plan:
            # A replacement must survive a second pass over the proposed headings.
            limit = (plan["starts"][plan["titles"].index("Closing Credits")]
                     if "Closing Credits" in plan["titles"] else duration)
            clips = [(t, cue(t, 9) or cue(t, 6)) for t in plan["starts"] if t < limit]
            check = read_sequence(clips, limit, lang, cue)
            if not check or check["starts"] != [t for t, name in zip(plan["starts"], plan["titles"])
                                                if name not in ("Closing Credits", "Publisher Preview", "Epilogue", "Epílogo")]:
                plan = None
            elif check["titles"] != plan["titles"][:len(check["titles"])]:
                plan = None
        if replacing and not plan and review:
            changes["review"] = True
        if title and lang == "en" and starts:
            opening = cue(0, 14, 50)
            for t in starts[-5:]:
                if t < duration - 180:
                    continue
                match = spoken_credits(title, opening, cue(t, 22, 50), composer, author)
                if match:
                    changes["credits"] = match
                    if plan and len(plan["starts"]) < 255 and t > plan["starts"][-1] + 15:
                        plan["starts"].append(t)
                        plan["titles"].append("End Credits")
                    break
    if lang == "en" and "credits" not in changes and (closing is not None or check_credits):
        opening = cue(0, 24, 80)
        if check_credits and (notice := performance_credit(title, author, opening, duration, cue)):
            changes["performance"] = notice
        ends = [closing] if closing is not None else []
        # A closing announcement may be inside the last chapter. Never move a marker for it.
        if not ends and title and author and opening.casefold().startswith(
                ("recorded books", "penguin random house audio presents", "random house audio presents")):
            ends = [end - .3 for _, end in pauses(path, -39, 1.5, duration, offset=max(0, duration-180))
                    if end < duration - 4][-5:]
        penguin = author and composer and opening.casefold().startswith("penguin random house audio presents")
        random_house = author and opening.casefold().startswith("random house audio presents ")
        if ends and (penguin or random_house):
            opening = cue(0, 12, 110) if penguin else cue(0, 28, 80)
        for end in ends:
            if penguin:
                match = penguin_credits(title, author, composer, opening, cue(end, 10, 110))
                if match and closing is not None:
                    match.update(penguin_ending(labels, duration, closing, cue))
            elif random_house:
                match = random_house_credits(title, author, opening, cue(end, 10, 80))
            else:
                match = spoken_credits(title, opening, cue(end, 24, 80), composer, author)
            if match:
                changes["credits"] = match
                break
    if plan:
        changes["chapters"] = plan
    return changes


def suggest(path, report, *, check_numbers=True, discover=False, closing=None, composer="", check_credits=False):
    from audio import recording_title
    from net import Problem
    if report["duration"] < 300:
        return {}
    if BUNDLED:
        command = [sys.executable, "--speech-check"]
    else:
        if not WEIGHTS.is_file():
            raise Problem("Local Whisper base.pt is unavailable. No model was downloaded.")
        python = sys.executable if importlib.util.find_spec("whisper") else "/opt/homebrew/bin/python3.11"
        command = [python, "-I", str(Path(__file__))]
    request = dict(path=str(path), review=check_numbers and BUNDLED, duration=report["duration"],
                   discover=discover, closing=closing, composer=composer, check_credits=check_credits,
                   title=recording_title(report["metadata"]), author=report["metadata"].get("author"),
                   labels=report["chapters"] if check_numbers else [])
    try:
        result = subprocess.run(command,
            input=json.dumps(request), text=True, capture_output=True, check=True, timeout=900)
        changes = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise Problem("Local speech analysis unavailable.") from None
    if report["metadata"].get("language"):
        changes.pop("language", None)
    return changes


if __name__ == "__main__":
    print(json.dumps(analyze(**json.load(sys.stdin))))
