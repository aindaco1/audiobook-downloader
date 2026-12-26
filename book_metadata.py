"""Work-level publication data and recording-specific credits for M4Bs."""
from datetime import date
import html
import re
import time

import chapters
import covers
import preferences
import library_records
from description_language import english
from select_books import (LANGUAGES, canonical_author, full_title, has_subtitle, language, nfc, norm,
                          split_title, title_case, valid_subtitle)

FREE = "----:com.apple.iTunes:"
WARNING = FREE + "SOURCE WARNING"
YEAR = FREE + "ORIGINAL YEAR"
PREVIOUS = FREE + "PREVIOUS DATE"
LOGLINE = FREE + "LOGLINE"
LANGUAGE = FREE + "LANGUAGE"
ORIGINAL_GENRE = FREE + "ORIGINAL GENRE"
SHA256 = re.compile(r"[0-9a-f]{64}")
READ_BY = re.compile(r"(?i:read|narrated) by ([A-Z][a-z]+(?: [A-Z][a-z]+){1,3});?")
DESCRIPTIONS = ("ldes", "desc", "©des")
DESCRIPTION_FIELDS = {"description", "long description", "short description", "summary", "synopsis", "logline"}
SERIES_TITLE = re.compile(r"(.+?)\s+(?:Book|Series)\s+0*(\d+(?:\.\d+)?)\s+[-–—]\s+(.+)", re.I)
# Accept the same book-level aliases from MP3 TXXX and MP4 freeform tags.
BOOK_FIELDS = {
    "series": "SERIES", "mvnm": "SERIES", "series part": "SERIES-PART", "mvin": "SERIES-PART",
    "subtitle": "SUBTITLE", "isbn": "ISBN", "asin": "ASIN", "audible asin": "ASIN",
    "publisher": "PUBLISHER", "description": "DESCRIPTION", "genre": "GENRE", "year": "YEAR",
}
COPYRIGHT = {"cprt", "©cpy", "©phg", "copyright", "audiocopyright", "recordingcopyright",
             "copyrightnotice", "copyrightyear", "copyrightowner", "phonographiccopyright"}


def copyright_tag(key):
    return re.sub(r"[\s_-]", "", key.rsplit(":", 1)[-1]).casefold() in COPYRIGHT


def text(value):
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return " ".join(value.split()) if isinstance(value, str) and not re.search(r"[\ud800-\udfff]", value) else ""


def first(tags, key):
    return text((tags.get(key) or [""])[0])


def embedded_language(tags):
    for key in tags:
        if key.rsplit(":", 1)[-1].lower() in ("language", "lang", "©lan"):
            if name := language(first(tags, key)):
                return name


def tag_language(tags, *hints):
    """Keep an explicit language. Only finished books get the English default."""
    name = next(filter(None, map(language, hints)), "English")
    tags[LANGUAGE] = [name.encode()]
    if name in LANGUAGES:
        return LANGUAGES[name][0]
    return name.lower() if re.fullmatch("[a-zA-Z]{3}", name) else None


def narrators(values):
    """Prefer named readers to generic cast labels. A missing single credit stays unknown."""
    names = {}
    cast = len(values) > 1
    for value in values:
        credit = text(value)
        if norm(credit) in ("n a", "not available", "not specified"):
            continue
        for name in re.split(r"\s*(?:,\s*and\s+|[,;|/]|\s+(?:and|&)\s+)\s*", credit, flags=re.I):
            key = norm(name)
            if re.fullmatch(r"(?:various|multiple)(?: narrators?| artists?| readers?| voices)?|"
                            r"(?:full |ensemble |a full )?cast|ensemble|others|more|et al|"
                            r"(?:reader|narrator) \d+", key):
                cast = True
            elif key not in ("", "unknown", "unknown narrator", "uncredited", "none", "tbd"):
                names.setdefault(name.casefold(), name)
    return ", ".join(names.values()) or ("Various" if cast else "")


def subtitle_values(values):
    return [v for v in values if valid_subtitle(text(v))]


def clean_subtitles(tags):
    # Clean all namespaces before resolving aliases so an empty canonical
    # tag cannot hide a real subtitle from a different tag editor.
    for key in list(tags):
        if key.startswith("----:") and norm(key.rsplit(":", 1)[-1]) == "subtitle":
            kept = [v for v in subtitle_values(tags.pop(key))
                    if text(v) != first(tags, "©nam")]
            if kept:
                tags[key] = kept


def clean_description(value):
    """Remove literal line breaks from exported JSON without unescaping prose."""
    raw = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
    if not isinstance(raw, str) or "\\n" not in raw:
        return value
    clean = re.sub(r"[ \t]*(?:(?:\\r)?\\n[ \t]*)+", " ", raw).strip()
    return clean.encode() if isinstance(value, bytes) else clean


def check_fields(tags):
    author = norm(first(tags, "©ART"))
    series = FREE + "SERIES"
    # A position belongs to the explicit series, or to Grouping when that is the only series.
    numbered = (series if first(tags, series) else "©grp") if first(tags, FREE + "SERIES-PART") else None
    for key in ("©grp", series):
        if key != numbered and author and len(tags.get(key, [])) == 1 and norm(first(tags, key)) == author:
            del tags[key]
    for key, values in list(tags.items()):
        if key in DESCRIPTIONS or (key.startswith("----:") and norm(key.split(":")[-1]) in DESCRIPTION_FIELDS):
            tags[key] = [clean_description(v) for v in values]


def field_warnings(tags):
    subtitle = norm(first(tags, FREE + "SUBTITLE"))
    if subtitle and subtitle in {norm(first(tags, key)) for key in ("©nam", "©ART", FREE + "SERIES", "©grp")}:
        return ["Subtitle repeats a credit or series. Check the edition."]
    return []


def standardize(tags, readers=()):
    """Apply the same M4B fields to source tags, joins and catalog credits."""
    clean_subtitles(tags)
    for key in ("©ART", "aART", "soar", "soaa"):
        if tags.get(key):
            tags[key] = [nfc(name) for name in tags[key]]
    values = list(tags.get("©nrt", []))
    for key in list(tags):
        field = norm(key.rsplit(":", 1)[-1]) if key.startswith("----:") else ""
        if copyright_tag(key):
            del tags[key]
        elif field in ("narrator", "narrators", "read by"):
            values.extend(tags.pop(key))
        elif field in BOOK_FIELDS:
            canonical = FREE + BOOK_FIELDS[field]
            if key != canonical and canonical not in tags:
                tags[canonical] = tags.pop(key)
            if field in ("series", "mvnm", "subtitle"):
                tags[canonical] = [title_case(text(v)).encode() for v in tags[canonical]]
    for key, alias in (("©pub", "PUBLISHER"), ("desc", "DESCRIPTION"), ("©day", "YEAR")):
        if not first(tags, key) and (value := first(tags, FREE + alias)):
            tags[key] = [value]
    name = narrators(values)
    if name in ("", "Various"):
        name = narrators(readers) or name
    # Older conversions put a standalone reader credit or ten Sound Check
    # words in the description. Preserve real prose and conflicting credits.
    credits = {}
    for key in DESCRIPTIONS:
        if len(tags.get(key, [])) != 1:
            continue
        line = first(tags, key)
        if match := READ_BY.fullmatch(line):
            credits[key] = match[1]
        elif re.fullmatch(r"[0-9A-Fa-f]{8}(?: [0-9A-Fa-f]{8}){9}", line):
            del tags[key]
    if len(set(credits.values())) == 1:
        reader = next(iter(credits.values()))
        if not name and first(tags, "©wrt") in ("", reader):
            name = reader
        if name == reader:
            for key in credits:
                del tags[key]
    if name:
        tags["©nrt"] = [name]
        tags["©wrt"] = [name]
        for key in ("soco", "©com"):
            if key in tags:
                tags[key] = [name]
    check_fields(tags)
    return tags


def set_title(tags, title):
    tags["©nam"] = tags["©alb"] = [title]
    for key in ("sonm", "soal"):
        if key in tags:
            tags[key] = [title]


def fill_description(tags):
    if not first(tags, "desc"):
        description = first(tags, "ldes") or first(tags, "©des") or first(tags, "©cmt")
        if description:
            tags["desc"] = [description]


def subjects(values):
    """Ignore format labels and preserve the spelling of each distinct subject."""
    genres = {}
    for value in values:
        for genre in re.split(r"[/;]", text(value)):
            if norm(genre) not in ("", "audiobook", "audiobooks", "audio book", "spoken word", "luisterboek", "unknown"):
                genres.setdefault(genre.strip().casefold(), genre.strip())
    return list(genres.values())


def audiobookshelf(tags, chapter_match=None):
    """Expose book fields to FFprobe while retaining the native M4B credits."""
    clean_subtitles(tags)
    title = first(tags, "©nam")
    main, subtitle = split_title(title)
    # Preserve conflicting source text until the edition can be resolved.
    existing = first(tags, FREE+"SUBTITLE")
    if main and title != main and (not subtitle or not existing or existing.casefold() == subtitle.casefold()):
        set_title(tags, main)
        if subtitle:
            tags[FREE+"SUBTITLE"] = [subtitle.encode()]
    if publisher := first(tags, "©pub"):
        tags[FREE+"PUBLISHER"] = [publisher.encode()]
    if date_tag := year(first(tags, "©day")[:4]):
        tags[FREE+"YEAR"] = [date_tag.encode()]
    fill_description(tags)
    if asin := chapters.identifier(tags):
        tags[FREE+"ASIN"] = [asin.encode()]
    elif chapter_match:
        recording_id(tags, chapter_match.get("asin"))

    # Audiobookshelf splits a single genre string on semicolons. Keep the
    # original values and the audiobook media kind for other players.
    if genres := subjects(tags.get(ORIGINAL_GENRE, [])):
        tags["©gen"] = ["; ".join(genres)]


def recording_id(tags, value):
    """Only use a verified recording match, and never displace a conflicting ID."""
    if not any(tags.get(key) for key in chapters.ID_FIELDS) and re.fullmatch(r"[A-Z0-9]{10}", text(value)):
        tags[FREE+"ASIN"] = [text(value).encode()]


def year(value):
    s = str(value)
    if re.fullmatch(r"[1-9]\d{3}", s) and int(s) <= date.today().year:
        return s


def sentences(value):
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return []
    blocks = re.sub(r"<(?:br\b[^>]*|/p)>", "\n", html.unescape(value[:8192]), flags=re.I)
    clean = re.sub(r"<[^>]*>", " ", blocks)
    boundary = (r'(?<!\bMr\.)(?<!Mrs\.)(?<!\bDr\.)(?<!\b[A-Z]\.)'
                r'(?:(?<=[.!?])|(?<=[.!?]["”]))\s+(?=[A-ZÁÉÍÓÚÑ¿¡℗©])|[\r\n]+')
    return re.split(boundary, clean)


def english_line(value):
    line = text(value)
    if english(line) and all(english(s) for s in sentences(line) if len(s) >= 35 and s != line):
        return line
    return ""


def synopsis(value):
    """One intact English sentence. Skip reviews, links and download notices."""
    for sentence in sentences(value):
        line = re.sub(r" +([,.!?])", r"\1", text(sentence))
        ending = line.rstrip('"”')
        if (35 <= len(line) <= 240 and line.isprintable() and ending.endswith((".", "!", "?"))
                and not ending.endswith("..") and not re.search(r"\b[A-Z]\.$", ending)
                and not line.startswith(('"', '“'))
                and not re.search(r"https?://|www\.|@|\[|\]|©|℗|\b(?:download|audiobook|narrated|"
                                  r"unabridged|copyright|bestseller|praise for|read by|performed by|torrent|"
                                  r"one of the most (?:important|acclaimed|celebrated)|^the (?:novel|title) (?:is|was)|"
                                  r"first published|is an? (?:\d+ )?(?:\w+ )?novel|written by|"
                                  r"^presents the original text|^it was among|^only once in a|^it has been .{1,40} years since|"
                                  r"^at last,? one of|^for (?:more than |over )?.{1,30} years,? .{1,40}publish\w*)\b",
                                  line, re.I)
                and english(line)):
            return line
    return ""


def descriptions(tags, line):
    """Keep English long descriptions intact, including alternate player tags."""
    for key in list(tags):
        alias = norm(key.rsplit(":", 1)[-1]) if key.startswith("----:") else ""
        if key not in DESCRIPTIONS and alias not in DESCRIPTION_FIELDS:
            continue
        values = [clean_description(v) for v in tags.pop(key)]
        for value in values:
            line = line or synopsis(text(value))
        kept = [v for v in values if english_line(v)]
        if kept:
            tags[key] = kept
    return line


def undated_listing(title):
    """Candidate only. Require independent album or catalog evidence before using it."""
    wrapped = r"(?:\(\d{4}\)|\[\d{4}\])"
    if match := re.fullmatch(rf"(\d{{4}}\s+[-–—]|{wrapped}(?:\s+[-–—])?)\s+(.+)", title):
        return match[2] if year(match[1].strip("()[]")[:4]) else ""
    if match := re.fullmatch(rf"(.+)\s+({wrapped})", title):
        return match[1] if year(match[2][1:-1]) else ""
    return ""


def work(title, author):
    """A local catalog can resolve translations, collections and ambiguous dates."""
    try:
        rows = preferences.read(preferences.HOME / "book-metadata.json", [])
    except (OSError, RecursionError):
        return
    title, author = norm(title), norm(author)
    if isinstance(rows, list) and title and author:
        matches = []
        for row in rows:
            if (not isinstance(row, dict) or not norm(text(row.get("title")))
                    or norm(text(row.get("author"))) != author):
                continue
            listed = text(row.get("listed_title"))
            if title in (norm(text(row["title"])), norm(listed), norm(undated_listing(listed))):
                matches.append(row)
        if len(matches) == 1:
            return matches[0]


def private_credits(info, field, fingerprint):
    """A work match alone cannot identify the reader or publisher."""
    rows = info.get("recordings", [info])
    if not isinstance(rows, list):
        return
    candidates = [r for r in rows if isinstance(r, dict) and SHA256.fullmatch(text(r.get(field)))
                  and text(r.get("narrator")) and text(r.get("publisher"))]
    if not candidates:
        return
    key = fingerprint()
    if field == "packet_sha256":
        matches = [r for r in candidates if chapters.same_recording(r, key)]
    else:
        matches = [r for r in candidates if key == r[field]]
    if len(matches) == 1 and SHA256.fullmatch(key):
        return {k: text(matches[0].get(k)) for k in (
            "narrator", "publisher", "subtitle", "misattributed_reader", "misattributed_publisher")}


def work_byline(name):
    """Allow known author spellings and the Polish barred L in work catalogs."""
    return norm(canonical_author(name)).replace("ł", "l")


def wikidata_year(title, author, *, check_publication=False):
    """Accept a single year explicitly attributed to this work and writer, never an adaptation."""
    data = covers.lookup("https://www.wikidata.org/w/api.php", action="wbsearchentities",
                         search=title, language="en", limit=30, format="json")
    rows = data.get("search")
    if not isinstance(rows, list):
        return
    years, works = set(), set()
    for row in rows:
        if not isinstance(row, dict) or norm(text(row.get("label"))) != norm(title):
            continue
        description = text(row.get("description"))
        description = re.sub(r"^(.+?) by (?:the \w+ author )?(.+), first published in (\d{4})$",
                             r"\3 \1 by \2", description)
        match = re.fullmatch(r"(?:(\d{4}) )?(?:(?:science fiction )?novel|novella|book|short story|"
                             r"memoir|play|tragedy|comedy play) by (.+)", description, re.I)
        if not match or work_byline(match[2]) != work_byline(author):
            continue
        if year(match[1]):
            years.add(match[1])
        elif not match[1] and check_publication and re.fullmatch(r"Q\d+", text(row.get("id"))):
            works.add(row["id"])
    if len(works) > 1:
        return
    if works:
        claims = covers.lookup("https://www.wikidata.org/w/api.php", action="wbgetclaims",
                               entity=works.pop(), property="P577", format="json")
        try:
            for claim in claims["claims"]["P577"]:
                if claim.get("rank") == "deprecated":
                    continue
                value = claim["mainsnak"]["datavalue"]["value"]
                if value["precision"] < 9 or not re.match(r"^\+\d{4}-", value["time"]):
                    return
                years.add(value["time"][1:5])
        except (KeyError, TypeError, AttributeError):
            return
    if len(years) == 1:
        return years.pop()


def work_author(row, author):
    names = row.get("author_name")
    if not isinstance(names, list) or not names:
        return False
    # Open Library flattens all authors' aliases into a single list.
    aliases = row.get("author_alternative_name")
    if len(names) == 1 and isinstance(aliases, list):
        names = names + aliases
    return any(work_byline(text(name)) == work_byline(author) for name in names)


def published_work(title, author):
    data = covers.lookup("https://openlibrary.org/search.json", title=title, author=author,
                         fields="key,title,author_name,author_alternative_name,first_publish_year", limit=8)
    rows = data.get("docs")
    if not isinstance(rows, list):
        rows = []
    matches = [r for r in rows if isinstance(r, dict) and norm(text(r.get("title"))) == norm(title)
               and work_author(r, author)]
    years = {year(r.get("first_publish_year")) for r in matches} - {None}
    published = (next(iter(years)) if len(years) == 1
                 else wikidata_year(title, author, check_publication=True))
    info = {"year": published if not years or published in years else None}
    # Conflicting publication dates don't invalidate a matching work description.
    if not matches:
        return info
    key = text(matches[0].get("key"))
    if re.fullmatch(r"/works/OL\d+W", key):
        time.sleep(1)  # Open Library's anonymous request rate.
        record = covers.lookup("https://openlibrary.org" + key + ".json")
        if record.get("key") == key and norm(text(record.get("title"))) == norm(title):
            info["logline"] = synopsis(record.get("description"))
    return info


def set_publication(tags, published):
    previous = list(tags.get(PREVIOUS, []))
    for key in list(tags):
        if key == "©day" or key.casefold() == YEAR.casefold():
            for old in tags.pop(key):
                if text(old) and text(old) != published:
                    previous.append(text(old).encode())
    if previous:
        tags[PREVIOUS] = list(dict.fromkeys(previous))
    tags["©day"] = [published]
    tags[YEAR] = [published.encode()]


def apply_credits(tags, credits, *, online):
    """Keep a conflicting credit. Treat the cast of another cut as spelling evidence only."""
    reader = credits["narrator"]
    if first(tags, "©nrt") not in ("", reader):
        return False
    title, author = first(tags, "©nam"), first(tags, "©ART")
    if credits.get("publisher") == "Random House Audio":
        if norm(first(tags, "©pub")) not in ("", "penguin random house audio", "random house audio"):
            return False
    if credits.get("confirm_reader"):
        if not online or not covers.credited_reader(chapters.identifier(tags), title, author,
                                                    credits["publisher"], reader):
            return False
    standardize(tags, [reader])
    tags.setdefault("©pub", [credits["publisher"]])
    original = year(credits.get("original_year"))
    translated = year(credits.get("translation_year"))
    if (online and original and translated and original < translated
            and first(tags, "©day") == translated and not year((work(title, author) or {}).get("year"))
            and wikidata_year(title, author, check_publication=True) == original):
        set_publication(tags, original)
    return True


def catalog_line(row):
    return synopsis(row.get("publisher_summary")) or synopsis(row.get("merchandising_summary"))


def restore_separator(tags, row):
    """Restore a missing colon only when the file already has the entire catalog title."""
    title = first(tags, "©nam")
    main, sub = text(row.get("title")), text(row.get("subtitle"))
    if (main and valid_subtitle(sub) and not split_title(title)[1] and not first(tags, FREE+"SUBTITLE")
            and title.casefold() == f"{main} {sub}".casefold()):
        set_title(tags, title_case(full_title(main, sub)))


def apply_performance(tags, notice, seconds, artwork):
    """A different cut can confirm the performance, but never supplies an ID or timing."""
    if any(tags.get(k) for k in chapters.ID_FIELDS):
        return
    title = full_title(first(tags, "©nam"), first(tags, FREE+"SUBTITLE"))
    author = first(tags, "©ART")
    row = covers.performance_product(title, author, **notice)
    if not row:
        return
    credits = dict(narrator=row["narrators"][0]["name"], publisher=row["publisher_name"])
    if (first(tags, "©pub") not in ("", credits["publisher"])
            or first(tags, "©wrt") not in ("", credits["narrator"])
            or not apply_credits(tags, credits, online=True)):
        return
    restore_separator(tags, row)
    if not first(tags, "©cmt") and (line := catalog_line(row)):
        tags["©cmt"] = [line]
        tags[LOGLINE] = [line.encode()]
    if artwork and not tags.get("covr") and row.get("asin"):
        if image := covers.upgrade(tags, seconds, jacket_asin=row["asin"]):
            tags["covr"] = [image]


def series_title_matches(album, short):
    return bool(norm(short)) and norm(album) in (norm(short), norm("The " + short))


def compatible_series(tags, prefix):
    series, position, title = prefix.groups()
    return (norm(series) and norm(title)
            and norm(first(tags, FREE+"SERIES")) in ("", norm(series))
            and first(tags, FREE+"SERIES-PART") in ("", position))


def series_edition(tags, prefix, author, seconds):
    """Require the catalog to confirm the entire series prefix before splitting it."""
    series, position, title = prefix.groups()
    asin = chapters.identifier(tags)
    if not asin and any(tags.get(key) for key in chapters.ID_FIELDS):
        return
    if not compatible_series(tags, prefix):
        return
    reader = first(tags, "©nrt") or first(tags, "©wrt")
    row = covers.catalog_product(title, author, seconds, reader, asin=asin) or {}
    links = row.get("series")
    authors = row.get("authors")
    if (isinstance(links, list) and len(links) == 1 and isinstance(links[0], dict)
            and isinstance(authors, list) and len(authors) == 1 and isinstance(authors[0], dict)
            and norm(text(authors[0].get("name"))) == norm(author)
            and norm(text(links[0].get("title"))) == norm(series)
            and text(links[0].get("sequence")) == position
            and norm(text(row.get("title"))) == norm(title)
            and norm(first(tags, "©pub")) in ("", norm(text(row.get("publisher_name"))))):
        return row


def apply(tags, seconds, *, online=False, listed_title="", recording=None, tracks_sha256=""):
    """Enrich a normalized copy. Never derive a first publication from an audio release."""
    tags = dict(tags)
    title, author = first(tags, "©nam"), first(tags, "©ART")
    for key in list(tags):
        if key == "©cmt" or key.casefold() in ((FREE + "comment").casefold(), (FREE + "comments").casefold()):
            old = first(tags, key)
            if old.startswith("Source MP3s contain damaged frames."):
                tags[WARNING] = [old.encode()]
            del tags[key]
    known = norm(title) and norm(author) not in ("", "unknown author")
    info = dict(work(title, author) or {}) if known else {}
    edition = {}
    original_title = title
    if text(info.get("listed_title")) and not has_subtitle(title, text(info["title"])):
        title = text(info["title"])
    if known and online and not info and not recording and (prefix := SERIES_TITLE.fullmatch(title)):
        edition = series_edition(tags, prefix, author, seconds) or {}
        if edition:
            series, position, title = prefix.groups()
            info = dict(work(title, author) or {})
            if not info.get("series"):
                info.update(series=series, position=position)
    if tracks_sha256 and not recording:
        recording = private_credits(info, "tracks_sha256", lambda: tracks_sha256)
    if recording:
        title = full_title(title, text(recording.get("subtitle")))
    if title != original_title:
        set_title(tags, title)
    line = english_line(info.get("logline"))
    if recording:
        if not year(info.get("year")):
            info["year"] = recording.get("year")
        line = line or english_line(recording.get("logline"))
        if first(tags, "©pub") in ("", recording["publisher"]):
            apply_credits(tags, recording, online=online)
    curated_year = year(info.get("year"))
    local = bool(line)
    if known and online:
        narrator = first(tags, "©nrt")
        if narrator == "Various":
            narrator = ""
        if not year(info.get("year")) or not local:
            found = published_work(title, author)
            if not year(info.get("year")):
                info["year"] = found.get("year")
            line = line or english_line(found.get("logline"))
        if not edition and (not line or not narrator or not first(tags, "©pub")):
            asin = chapters.identifier(tags)
            if asin or not any(tags.get(key) for key in chapters.ID_FIELDS):
                composer = first(tags, "©wrt") if len(tags.get("©wrt", [])) == 1 else ""
                edition = covers.catalog_product(title, author, seconds, narrator, asin=asin, composer=composer) or {}
            main = text(edition.get("title"))
            original = covers.original_title(edition)
            if original and norm(original) == norm(title):
                # Keep the work's title and year. The reissue can restore lost punctuation.
                if original.casefold() == title.casefold() + "?":
                    set_title(tags, title + "?")
            elif main and not year(info.get("year")):
                if norm(main) != norm(title):
                    info["year"] = wikidata_year(main, author)
                elif has_subtitle(main, listed_title):
                    # The verified recording and filename agree on the shorter print title.
                    time.sleep(1)
                    info["year"] = published_work(listed_title, author).get("year")
    published = year(info.get("year"))
    if published and not curated_year:
        # A printed edition can disprove a later proposed first publication.
        # It cannot establish a replacement year, even for an exact title.
        evidence = library_records.match(title, author)
        if evidence and norm(evidence[2]) == norm(title) and evidence[4] and int(published) > evidence[4]:
            published = None
        # A later translation already displaced by a verified original may
        # still be the only exact English title in the work search.
        current = year(first(tags, YEAR))
        if published and current and current < published and published.encode() in tags.get(PREVIOUS, []):
            published = None
    if published:
        set_publication(tags, published)
    if text(info.get("series")):
        tags[FREE+"SERIES"] = [text(info["series"]).encode()]
        if re.fullmatch(r"\d+(?:\.\d+)?", str(info.get("position"))):
            tags[FREE+"SERIES-PART"] = [str(info["position"]).encode()]
    restore_separator(tags, edition)
    recording_id(tags, edition.get("asin"))
    readers = edition.get("narrators")
    names = [r.get("name") if isinstance(r, dict) else r for r in readers] if isinstance(readers, list) else []
    if not first(tags, "©pub") and text(edition.get("publisher_name")):
        tags["©pub"] = [text(edition["publisher_name"])]
    # Prefer the exact edition, then the work and the last verified English logline.
    if not local:
        line = catalog_line(edition) or line or synopsis(first(tags, LOGLINE))
    had_description = "desc" in tags
    line = descriptions(tags, line)
    if line:
        tags["©cmt"] = [line]
        previous = first(tags, LOGLINE)
        if previous and previous != line and first(tags, "desc") == previous:
            tags["desc"] = [line]
        tags[LOGLINE] = [line.encode()]
        if had_description:
            fill_description(tags)
    return standardize(tags, names)
