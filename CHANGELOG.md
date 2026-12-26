# Changelog

Release dates use UTC. [GitHub Releases](https://github.com/aindaco1/audiobook-downloader/releases) contains the versioned packages and update feeds.

## 1.20.8 · 2026-12-26

- Search Internet Archive for public-domain LibriVox recordings with one M4B. Compare versions and choose a recording manually. Wishlist auto-queue and automatic fallback skip this provider.
- Resume interrupted Archive downloads and verify the file against its published checksum when available. If the embedded title or author conflicts with the listing, the wish stays open for review.
- Keep ordered act and scene headings when a play ends with an epilogue.

## 1.20.7 · 2026-12-26

- See your position in a Soulseek peer’s queue when the peer reports it. A fresh confirmation keeps a waiting track alive beyond two minutes.
- Keep manually selected Soulseek downloads queued after a temporary interruption. The Mac app frees the slot and retries in five minutes or when the network changes. Pause, Remove and explicit refusals stop automatic retries.
- See connected seeds alongside the total connected peer count during BitTorrent downloads.

## 1.20.6 · 2026-12-26

- Recover missing narrator and publisher credits, a synopsis and cover art when the opening and closing credits agree with a catalog listing for the same performance. A different cut never supplies the recording ID or chapter times.
- Restore a missing colon when a verified listing separates the same words into a title and subtitle.
- Recognize more spoken chapters after long introductions and when a pause separates a chapter number from its name. Recheck the sequence before replacing existing markers.

## 1.20.5 · 2026-12-26

- Keep accented names consistent in new author folders and tags. Audiobookshelf sync can correct a split accent on a single author with an empty profile. It leaves profiles with a photo, biography or identifier for review.
- Remove trailing “Definitive Edition” labels from titles, subtitles and filenames. Keep real subtitles.
- Keep ordered act and scene names from MP3s, recognize spoken act announcements on unmarked plays, and match short collection headings to the stories they introduce.
- Recognize more publication records for plays and translated books. Skip publisher promotions when choosing a logline.

## 1.20.3 · 2026-12-26

- Keep your place in Wishlist when the list refreshes after a tab switch. **Find editions** uses the standard button width.
- Use the embedded book title and subtitle for numbered placeholder filenames such as `Source 1.m4b` when the author matches.
- Use **Fyodor Dostoevsky** for both spellings of the author's name in new library folders and repaired tags. Wishlist and Audiobookshelf recognize the alternate spelling.

## 1.20.2 · 2026-12-26

- Name verified library files from their final title and optional subtitle. **Scan & Repair** also finds outdated filenames and can hide Finder extensions without changing the audio.
- Use **Check now** for a single Wishlist pass or turn on **Auto-queue** to check immediately, check new additions and repeat every 12 hours by default. Change the interval at any time. Wishlist remembers its scroll position when switching tabs.
- Save a [blank CSV template](https://github.com/aindaco1/audiobook-downloader/blob/v1.20.2/docs/wishlist-template.csv) from Wishlist. New wishes require a title and author. Older wishes without an author stay available for correction.
- Queue one matching M4B per wish. Prefer English, chapter information, richer metadata and higher bitrate for comparable audio before using file size to break ties.
- Check for spoken credits inside the last chapter when the narrator or publisher is missing. Keep named chapters intact.
- Restore missing author suffixes and correct AAC padding offsets in Audiobookshelf when the recording and server data confirm the change.

## 1.20.1 · 2026-12-26

- Keep corrected genres, use consistent author spelling across players and copy English loglines to both Comments and Logline while preserving longer descriptions.
- Check suspect numbered chapters against the recording. Recognize more spoken part divisions, lettered chapters and isolated numbers. Preserve exact audio timing when writing chapter indexes for very long books.
- Enable **Automatically sync verified downloads and repairs** in **Library → Scan & Repair → Audiobookshelf**. The app waits for indexing, checks the file and server again before writing, and reads back the result. Conflicting credits and named chapters stay available for review.

## 1.20.0 · 2026-12-26

- Open **Library → Scan & Repair** to find missing details, suspicious chapters and metadata fixes. Recheck changed files, select repairs and keep each original. The app verifies audio packets before replacing a book.
- Clean escaped line breaks in descriptions, repeated subtitles and author names exported as series. Compare spoken credits with existing credits and flag conflicts for review.
- Check suspicious track boundaries against spoken headings on the Mac. Recognize chapter numbering that restarts in each part and separate a confirmed publisher preview from the ending. Reuse verified corrections for the same recording.
- Optionally compare books with Audiobookshelf after downloads, repairs and scans. Review differences and confirm selected server updates separately.

## 1.19.12 · 2026-12-26

- Check album and author credits across MP3, M4A and M4B tracks before removing year labels. Recognize surname-first credits, preserve genuine titles and keep corrections through later repairs.
- Restore a hidden final chapter when both embedded indexes confirm its name and start. Verify the audio and chapter timing before replacing the original.
- Let Retry Repair complete a matching wish after a skipped repair on a new download. The app checks the saved file against the original transfer and keeps reopened wishes active.

## 1.19.11 · 2026-12-25

- Leave Subtitle empty when a title ends in “: null”. Ignore blank and placeholder values in source tags while keeping genuine subtitles from other fields.

## 1.19.10 · 2026-12-25

- Match Wishlist titles against the author, title and subtitle stored in library files. Move verified downloads to Completed even when the saved filename differs. Keep explicitly reopened wishes active.
- Use English descriptions for all recording languages. Skip foreign summaries and placeholder subtitles, preserve English synopses and flag missing English descriptions.

## 1.19.9 · 2026-12-25

- Store the main title in Title, Album and existing sort fields. Show the subtitle separately in file details. Keep punctuation and any further colons in the subtitle.
- Use both fields for recording lookups, Wishlist checks and alternate downloads. Repeated repairs retain the subtitle without duplicating it.

## 1.19.8 · 2026-12-25

- Let a queued Soulseek book wait while the same peer is sending another book. Once a transfer starts, only its own progress resets the timeout. Recognize numeric titles repeated in folder names when retrying saved selections.
- Remove technical labels from titles, keep genuine subtitles and recover series details and reader credits from matching track tags. Ignore Sound Check data in descriptions.
- Match private catalog credits and subtitles to the individual recording. Support alternate titles and verified local covers.
- Recover MP3 joins split across frames when the overlapping bytes, frame boundaries and decoded sample count agree. Support verified groups of tracks and keep the originals.

## 1.19.7 · 2026-12-25

- Recognize filenames such as “Series Book 1 - Title” when the recording catalog confirms the series, position and book. Save the title and series separately without renaming the file.
- Prefer a verified recording over a conflicting search result. Restore credits for two more recordings, correct a known narrator mix-up and keep author initials from cutting descriptions short.

## 1.19.6 · 2026-12-25

- Recover missing credits on retitled audiobooks when the catalog confirms the original title, author, reader and runtime. Check conflicting publication dates against the work’s publication record and use verified author aliases to find missing covers.
- Recognize two more recordings by their audio, even after tag edits. Restore their narrator and publisher credits and distinguish opening and closing credits from numbered chapters on a verified track list.

## 1.19.5 · 2026-12-24

- Recover a missing narrator from matching Penguin Random House Audio announcements and the embedded Composer credit. An uncertain spelling also needs confirmation from the exact catalog ID. A longer listing cannot supply extra readers.
- Extend a short Credits marker through a verified closing notice without moving chapter starts. Check an earlier original publication year heard in translation credits against the work's publication record.

## 1.19.4 · 2026-12-24

- Repair metadata on older QuickTime audiobooks with multiple playback edits. The app verifies the stored audio packets and the playback instructions separately, so repeated decoder timestamps at a splice no longer block a safe tag repair.
- Recognize numbered Outro markers and check Random House Audio credits against the recording's title, author and closing reader announcement.

## 1.19.3 · 2026-12-24

- Retry joins when a valid Lyrics3v2 text tag at the end of an MP3 trips the decoder. The app keeps the originals, checks every frame and decodes the temporary copies strictly. It also recognizes JPEG covers labeled image/jpg.
- Check opening and closing credits on chaptered Recorded Books titles with a named ending. When both announcements support the Composer spelling, the app can fill in missing narrator and publisher credits without changing chapter times.

## 1.19.2 · 2026-12-24

- Preserve the playback length of older QuickTime audiobooks when rewriting chapter labels exposes padding in the last AAC frame. Choose **Retry Repair** on a previously skipped download. The app still checks the exact duration, audio packets and timestamps before replacing the file.

## 1.19.1 · 2026-12-24

- Use **Find & queue all** beside **Clear Active** in Wishlist to check eligible books immediately.
- Check speech offline with the multilingual Whisper base model included in the Mac app. No separate Python installation or model download is needed.
- Rebuild a damaged Nero chapter index when the same complete QuickTime chapters can be verified independently. Preserve the original and check the audio packets before replacement.
- Keep repeat Soulseek transfers in their private staging files. Stop retrying explicit peer refusals on network changes and skip alternatives that already failed verification for the same download.

## 1.19.0 · 2026-12-24

- Import a CSV of titles and authors into [Wishlist](https://github.com/aindaco1/audiobook-downloader/blob/v1.19.0/docs/user-guide.md#keep-a-wishlist) and export active wishes. Imports skip duplicates across Active and Completed.
- Use **Check & queue now** or enable automatic checks while the Mac app is open. The interval defaults to 12 hours. Each check skips books already in your library or download queue.
- Queue the largest matching single M4B with a listed size. Chapter details and metadata break ties. Review uncertain matches individually.
- Keep verified wishes in **Completed**, newest first. Clear either Wishlist table independently of your files and Downloads history.

## 1.18.0 · 2026-12-23

- Compare a book with selected Harvard LibraryCloud and Library of Congress records. The new [catalog command](https://github.com/aindaco1/audiobook-downloader/blob/v1.18.0/docs/terminal.md#optional-library-records) imports files or runs an explicit Harvard search.
- See the matching title, source and edition year in file details and terminal checks. A matching earlier edition can flag an implausible original year. Library dates and contributor names stay separate from recording dates and narrator credits.

## 1.17.0 · 2026-12-23

- Reconstruct a recognized four-byte shift in indexed MP3 tracks before joining. Require the seek table and two decoders to agree on recovery. Always keep original tracks after audio repairs.
- Write Audiobookshelf-compatible M4B metadata from the app, CLI and terminal menu. Preserve the full player title, separate subtitles for Audiobookshelf, and expose publisher, description, genres, series and identifiers when available.

## 1.16.0 · 2026-12-23

- Sort search results by completed size or network. Estimated sizes for joins use the expected AAC output. Unknown sizes stay last in both directions.
- Choose **M4B only** to show single M4B files and hide results that need joining. Change the view without searching again. The terminal menu and CLI support the same choices.

## 1.15.2 · 2026-12-23

- Strip a trailing bitrate, date and file size together with a parenthesized reader surname before matching a book or naming a download.
- Use a plain hyphen in new filenames and keep subtitle colons in search results and M4B tags. Recognize older files saved with an en dash.

## 1.15.1 · 2026-12-23

- Separate author and title in Soulseek filenames and folders that use underscores for spaces. Use the clean title for new filenames, book tags and metadata searches.
- Keep a matching embedded subtitle when identifying the recording. Check the shorter print title for the publication year when the filename and verified recording agree.

## 1.15.0 · 2026-12-23

- Shorten long silences in compatible AAC audiobooks during repairs and joins. Leave about three seconds of quiet, shift chapter times and keep the uncut original. Turn this off in Settings under After downloading.
- Recognize the encoder delay in Nero HE-AAC recordings that use two different clocks. Metadata and chapter repairs still require every audio packet and timestamp to match.

## 1.14.1 · 2026-12-23

- Strip series positions such as “8 - ” from new filenames and book tags. Preserve titles that start with a number and no separator.
- Match generic “A Novel” labels during catalog lookup and recognize plot sentences ending in quoted dialogue.
- Check shorter clips when speech recognition misses chapter numbers. Recognize repeated detections of one announcement, confirmed epilogues and matching opening and closing credits on Recorded Books editions.

## 1.14.0 · 2026-12-23

- Keep selected single-file downloads that fail verification. Choose **Verify Again** or **Repair & Verify** in Downloads, even after a restart. The terminal menu and CLI also support local recovery.
- Recover a hidden, intact M4B index when a damaged media header obscures it. Keep the original and require a complete packet count and clean decode before saving.
- Retry repairs directly from Completed rows with warnings. Compare audio timestamps exactly across equivalent clock rates and look for a plot sentence in the matched publisher description.

## 1.13.1 · 2026-12-23

- Choose a separate M4B Originals folder in Settings for future backups and source tracks across the app, terminal menu and CLI. Existing originals stay in place.
- Move new repair backups and newly downloaded source tracks to Trash after a verified result with complete metadata and no warnings. This is on by default. Turn off **Move verified originals to Trash** in Settings to keep every original.
- Check all stored packets and decode the audio before accepting an M4B whose playback edits hide packets from the normal count.
- Strip trailing (Novel) and (A Novel) labels from new filenames and book tags before matching metadata. Keep genuine subtitles and other parentheticals.
- Match a single author's exact alternate names on Open Library when looking up the original publication year. Skip catalog commentary about titles and awards when choosing a description.

## 1.13.0 · 2026-12-23

- Multipart joins check for identical tracks and repeated excerpts, including recordings with small speed differences. A match stops the join and identifies the tracks for review. All original files stay in M4B Originals.
- MP3 joins from every provider can repair isolated frame sync damage, repeated byte blocks and a short trailing header on a temporary copy. The repaired track must pass a full frame scan and strict decode.
- Chapter repairs on Opus M4Bs now use the MP4 writer and verify unchanged audio packets and timestamps.

## 1.12.5 · 2026-12-23

- Downloads, joins and repairs look up missing fields even when a private catalog entry is incomplete. The engine checks embedded recording IDs, matches subtitles supplied separately and consults Wikidata for missing or conflicting publication years.
- Soulseek handles folders and files that combine a title and author with “by”. Completed rows show the inspected book title when available.
- Search and Downloads each keep their scroll position when you switch tabs in the Mac app. New search results start at the top.
- Fixed skipped repairs on gapless Nero AAC audiobooks whose chapter timestamps include encoder delay and padding. Renaming numbered tracks now preserves their positions in the playable audio. Duration and packet verification remain strict.

## 1.12.2 · 2026-12-23

- Search highlights known languages beside a globe in the Mac app and shows them on each terminal result. Unknown languages stay blank.
- Downloads, repairs and joins keep existing recording languages, use edition information when available and otherwise tag completed books as English. Language-only repairs preserve audio packets and chapter indexes.

## 1.12.1 · 2026-12-22

- The Mac app, CLI and TUI now write narrator credits to both Narrator and Composer. Named readers are comma-separated. An unnamed cast is credited as “Various”.
- Post-processing removes copyright tags, including Audible book and chapter fields. New listings omit audio copyright.
- Book titles, albums, sort titles and new filenames use lowercase articles and common short prepositions within titles. The first and last words of titles and subtitles keep their capitals.

## 1.12.0 · 2026-12-22

- The Mac app, CLI and TUI now look up original publication years and short descriptions for downloads, repairs and joins. Standardizing metadata clears old Comments and writes a one-sentence description when available. Recording credits and source warnings stay separate.
- **Find missing chapters** can look up recordings without an embedded edition ID. Matching names appear as “Chapter 1: The Crossing” when the timing agrees. Existing names and subtitles stay intact.
- Verified file details show the original publication year and new comment when available.

## 1.11.2 · 2026-12-22

- Improved **Find missing chapters** for audiobooks with disc announcements. When the first pass hears headings but cannot confirm their order, the app retries with shorter clips and checks that every earlier heading still matches.

## 1.11.1 · 2026-12-22

- Fixed a Soulseek disconnect when many peers reply to a search at once. The helper now makes room for the incoming connections without changing system settings.

## 1.11.0 · 2026-12-22

- Scroll long search results more smoothly. Edition details wrap to fit the window and all matches stay in one list.
- Soulseek groups ordered MP3, M4B, M4A and raw AAC parts from one peer and folder. Choose **Join** to verify the folder and convert the parts to one chaptered M4B. The app keeps the original files.

## 1.10.0 · 2026-12-22

- **Find missing chapters** can now use a locally installed Whisper model to recover numbered spoken headings when a download has no usable chapter list. It preserves opening sections and recognizes book divisions.
- **Standardize metadata** renames numbered fragments to chapters while keeping their original positions. Repairs check both chapter indexes, playback duration and audio packets before replacing a file.

## 1.9.1 · 2026-12-22

- Use **Retry Now** when a peer transfer stalls or an older batch is counting down. The app resumes the selected edition from its saved progress.
- BitTorrent resumes check saved pieces without waiting for a connected peer. A stalled transfer at 100% shows **Unverified** until the file passes its checks.

## 1.9.0 · 2026-12-22

- Scroll through all matching works in one list in the Mac app. The edition count appears above the results. **Find & queue** checks the full result set for conflicting authors.
- Choose which networks to search, including for Wishlist. All available providers start checked. Unavailable networks are dimmed. Use the refresh arrow to check again without losing your choices.

## 1.8.3 · 2026-12-21

- Fixed BitTorrent downloads that could stall at 100% when the audiobook shared a piece with another file. Progress now counts only verified bytes of the selected M4B.

## 1.8.2 · 2026-12-21

- Network checks Audible with a fixed public catalog query and verifies the returned metadata. A denied request for `robots.txt` no longer produces a false alarm.
- Stay connected retries promptly when the network changes. It checks a missed heartbeat a second time before closing a session and reports when Soulseek accepts a login but stops responding.

## 1.8.1 · 2026-12-21

- Fixed a delay that could hold up searches, Network checks and download progress while the persistent Soulseek connection was idle or waiting to reconnect.
- Pressing **K** on the terminal home screen now opens the shared Soulseek account directly.

## 1.8.0 · 2026-12-21

- Turn on **Stay connected while the Mac app is open** in Settings to sign in automatically and reconnect after temporary interruptions. This option starts off. You can keep sharing turned off independently.
- The app, keyboard menu and CLI now share the Mac app’s Keychain login and can use one connection for searches and transfers. If you only had a terminal login, use `./m4b soulseek import` to verify and copy it. The original terminal entry stays in Keychain.
- While connected, the app refreshes shared M4Bs about once a minute and rechecks files before queued uploads. Use Network to compare the local index with the file count reported by Soulseek.

## 1.7.0 · 2026-12-21

- Verified downloads clear matching wishlist entries across the app, menu and CLI. Failed verification, skipped repairs and local inspection preserve wishes. Older batch jobs require a verified completion record.
- Manage the Mac login from Settings or Network, or manage the terminal login with **K** and `./m4b soulseek`. See the current session and eligible file count. Test without sharing, replace a verified login or forget it.
- Added a [documentation index](docs/README.md), [Codex handoff](docs/codex-project-handoff.md) and offline packaged-engine verification.

## 1.6.0 · 2026-12-21

- Introduced the editable wishlist, exact-match queueing, partial and Boolean searches, network-change retries for Soulseek and automatic repairs for recognized Golden Audiobooks track damage.

## 1.5.0 · 2026-12-21

- Added source labels to downloads, estimated joined sizes and recording-specific recovery. Improved signed helper checks and Soulseek connection diagnostics.

## 1.4.0 · 2026-12-21

- Expanded provider details, displayed inline notices and standardized chapter names.

## 1.3.0 · 2026-12-21

- Added recording-matched chapter restoration, standardized audiobook tags and simplified the Mac interface.

## 1.2.0 · 2026-12-21

- Added configurable concurrent transfers, a shared Soulseek session and cleanup of numbered filenames.

## 1.1.0 · 2026-12-21

- Added queue management, pause, resume, removal and clearing completed downloads.

## 1.0.2 · 2026-12-21

- Removed narrator credits from filenames and grouped editions by book title.

## 1.0.1 · 2026-12-21

- Kept search available during transfers and gave the signed app its own Soulseek Keychain entry.

## 1.0.0 · 2026-12-21

- Released the Apple silicon Mac app with a shared Python engine, terminal menu and CLI.
