# Roadmap

See the [changelog](CHANGELOG.md) for shipped features. These proposals have no promised release dates. Keep one shared engine and preserve existing libraries and settings.

## Next checks

| Question | Evidence needed |
| --- | --- |
| Can another peer retrieve a shared file? | Use two consenting clients and a generated M4B in a dedicated folder. Verify listing and transfer, repeat with sharing off, and confirm originals and unrelated files stay hidden. |
| Does retry work across real network changes? | Start a controlled stalled job, switch networks, and verify one retry on the same job. Retain partial bytes and leave paused jobs alone. Document server login, server reply and peer response separately. |
| Does the updater work on a fresh Mac? | Install a previous public ZIP in Applications on another supported machine, upgrade through the signed feed and confirm the helper, settings, wishlist and queue still work. |

## Internet Archive provider

Start with clearly public-domain LibriVox items that offer one complete M4B over HTTPS. Keep the recording choice visible. Defer other collections, accounts, borrowing, ZIP extraction and MP3 joins.

### What the live check showed

On 2026-12-26 an [Advanced Search](https://archive.org/advancedsearch.php) for `collection:librivoxaudio AND mediatype:audio AND title:"As You Like It" AND creator:"William Shakespeare"` returned three recordings. All three list the same filename, `AsYouLikeIt_librivox.m4b`, with different byte counts. The file format is `Audiobook`. Filtering search results by the string `M4B` would miss them. The [third recording](https://archive.org/details/as_you_like_it_version_3_2012_librivox) also has three MP3 encodings of each section. An isolated trial used a temporary provider adapter and the existing `audio.stream`. An Archive mirror resumed the third M4B at byte 1,572,864 with HTTP 206 and an ETag. All 81,135,083 bytes matched Archive’s file checksum. Full inspection found six named chapters.

Raw titles produced three work groups. Moving only a trailing `(version N)` into `Book.edition` gave one work with three distinct recordings. The unnumbered recording qualified for Wishlist selection when marked direct, even without confirmed narration or chapters.

The third file’s embedded title is `AsYouLikeIt_librivox`. Both Wishlist and fallback correctly rejected it as a title mismatch. Its tags also lack a narrator, date, publisher, language, cover and English description. Start with manual selection and show incomplete credits for review.

### Implementation order

1. **Prove discovery in Python.** Add `archive_org.py` with `search` and `open_file`. Use the existing search plans to build escaped field queries for `/advancedsearch.php` with JSON output. Request ten identifiers per page, filter locally with the existing matcher and check at most five candidates per search using the [metadata API](https://archive.org/developers/md-read.html). Cache responses with `Client.cached`. Follow the [Archive access guidance](https://archive.org/developers/bots.html) and honor `Retry-After`. A provider error should leave other results available.
2. **Map one file to one edition.** Recheck collection, audio type and public-domain designation. Skip restricted or dark items, private files, unsafe paths, ambiguous sets and unknown sizes. Select by case-insensitive `.m4b` suffix. Map creator, title, language, item ID, filename and exact byte size to `Book`. Keep version labels in `edition` and genuine subtitles in the title. Set `files=[filename]` and `path="{identifier}/{filename}"`. Derive the stable `ia-` release ID from that path. The current checkpoint key already includes `path`, so equal-sized files stay separate. Reuse `merge`, grouping and ranking. Never use upload dates as publication dates.
3. **Reuse direct downloads.** Route the canonical `/download/{identifier}/{filename}` through `audio.download` and `audio.receive` to the new provider’s `open_file`. In `net.py` allow a bounded redirect chain for this provider only, checking HTTPS, host and path on every hop. Reject off-domain targets, login pages and changed files. Reuse `checked_audio`, validator-based resume, inspection, repair and exclusive publication. Verify the source checksum when available before any edits. Keep mirror URLs out of saved selections.
4. **Expose one source.** Register `archive` in `network.SITES`, route through `finder` search and lookup, and use the existing Networks picker, HTTPS label, CLI source choices and terminal menu. Return the item page for Copy Link. Exclude Archive from `wishlist.recommend` and `fallback.routes` for the first release. Keep the shared recording checks strict.

### Acceptance checks

Use synthetic search and metadata responses plus a local HTTP fixture. Cover duplicate filenames across items, repeated search hits, multiple encodings, missing or conflicting rights, an unsafe redirect, throttling, a stale validator, interrupted resume and a mismatched recording. Check legacy tickets and excluded sources. Repeat the interruption test through the app in a temporary library. Verify the checksum, preserve all six headings and keep the mismatched wish open. Before enabling automatic selection, test a positive match with verified recording, title, author and language. Only a verified transfer may complete a wish. Run the [normal test suites](docs/testing.md) before release.

## Possible improvements

- Give a book that stays on the wishlist after verification a short explanation when the title or author is ambiguous. Keep automatic removal conservative.
- Expand chapter coverage only with edition-specific evidence. Add fixtures for different readings of the same book and reject mismatched timing tables.
- Automate the offline checks on a clean macOS worker. Use disposable directories and generated audio. Keep signing and publication separate.

## Constraints

Preserve individual titles, chapter accuracy, free sources and explicit control of sharing. Avoid adding a second catalog, background sharing service or duplicate queue policy without a concrete need. Revisit priorities when a reproducible failure affects a reader.
