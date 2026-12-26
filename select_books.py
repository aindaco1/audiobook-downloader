"""Shared edition model, matching and preferences. No network operations."""
import json
import preferences
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text(encoding="utf-8"))
SAVED = preferences.read(preferences.HOME / "saved.json", dict(date="local library", editions=[], shelf=[]))
KNOWN = {b["release"]: b for b in SAVED["editions"] + SAVED["shelf"]}
BUNDLE = re.compile(
    r"\b(collections?|col[eé]cci[oó]n|antolog[ií]a|cuentos completos|relatos completos|obras completas|"
    r"antholog(?:y|ies)|omnibus|bibliography|box(?:ed)?[ -]?set|mega ?pack|"
    r"complete (?:series|works|fiction|trilogy|novels)|(?:books?|volumes?|novels?)\s*#?\d+\s*(?:-|–|to)\s*\d+|"
    r"\d+[ -](?:book|novel)s? (?:set|bundle)|and other (?:stories|novels|tales)|short stories)\b", re.I)
HASH = re.compile(r"[0-9a-fA-F]{40}")


def nfc(text):
    """Keep the spelling and accents identical across tags, paths and server credits."""
    return unicodedata.normalize("NFC", text)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").casefold()
    words = re.findall(r"[^\W_]+", "".join(c for c in s if not unicodedata.combining(c)))
    return " ".join(words)


AUTHOR_NAMES = {norm(name): name for name in CATALOG["authors"]}
AUTHOR_NAMES.update({norm(alias): name for alias, name in CATALOG["author_aliases"].items()})


def canonical_author(name):
    """Resolve only explicitly cataloged full bylines, never a partial name."""
    return nfc(AUTHOR_NAMES.get(norm(name), name)) if name else name


def contains(text, query):
    return f" {norm(query)} " in f" {norm(text)} "


def search_match(text, query):
    """Loose discovery only. Never use a partial match to identify a recording."""
    words, terms = norm(text).split(), norm(query).split()
    if not terms:
        return False
    compact = "".join(terms)
    # Match initials, apostrophes and missing or extra spaces across a word boundary.
    if len(compact) >= 3 and compact == "".join(w for w in words if w not in ("and", "the", "of", "y", "de")):
        return True
    for i, word in enumerate(words):
        if word == compact or (len(compact) >= 3 and "".join(words[i:]).startswith(compact)):
            return True
    # Missing words and surname-first input are common. Each term must have
    # its own word, and short terms like "It" must match a whole word.
    for term in sorted(terms, key=len, reverse=True):
        match = next((w for w in words if w == term or len(term) >= 3 and w.startswith(term)), None)
        if match is None:
            return False
        words.remove(match)
    return True


def author_matches(byline, query):
    if contains(byline, query) or canonical_author(byline) == canonical_author(query):
        return True
    # Also accept “HP Lovecraft” and “Iain Banks” for credits with initials.
    for name in byline.split(","):
        words = norm(name).split()
        if len(words) > 2:
            if norm(query) == " ".join([words[0]] + [w for w in words[1:-1] if len(w) > 1] + words[-1:]):
                return True
            if all(len(w) == 1 for w in words[:-1]) and norm(query) == "".join(words[:-1]) + " " + words[-1]:
                return True
    return False


def author_spelling(query, authors):
    """Correct a misplaced double letter only when there's one unambiguous credit."""
    term = norm(query)
    if len(term) < 6 or not re.search(r"(.)\1", term):
        return query
    single = lambda s: re.sub(r"(.)\1", r"\1", s)
    options = set()
    for name in authors:
        if author_matches(name, query):
            return query
        candidate = norm(name)
        if " " not in term and candidate:
            candidate = candidate.split()[-1]
        if len(candidate) == len(term) and single(candidate) == single(term):
            options.add(candidate)
    return options.pop().title() if len(options) == 1 else query


def credit(s):
    return re.sub(r"\s*(?:,?\s+(?:jr|sr)\.?|\(?(?:editor|translator)\)?)$", "", s, flags=re.I).strip()


def filename_text(value):
    """Decode filename separators for display and matching, never for transfer."""
    return re.sub(r"[\s_]+", " ", value).strip()


def without_sequence(title):
    # Unpadded positions need a spaced dash. Keep numeric titles, dates and IDs.
    return re.sub(r"^(?:[1-9]\d?\s+[-–—]\s+|(?:0[1-9]|\[0[1-9]\])(?:\s*[-–—_]\s*|[.)]\s+|\s+))(?=\S)",
                  "", title.strip())


def separate_byline(title, author, query=""):
    """Recover a credited name when a listing repeats the whole title as the author."""
    match = re.fullmatch(r"(.+)\s+by\s+(.+)", title, re.I)
    if not match:
        return title, author
    work, name = (s.strip() for s in match.groups())
    duplicate = norm(clean_title(author, "")) == norm(title)
    if (norm(work) and (duplicate or (not author and norm(query) == norm(work)))
            and not re.search(r"\b(?:read|performed|narrated|voiced)$", work, re.I)
            and 2 <= len(name.split()) <= 6 and not re.search(r"[\d()[\]:]", name)):
        return work, name
    return title, author


# Some rips append a reader's surname, bitrate, date and file size. Require
# the complete technical suffix before removing an otherwise ambiguous name.
RIP_SUFFIX = re.compile(
    r"(?:(?:\s+\([A-Z][a-zA-Z'’-]+\))?\s+\d{2,3}\s*(?i:k(?:bps)?)"
    r"\s+\d{1,2}[.-]\d{1,2}[.-](?:\d{2}|\d{4})\s+\{\d+(?:\.\d+)?\s*(?i:[mg]b)\}"
    r"|\s+B0[A-Z0-9]{8}\s+LC\s+\d{2,3}\s+\d{5}\s+(?:Stereo|Mono))$")


def clean_title(title, author):
    title = RIP_SUFFIX.sub("", without_sequence(title))
    parts = re.split(r"\s+[-–—]\s+|\s+by\s+", title, flags=re.I)
    if len(parts) > 1 and author:
        for part in (parts[0], parts[-1]):
            if norm(part) == norm(author):
                title = title[len(part):] if part == parts[0] else title[:-len(part)]
                title = re.sub(r"^(?:\s*[-–—]|\s+by\s+)|(?:[-–—]\s*|\s+by\s*)$", "", title, flags=re.I)
                break
    return re.sub(r"\s*(?:[\[(]?(?:unabridged|abridged|audiobook|m4b|req)[\])]?\s*)+$",
                  "", without_sequence(title), flags=re.I).strip(" -–—") or title


LANGUAGES = {"English": ("eng", "en"), "Spanish": ("spa", "es", "esp", "espanol", "castellano"),
             "French": ("fra", "fr", "fre", "francais"), "German": ("deu", "de", "ger", "deutsch"),
             "Italian": ("ita", "it", "italiano"), "Portuguese": ("por", "pt", "portugues"),
             "Multilingual": ("mul", "mixed", "multi")}


def language(label):
    label = (label or "").strip()
    value = norm(re.sub(r"^([a-z]{2,3})[-_][a-z]{2}$", r"\1", label, flags=re.I))
    if value in ("", "unknown", "und", "xxx", "undefined", "unspecified", "n a"):
        return ""
    return next((name for name, codes in LANGUAGES.items() if value == name.lower() or value in codes), label)


@dataclass
class Book:
    title: str
    author: str = ""
    narrator: str = ""
    lang: str = ""
    edition: str = ""
    release: str = ""
    shelf: str = ""
    bay: str = ""
    magnet: str = ""
    path: str = ""
    size: int = 0
    files: list = field(default_factory=list)
    chapters: str = ""
    named: bool = False
    tags: bool = False
    cover: bool = False
    codec: str = ""
    channels: int = 0
    kbps: int = 0
    bundle: bool = False
    inferred: bool = False
    direct: str = ""
    parts: int = 0
    golden: str = ""
    soul: str = ""
    free_slot: bool = False
    queue: int = 0
    seconds: int = 0
    # Rounded torrent sizes and listing claims must never drive byte verification.
    reported: dict = field(default_factory=dict)

    # Parallel to files for a Soulseek folder. Older selections contain only a single file.
    track_sizes: list[int] = field(default_factory=list)
    archive: str = ""
    checksum: str = ""

    @property
    def track_format(self):
        return Path(self.files[0]).suffix[1:].lower() if self.soul and self.parts else "mp3"

    @property
    def single_m4b(self):
        return not self.parts and len(self.files) == 1 and self.files[0].lower().endswith(".m4b")

    def __post_init__(self):
        if self.soul or self.inferred:  # Older selections and offline recovery records.
            self.title = filename_text(self.title)
        if self.soul and self.inferred and self.single_m4b and self.title.isdecimal():
            # A folder like "Ann Li 2049" can supply a byline for "1990 - 2049.m4b".
            # Require the file to repeat the title independently of the folder.
            path = PureWindowsPath(self.path)
            folder = filename_text(path.parent.name)
            by, _, number = folder.rpartition(" ")
            if (number == self.title and norm(folder) == norm(self.author) and len(by.split()) >= 2
                    and re.fullmatch(r"(?:(?:19|20)\d\d\s+[-–—]\s+)?" + number, filename_text(path.stem))):
                self.author = by
        if "Audio copyright" in self.reported:  # Older saved listings.
            self.reported = {k: v for k, v in self.reported.items() if k != "Audio copyright"}
        # An exact release can have better credits than the public search listing.
        known = KNOWN.get(self.release, {})
        for key in ("title", "author", "lang", "narrator", "kbps", "channels", "codec", "tags", "cover", "chapters", "named"):
            if known.get(key) and (key in ("title", "narrator") or known.get("tags") or not getattr(self, key)):
                setattr(self, key, known[key])
        self.lang = language(self.lang or self.reported.get("Language"))

    @property
    def published(self):
        return CATALOG["collections"].get(self.release or self.bay, "")

    @property
    def pages(self):
        if self.archive:
            return ["https://archive.org/details/" + self.archive]
        if self.golden:
            return [self.golden]
        return ([f"https://iamgoingtoread.web.app/#book={self.shelf[:12]}"] if self.shelf else []) + (
            [self.bay] if self.bay else [])

    @property
    def collection(self):
        return bool(self.bundle or self.published or BUNDLE.search(self.title))

    @property
    def hidden(self):
        return self.collection or self.lang not in ("", "English", "Spanish")

    def visible(self, title):
        # An explicit title search can still find a specific published collection.
        name = re.sub(r"\s*\([^)]*#\d+\)$", "", self.title)
        return not self.hidden or bool(self.published and self.lang in ("", "English", "Spanish")
                                       and norm(title) and norm(title) in (norm(name), norm(self.title)))

    def annotate(self, text):
        self.bundle |= bool(BUNDLE.search(self.title))
        if not self.edition:
            match = re.search(r"\b(unabridged|abridged|dramatized|dramatised)\b", text, re.I)
            if match:
                self.edition = match[1].lower()
        if not self.lang:
            for marker in re.findall(r"[\[(]([\w-]+)[\])]", text):
                name = language(marker)
                if name in LANGUAGES:
                    self.lang = name
                    break
        if not self.kbps:
            match = re.search(r"\b(\d{2,3})\s*k(?:bps|b/s)\b", text, re.I)
            if match:
                self.kbps = int(match[1])
        codec = re.search(r"\b(HE-AAC|AAC(?:-LC)?|ALAC)\b", text, re.I)
        if codec:
            self.codec = codec[1].upper()
        if re.search(r"\bmono\b", text, re.I):
            self.channels = 1
        elif re.search(r"\bstereo\b", text, re.I):
            self.channels = 2
        self.named |= bool(re.search(r"\b(?:named|titled) chapters\b|chapter titles included", text, re.I))
        if self.named or re.search(r"\b(?:chapterized|chapterised|chapter markers|embedded chapters)\b", text, re.I):
            if not self.chapters:
                self.chapters = "named" if self.named else "present"
        self.tags |= bool(re.search(r"\b(?:fully tagged|complete metadata|embedded metadata)\b", text, re.I))
        self.cover |= bool(re.search(r"\bembedded (?:cover|artwork)\b", text, re.I))


def titles_for(query, author=""):
    for writer, en, es in CATALOG["translations"]:
        if (not author or contains(writer, author)) and norm(query) in (norm(en), norm(es)):
            return [en, es]
    return [query] if query else []


NARRATION = re.compile(
    r"(?:(?:read|narrated|performed|voiced)\s+by|(?:le[ií]d[oa]|narrad[oa]|interpretad[oa])\s+por"
    r"|(?:narrators?|readers?|narrador(?:a|es)?)\s*:)\s*:?\s+\S.*", re.I)
LABEL = re.compile(r"(?:.*\s)?#\s*\d+(?:\.\d+)?|booktrack edition|(?:un)?abridged|(?:a )?novel|"
                   r"(?:19|20)\d\d|\d+\s*k(?:bps)?|m4b|soulseek|golden", re.I)

MINOR_WORDS = set("a an the and but or nor for as at by in of on per to via from into onto upon with "
                  "near off over past than till up down out".split())


def title_case(title):
    """Adjust small words only. Keep names, acronyms and hyphenated words intact."""
    def word(m):
        token = m[0]
        if token.lower() not in MINOR_WORDS:
            return token
        left = title[:m.start()].rstrip(' \t"“‘')
        right = title[m.end():].lstrip(' \t"”’.,!?')
        if not left or left[-1] in ":-–—([{|" or not right or right[0] in ":-–—)]}|":
            return token.capitalize()
        if len(left) == 4 and left.isdecimal() and token.lower() in ("a", "an", "the"):
            return token.capitalize()  # A missing colon after a year, as in 2001 A Space Odyssey.
        if token == "A" and title[m.end():].startswith("."):
            return token  # An initial inside a name.
        return token.lower()
    return re.sub(r"(?<![\w'’.-])[A-Za-z]+(?![\w'’-])", word, title)


EDITION = r"(?:the )?definitive edition"


def without_edition_label(title):
    """A listing and a converted filename can both append the same edition label."""
    title = re.sub(r"\s+\(unabridged\)$", "", title, flags=re.I)
    title = re.sub(r":\s*a novel$", "", title, flags=re.I)
    # Keep the words in a longer subtitle, e.g. “Making the Definitive Edition”.
    main, subtitle = split_title(title)
    if subtitle or re.fullmatch(EDITION, main, re.I):
        return title
    return re.sub(rf"(?:(?:\s*[-–—])?\s+(?:{EDITION}|\({EDITION}\)|\[{EDITION}\]))+$",
                  "", main, flags=re.I).rstrip() or title


def valid_subtitle(value):
    return (isinstance(value, str) and value.strip().casefold() not in ("", "null")
            and not re.fullmatch(EDITION, value.strip(), re.I))


def split_title(title):
    """Split only the first colon-space. A placeholder is never a subtitle."""
    main, _, subtitle = title.partition(": ")
    if not main:
        return title, ""
    return main, subtitle if valid_subtitle(subtitle) else ""


def has_subtitle(title, short):
    main, subtitle = split_title(title)
    return bool(subtitle and norm(short) and norm(main) == norm(short))


def full_title(title, subtitle=""):
    """Match the same edition before and after separating its subtitle."""
    main, embedded = split_title(title)
    if embedded:
        return title
    return f"{main}: {subtitle.strip()}" if main and valid_subtitle(subtitle) else main


def edition_title(book):
    """Keep genuine subtitles and parentheticals. Strip only recognized trailing credits or labels."""
    title = re.sub(r"\.m4b$", "", book.title, flags=re.I).strip()
    while title:
        title = clean_title(title, book.author)
        match = re.search(r"\s*[\[(]([^()\[\]]+)[\])]\s*$", title)
        if match:
            text = match[1].strip()
            if not (NARRATION.fullmatch(text) or LABEL.fullmatch(text)
                    or (book.narrator and norm(text) == norm(book.narrator))):
                break
        else:
            # A plain trailing credit may follow a subtitle containing its own dash.
            match = re.search(r"(?:\s+[-–—|]|,)?\s+(" + NARRATION.pattern + r")$", title, re.I)
        if not match or not match.start():
            break
        title = title[:match.start()].rstrip(" -–—|")
    return title_case(full_title(without_edition_label(title) or book.title))


def work_title(book):
    title = edition_title(book)
    return norm(titles_for(title, book.author.split(",")[0])[0]) if title else norm(book.title)


def matches(book, author, title):
    if author and not (author_matches(book.author, author) or search_match(book.author, author)):
        return False
    return not title or any(search_match(book.title, t) for t in titles_for(title, author))


def merge(books):
    """Collapse only known identical releases. Keep alternative routes."""
    unique = {}
    for b in books:
        key = b.release or b.bay or b.path or id(b)
        if key not in unique:
            unique[key] = b
            continue
        a = unique[key]
        for name in ("author", "narrator", "edition", "lang", "bay", "magnet", "shelf",
                     "direct", "size", "seconds", "path", "kbps", "codec", "channels", "tags", "cover", "bundle"):
            if not getattr(a, name):
                setattr(a, name, getattr(b, name))
        a.reported = {**b.reported, **a.reported}
        if b.named or not a.chapters:
            a.chapters, a.named = b.chapters, b.named
        if len(b.files) > len(a.files):
            a.files = b.files
    return list(unique.values())


def work_key(book):
    author = norm(credit(book.author.split(",")[0])) or book.release or book.bay
    return author, work_title(book)


def grouped(books, title=""):
    groups = {}
    for b in books:
        groups.setdefault(work_key(b), []).append(b)

    def order(pair):
        (_, name), entries = pair
        exact = bool(title) and any(norm(title) in (norm(b.title), name) for b in entries)
        return (not exact, all(b.collection for b in entries),
                not any(len(b.files) == 1 for b in entries), all(b.inferred for b in entries),
                not any(b.parts for b in entries), not any(b.shelf for b in entries), name)
    return [entries for _, entries in sorted(groups.items(), key=order)]


def rank(books):
    """Lexicographic preferences. Bitrate breaks ties only among comparable streams."""
    def quality(b):
        ready = not b.parts and bool(b.soul or b.direct or (b.magnet and len(b.files) <= 1))
        return (ready, bool(b.parts), bool(b.direct or b.magnet), not b.collection, {"English": 3, "Spanish": 2, "": 1}.get(b.lang, 0),
                not b.inferred,
                2 if len(b.files) == 1 else 0 if b.files else 1, b.edition in ("unabridged", ""),
                b.named, 0 if b.chapters == "none" else 2 if b.chapters else 1,
                b.edition == "unabridged", b.tags, b.cover)

    return rank_by(books, quality)


def rank_by(books, quality, tie_breaker=None):
    # Compare bitrates within each codec/channel class, then compare the class winners.
    winners = {}
    for b in books:
        key = (quality(b), b.codec, b.channels)
        if b.codec and b.channels and b.kbps:
            winners[key] = max(winners.get(key, 0), b.kbps)
    def preferred(b):
        q = quality(b)
        best = winners.get((q, b.codec, b.channels), 0)
        route = (bool(b.direct), b.free_slot, bool(b.magnet), bool(b.shelf), -b.queue)
        return (q, not best or not b.kbps or b.kbps == best, tie_breaker(b) if tie_breaker else 0, route)
    return sorted(books, key=preferred, reverse=True)


def preferred_files(books):
    """Prefer language, chapters and direct links for single-file fallback."""
    return sorted(rank(books), key=lambda b: (
        {"English": 0, "": 1, "Spanish": 2}[b.lang],
        not b.named, not b.chapters, not b.direct))
