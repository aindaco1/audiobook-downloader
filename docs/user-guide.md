# Using Audiobook Downloader

[Install the app](../README.md) · [Terminal guide](terminal.md) · [Troubleshooting](troubleshooting.md)

## Find a recording

Choose **Title** or **Author**. In title mode, **Add author filter** narrows results to a writer. Return runs the search. Case, accents, punctuation and spacing are normalized locally. You can omit words or use a surname. Each remote service still decides what its search returns.

Under **Networks**, all available providers start checked. Uncheck any you want to skip for subsequent searches, including searches from Wishlist. Choose at least one network. Your choices last until you quit the app. Download fallback and sharing have separate settings.

Unavailable networks are dimmed. Use the refresh arrow to check again or open **Network** for details. Scheduled Wishlist checks recheck unavailable providers once per interval and respect cooldowns. A provider that comes back keeps your previous choice. To use Soulseek, first enable **Search Soulseek** in Settings.

| Input | Expected behavior |
| --- | --- |
| `crime punishment` | Can match *Crime and Punishment* |
| `hemingway NOT mollie` | Matches Hemingway author credits while excluding Mollie |
| `(crime OR mystery) AND punishment` | Requires punishment and either of the other words |
| `"old man" AND sea` | Keeps the phrase together and also requires sea |

NOT binds first, followed by AND, then OR. Parentheses change the order. Quote titles containing operator words. Use a positive term in every branch. The limit is six alternatives across both fields.

Scroll through all matching works in one list. Individual works appear first. **Include collections and other editions** reveals additional recordings, languages and bundles. Broad searches can take longer while the app checks each listing. Search notices explain which providers returned partial results. Use the info button for more listing details.

Under **Editions**, sort by **Completed size** or **Network** in either direction. Completed size uses the listed audio size or the estimated size after joining. Unknown sizes stay last. **Preferred** restores the original order. Check **M4B only** to show listings that identify a single M4B file. This hides split files, including split M4Bs. These controls update the list immediately and keep your choices until you quit.

In the Mac app, **Search** and **Downloads** each remember where you scrolled while the window stays open. When new results arrive, only **Search** returns to the top.

The globe shows the edition’s language when the provider supplies it or the listing has an explicit marker such as `[es-MX]`. Results without that information leave it blank.

| Provider | Transfer | Useful listing details when available |
| --- | --- | --- |
| I Am Going To Read | Direct HTTPS or join | File size, chapter data, ratings and votes |
| AudioBook Bay | BitTorrent | Audio size, torrent total, category, creation date, duration and chapter count |
| Golden Audiobooks | Direct HTTPS or join | MP3 count, combined source size, estimated duration and joined size, rate and channels |
| Internet Archive | Direct HTTPS | Public-domain LibriVox recordings, version, language and M4B size |
| Soulseek | Peer to peer or join | Track count, size, duration, bitrate mode, sample rate, bit depth, free slot or queue and historical upload speed |

A listing describes what the provider reports. The completed file is inspected separately. A torrent total can include artwork and extras. Golden estimates use short reads of the MP3 headers, up to 16 KiB per track. Combined totals require a complete set. The estimate for a join assumes 128 kb/s AAC and sample table overhead. Artwork and encoder output affect the result.

### Choose a LibriVox recording

Select **Internet Archive** under **Networks**. Use a specific title and author. The app checks up to five matching items per results page and shows public-domain recordings with one M4B. Turn on **Include collections and other editions** to compare versions. **Copy Link** copies the address of the recording’s Archive.org page.

Choose the recording yourself. Wishlist auto-queue and automatic fallback skip Internet Archive. The app checks the item again before downloading or resuming and compares the finished file with its published checksum when available. A conflicting or missing embedded title or author leaves the wish active for review.

## Keep a wishlist

Add a title and author under **Wishlist**, bookmark an edition in Search or choose **Import CSV…**. Both fields are required. If a listing lacks an author, the bookmark opens the form with the title filled in. Use **Add author…** to correct an older title-only wish. Wishlist keeps your scroll position when you switch tabs, including while the list refreshes.

### Bring in a list

Choose **Save CSV template…** or download the [blank template](wishlist-template.csv). Leave the headings in place and enter one book per row. Save as UTF-8 CSV. Quote fields that contain commas.

~~~csv
title,author
Persuasion,Jane Austen
"Goodbye, Mr. Chips",James Hilton
~~~

Import merges into **Active**. It skips duplicates anywhere in the file or either Wishlist table, including differences in case, accents, spaces and punctuation. If a row is invalid, fix the reported line and try again. The original list stays intact. **Export active…** writes only active titles and authors. Choose a new filename.

### Check for books

- **Auto-queue every** starts off. Turn it on to check the list immediately and repeat every 12 hours, or enter another whole number of hours. New wishes you add, bookmark or import in the app are checked as soon as possible without delaying the next full check. Importing the same list again checks only new additions.
- **Check now** runs one full check even when Auto-queue is off. Changing the interval or finishing a full check starts a new countdown. **Stop check** leaves existing downloads alone.
- **Find editions** opens Search so you can choose a recording yourself. Its menu offers **Check this book** to queue a match for just that wish. The clock button shows old saved listings.

Checks search one book at a time using the networks selected in Search. You can keep using Search. Books already in the library or Downloads are skipped. Keep the Mac app open. After sleep or relaunch, one overdue full check runs when a selected network is available. Network choices reset at launch.

The app requires an exact full title, including any subtitle, and a matching author. It considers single M4Bs in English or Spanish with a known size. It skips collections, joins, split recordings, known abridgments, dramatizations and listings with zero chapters or one marker. Unknown chapter details can still qualify.

Checks prefer English, then Spanish. Within a language, named chapters rank above other reported chapters, followed by unknown chapters. Next come listings with more evidence of narrator, tags, artwork, runtime and an unabridged edition. When the codec and channel count match, a higher reported bitrate wins a tie. Listed audio size and source availability break remaining ties. Provider details can be incomplete. If no recording qualifies, the wish stays active.

**View download** opens Downloads. Wishlist selections stay on the chosen edition even if alternate sources are enabled. Review a stalled job or a prompt there. **In library** blocks another automatic download. It appears when a file is at the expected path or when its embedded full title and author match in the library, even under a different filename.

### Completed wishes

Successful verification moves matching wishes to **Completed**, newest first. Older wishes without an author stay active until corrected or removed. A failed transfer, skipped repair, pause or inspection of an existing file leaves the wish active. If saving the list fails, the verified book stays in the library.

For new downloads with a skipped repair, **Retry Repair** can finish verification after a restart. The app checks that the file still matches the transfer before repairing it. An edited or replaced file requires a separate repair and cannot complete the wish this way. Older downloads without this check keep their existing status.

When you open Wishlist, check it, add or import titles, or export Active, the app also looks for earlier verified downloads. It reads the title, subtitle and author from M4Bs in the library’s author folders and checks the saved download record. This catches books listed under a series number or an earlier title. A file without a verified transfer record stays **In library** on Active. Adding a completed wish individually reopens it even if the old download is still present.

**Clear Active** and **Clear Completed** each affect only their own table. Both keep your files and Downloads history. Clearing history in Downloads leaves Wishlist alone.

## Manage transfers

**Download** switches to Downloads. The row shows the provider and protocol in use, including a switch to a fallback. Search remains available. Use **Settings → Downloads** to change the limit from one to eight simultaneous jobs. The default is three. Raising the limit fills free slots. Lowering it lets running jobs finish.

**Pause** releases a slot. **Resume** queues that job again. **Remove** stops a job and drops its private HTTP checkpoints. **Clear Completed** clears history. Saved books and originals stay on disk. Interrupted active jobs reopen paused. Terminal transfers and the older batch runner operate separately.

**Retry Now** appears after 15 seconds without peer progress or during an older batch's retry countdown. It restarts the job when a slot is free. For a batch download the app first looks up the exact saved edition, then takes over the transfer. If it cannot identify the edition, the batch keeps the job.

When a selected single M4B finishes transferring but fails verification, Downloads keeps a private copy across restarts. **Verify Again** checks the stored packets, decodes the entire recording and saves it as received if it passes. **Repair & Verify** can also restore an intact index hidden by a damaged media header. It keeps the damaged original in M4B Originals and runs normal book repairs, which may look up metadata online. Neither action downloads the audiobook again. Missing audio cannot be reconstructed from an index.

Choose **Remove** and confirm to discard a retained copy. Downloads that never finished still use the regular resume controls. Multipart joins reuse their original tracks. For a saved book with warnings, choose **Retry Repair** in Completed.

New BitTorrent downloads check for peers first. Resuming checks saved pieces even without peers. Progress counts verified bytes of the selected M4B, excluding artwork and extras even when they share a torrent piece. A full bar marked **Unverified** still needs a successful file check.

With fallback enabled, a stalled single-file download you selected can trigger a search for the same work. A join stays with the selected tracks. After 15 seconds without peer progress, a waiting book can yield its slot to a new one. A direct transfer resumes only if the server confirms the same version and byte range. A paused join may repeat decoding, encoding and verification.

Keep the Mac app open to retry interrupted Soulseek jobs. Manually selected downloads stay queued with a retry time five minutes ahead and free their slot. **Retry Now** skips the wait. A network change can also restart a stalled job, including a Wishlist selection. **Settings → Search and transfers** controls these retries separately from alternate sources. Explicit peer refusals wait for a manual retry or a different edition after fallback. Paused jobs, sign-in rejections and storage failures require your attention. Each job skips alternatives that already failed file or recording verification. To reconsider one, select it in a fresh search.

In **Network**, **Audible metadata** checks for one catalog result using *Pride and Prejudice* by Jane Austen. It tries the US catalog first and falls back to the UK when needed. It stops on a rate limit. No title from your library or searches is used.

Soulseek search results show the peer’s queue size at search time. Downloads asks for your waiting file’s position after five seconds and about every 45 seconds thereafter. Some peers never report a position. A fresh confirmation or another file receiving bytes from the same peer lets a new track wait beyond two minutes. Once a file starts, only its own progress resets the timeout. BitTorrent downloads show how many connected peers are seeds.

When a Soulseek folder ends in a number that the M4B filename repeats as the book title, the app can separate the number from the writer’s name. This also applies to saved selections on retry. An alternative still has to pass the title, author, language and chapter checks.

## Soulseek account

The Mac app, [terminal menu and CLI](terminal.md#soulseek-account) use one Keychain login. Open **Manage Soulseek Account…** in Settings or Network to check the saved username. If you had two logins, the app login is now shared. The older terminal login stays in Keychain.

### Stay signed in

1. In **Settings**, choose a dedicated **Share on Soulseek** folder. Check **Share completed M4Bs during Soulseek sessions**. Turn that switch off if you want to stay signed in without uploading.
2. Enable **Search Soulseek**, then turn on **Stay connected while the Mac app is open**. This second switch starts off, including after an upgrade.
3. Check **Network** for the current connection or use **Refresh** in the account sheet. The app signs in now and at launch, checks for server replies, and retries temporary interruptions. While sharing, it refreshes the list of eligible books about once a minute.

If the app is waiting to reconnect, a network change wakes it after the route settles. A working session stays open. The app checks a missed heartbeat once more before reconnecting. This works independently of the setting for retrying stalled downloads.

Quitting the Mac app ends its connection. Turning off **Stay connected** returns to connecting only for searches and transfers. Turning off **Search Soulseek** disables the provider across all three interfaces and keeps your login. A separate terminal session can still run when the Mac app is closed.

**Idle** means signed out. **Signed in** shows the active client and how many files it indexed. **Eligible** counts files that pass local checks. While signed in, use **Network → Refresh** to compare the local index with the file count reported by the Soulseek server. None of these counts proves a peer has received a file. See [security and privacy](../SECURITY.md).

### Manage the shared login

Turn off **Stay connected** and finish Soulseek activity before testing, changing or forgetting a login.

- **Test Login** signs in without sharing or searching, checks for a server reply and closes the test session.
- **Test & Save Login** replaces the shared login after a successful test. An unused name may create an account. This leaves the search switch unchanged.
- **Forget Login** deletes the shared Keychain entry after confirmation and turns off Soulseek everywhere. You can lose a generated password this way. The remote account remains.

## Files, chapters and sound

The app reads underscores as spaces in Soulseek filenames and folders. For example, `Ann_Li__-_On_the_Road.m4b` saves as `Ann Li/On the Road.m4b`. It also strips release details such as `(Baker) 64k 06.20.10 {175mb}` before matching the title. A surname in parentheses alone stays in the title unless it matches a known narrator.

After verification, downloads and repairs in a matching author folder use `Title - Subtitle.m4b` or `Title.m4b` when there is no subtitle. For example, **Orbit: The Return of the Moon** saves as `Orbit - The Return of the Moon.m4b`. A name collision keeps both files and shows a warning.

For numbered placeholders such as `Source 1.m4b`, `File_01.m4b` or `Track 02.m4b`, repair can use the embedded book title when its author matches the folder. A chapter label alone is insufficient. A numeric book title such as **1984** keeps its number.

**Scan & Repair** can also find older filenames and visible extensions. Selecting a repair reapplies the Finder preference even when the tags need no changes. If you use another library server, let it index the new names.

Choose **Library → Open Folder** to open the download folder. Configure downloads and Soulseek sharing separately. The default library is `~/Desktop/Audiobooks`. Each author gets a folder. Both **Fyodor Dostoyevsky** and **Fyodor Dostoevsky** use the **Fyodor Dostoevsky** folder for new books and the same byline on repair. Existing author folders stay in place until you move the files. The app strips padded series positions, one- or two-digit positions followed by a spaced dash, and trailing narrator credits. A listing called **8 - Orbit** becomes **Orbit.m4b**. Titles such as **12 Angry Men** keep their numbers. Finder's global extension setting takes precedence.

In **Settings → Folders → M4B Originals**, choose a dedicated folder for repair backups and source tracks. Keep it separate from downloads and sharing. The app uses that folder directly, with a subfolder for each author in the library. **Use Default** puts future originals beside the library (`~/Desktop/M4B Originals` by default). Existing files stay in place. To retry a join with previously saved tracks, select the folder that holds them.

**Move verified originals to Trash** is on by default. It applies to the backup made by a new repair or the tracks downloaded for a new join. The finished book must pass verification with no warnings, have chapters, cover art, a title, album, author, narrator, publisher, language, original publication year and description. Turn it off before processing to keep every original, especially if you want the source audio after a lossy join.

Existing backups and reused track sets stay in place. If the originals change, a track folder contains extra files or Trash is unavailable, the app keeps the originals. The file details show the outcome. You can recover trashed originals until the Trash is emptied.

If the folder is unavailable, reconnect the drive or choose another folder. Joins require a usable location. A downloaded M4B stays unchanged if its backup fails.

**Standardize metadata** splits a book title at the first colon followed by a space. It can restore a missing colon when a verified catalog entry divides the same words into a title and subtitle. For *Orbit: The Return*, Title, Album and existing sort titles contain *Orbit*. Subtitle contains *The Return*, visible in **File details**. The app ignores empty subtitles and the placeholder “null”, including in *Orbit: null*. When no real subtitle remains, it omits the tag. If two real subtitles conflict, the app keeps both original texts.

[Audiobookshelf](https://audiobookshelf.org/docs/documentation/libraries/book-library/directory-structure/#file-metadata) can retain an old subtitle after a file repair. If a player still displays “null”, [sync the book](#compare-with-audiobookshelf) and refresh the player’s library.

Artist and Album Artist use the same Unicode spelling of the author, including accents. The media kind stays Audiobook. A corrected Genre takes priority over older import tags. The app ignores format labels such as “Spoken Word” when looking for subjects and falls back to Audiobook. Cover lookup can upgrade artwork when it finds a suitable match.

The engine reads ID3 book fields from MP3 tracks and writes native M4B tags. It exposes the publisher, publication year, language, description, series, sequence, ISBN and Audible ASIN when available. It keeps a supplied synopsis or uses the logline for Description. In Audiobookshelf, give file metadata priority to use these fields. Each book below the library root needs its own folder or Audiobookshelf can group several books together. Tagging leaves the download layout unchanged.

The app, CLI and TUI share these settings. Standardization writes the same reader credit to **Narrator** and **Composer**, replacing previous composer credits when a narrator is known. It separates names with commas and uses **Various** for an unnamed cast. An unknown reader alone doesn’t imply a cast. A composer credit alone doesn’t identify a reader.

Book titles, albums, existing sort titles, series and subtitles use lowercase articles and common short prepositions (up to four letters) between the first and last words. The rule keeps the spelling of names and applies to new filenames. The engine drops trailing labels such as **(Novel)**, **[A Novel]** and **The Definitive Edition** from new filenames and book titles before looking up metadata. It also ignores **Definitive Edition** as a standalone subtitle. Repairs keep named chapters and remove copyright fields, including the extra book and chapter tags in Audible files. Original backups and source tracks retain their tags.

On a repair or a join, the engine looks for an English sentence in your [private catalog](terminal.md#private-book-metadata), a matching book description or the embedded synopsis. It writes that sentence to **Comments** and **Logline** and keeps longer English descriptions. The language check runs locally and leaves the recording language unchanged. If there is no suitable English text, the engine clears the old comment and reports the gap. You can supply an English logline in your catalog and run Repair again. Source damage warnings stay separate.

The **Year** field uses the original publication year from the private catalog or a matching [Open Library](https://openlibrary.org/) work. For a single author, an exact alternate name on the same record can match a name written in another script. If the year is missing or conflicting, the app checks [Wikidata](https://www.wikidata.org/) for a single year matching the title and author. A different old date stays in Previous Date. When the year is uncertain, the existing date stays under Released.

Missing fields are looked up even if the private catalog already supplies some details. For recording credits, the app checks the Audible edition ID when present, the title (including a separately listed subtitle), author, duration and any named narrator. An uncertain credit stays blank. **Inspect** refreshes the title and other details shown under **Completed** from the saved file.

When a catalog lists a recording under a new title, the app can use an explicit “Originally published as” subtitle. The original title, author, runtime and single reader must match. A verified author alias on a single-author Open Library record can also supply a missing jacket.

For listings such as **Voyages Book 1 - Orbit** or **Voyages Series 01 - Orbit**, the app can save **Orbit** as the title and **Voyages** and **1** as the series and position. It checks the recording catalog for a matching book, author, runtime, series and position. For MP3 joins, matching album and author tags on every track can also confirm the shorter title. The same check can remove a parenthesized year from the listing without treating it as a publication date.

The app can fill a missing narrator from a standalone credit like **Read by Jo Day** in an M4B description or repeated in every MP3 track’s comments. It keeps ordinary track comments and Sound Check numbers out of the book description. A complete audio profile appended to a title, such as **B012345678 LC 64 22050 Stereo**, is ignored during matching.

For known recordings, the app can confirm credits by checking the audio packets even after someone has edited the tags. This match takes priority over the search result’s reader. It can also correct a known wrong reader copied into both Narrator and Composer. A matching chapter timeline lets it relabel numbered tracks that include opening and closing credits. It keeps named chapters and their start times.

**Standardize metadata** and **Join** write the book’s **Language** tag and fill in missing audio-track language codes. The recording’s own metadata takes priority, followed by verified recording details and the selected edition’s language. If none is available, the completed book gets English (`eng`). Search and read-only checks never assume English.

**Standardize metadata** also renames numbered fragments such as “Fragment 01” to “Chapter 1” at the same position. It keeps named stories, subtitles and credits.

For plays, **Join** keeps ordered act and scene titles, including an optional final Epilogue, when every MP3 has a matching heading. If a recording has only a single placeholder chapter, the app can recover numbered acts when two speech checks agree on the act, play and writer. For collections, a short heading and the next story can share one label when the catalog matches the existing track boundaries.

Some older QuickTime books stop playback partway through the final AAC frame. When writing chapters exposes the rest of that frame, the app restores the original endpoint if the timing table confirms it. The audio stays intact. Choose **Retry Repair** for a book previously skipped with “Audio format or duration changed.”

If **Unreadable M4B metadata** appears alongside **Unmarked tail**, choose **Retry Repair**. A damaged chapter index can hide a final chapter recorded with zero duration. The app restores it through the end of the audio only when QuickTime and Nero agree on its exact start and name and every earlier chapter matches the existing list.

On QuickTime books assembled from multiple segments, the decoder can repeat timestamps at a splice. The app checks the stored packets, decodes the audio and verifies that the playback instructions stayed identical. Choose **Retry Repair** if a previous version reported “Unable to check all original audio packets.”

**Find missing chapters** first checks recording fingerprints and edition metadata. A matching [Audnexus](https://audnex.us/) table can supply titles when the boundaries agree. For missing or suspect tracks, new timings require a complete table, a runtime match within half a second and local pauses at new transitions. For suspect numbered chapters the table must also contain a named section. The app keeps existing starts within 0.15 seconds of the catalog. On very long recordings, it can use a slower chapter clock while preserving exact audio timing and checking both chapter indexes.

When a downloaded M4B has missing or suspect markers, the app can also listen for spoken headings. It samples short clips around pauses in English or Spanish recordings at least five minutes long. It requires at least four consecutive headings starting at Chapter 1. It recognizes part divisions and lettered chapters such as 2A. A number spoken alone must agree across short and long clips. A separate opening gets its own marker. Pauses alone never create chapters.

The app can recognize a numbered part after a long introduction and a chapter number separated from its title by a short pause. If a heading is unclear, the app retries with shorter clips. A shorter pass must confirm all earlier headings and form a complete sequence. Overlapping clips can identify the same heading twice. An epilogue needs confirmation from two clip lengths.

For English recordings from Recorded Books, the app can fill in missing credits when both the opening and closing announcements identify the same book, author and narrator. When both readings support a spelling in Composer, the app can use that spelling. Composer alone is insufficient. On an unchaptered recording, a confirmed closing announcement can get an End Credits marker.

With **Find missing chapters** enabled, the Mac app checks for a closing marker in the last three minutes. If the narrator or publisher is missing and there's no closing marker, a recognized publisher announcement at the start can trigger a check after pauses near the end. This credit check leaves chapter times alone. If the two announcements don't confirm the recording, missing credits stay blank.

Some recordings repeat the title, author, reader and performance copyright year at both ends. When a single catalog listing confirms all four and identifies the publisher, the app can fill missing credits, restore a subtitle and look for a synopsis and cover. A different cut of the same performance never supplies a recording ID or chapter times.

The app also checks Outro markers, including numbered disc tracks. For Random House Audio, the opening must identify the title, author and reader. The reader must identify themselves at the end and name the same author and edition. A repeated anniversary edition can confirm a small spelling difference in the closing title.

For Penguin Random House Audio, the app can check a final **Credits** marker against the opening and the name in Composer. If the spoken surname is uncertain, the same reader must appear in the catalog entry for the file’s embedded ID. This lets a shorter recording keep its own narrator when the catalog also credits an introduction. The app extends the final marker only when it can confirm that up to 30 seconds of unmarked audio finishes the closing notice. Chapter starts stay in place.

If the spoken credits identify an earlier original publication and a later translation, the earlier year also needs a matching Wikidata publication record. A year in your private catalog takes priority.

The Mac app includes multilingual Whisper base and checks speech offline. The app never uploads audio or saves transcripts. The [terminal](terminal.md) still uses a local Python installation of `openai-whisper` with `~/.cache/whisper/base.pt`. If the model is unavailable or the sequence is uncertain, the app keeps the existing timing. Leave both settings on for automatic repairs on future M4B downloads.

**Join** converts ordered tracks to one 128 kb/s AAC M4B. This is lossy. The engine saves the tracks in **M4B Originals** before conversion, aligns channel counts and sample rates, then encodes once. It uses a verified chapter map or embedded M4A and M4B chapters when available. Otherwise each track starts a chapter.

For MP3, M4A and M4B joins, the app drops a leading year and dash or a bracketed year when every track agrees on the shorter album and author. It recognizes surname-first credits. A listing year alone never sets the publication year. Other parenthetical text stays unless a [private catalog entry](terminal.md#private-book-metadata) identifies an alternate title or the text is a recognized credit or edition label.

The app, CLI and TUI check every join for identical decoded tracks. For tracks at least 45 seconds long, they also compare loudness patterns at several points to spot repeated excerpts, even at slightly different speeds. A match stops the join and identifies the tracks. Review the originals before choosing another edition. A repeated track can mean part of the book is missing.

Some older MP3 sets split one recording partway through audio frames. **Retry** can rejoin a constant-rate MPEG-2 recording when each pair shares an exact block of bytes, all the frames line up and the decoded sample count matches. The app checks for digital silence before dropping a partial repeat of the final padding. It keeps the original files. For files that combine several original tracks, a [verified grouping](terminal.md#private-book-metadata) can explain gaps in the track numbers.

If an MP3 fails to decode, the engine checks for a repeated byte block, an incomplete trailing header or damaged frame sync bits that agree with both neighboring frames once restored. It also recognizes a four-byte shift between block boundaries when an embedded VBRI seek table confirms the affected span. Two decoders must recover the expected sample count for this reconstruction. A clean decode cannot guarantee every original syllable survived.

A valid Lyrics3v2 text tag after the last MP3 frame can also cause a decode error. The app checks the tag's position and field lengths before removing it from a temporary copy. Retry the failed join to use the saved tracks.

Repairs run on temporary copies before the join. The engine scans all frames and requires a clean decode. If it cannot verify a repair, it stops the join. After any audio repair the original tracks stay in **M4B Originals** even when automatic cleanup is on. Routine tagging still follows your cleanup setting.

Soulseek can show one **Join** result for 2–255 public files numbered consecutively from 1 in the same peer’s folder. Each set must use a single format from MP3, M4B, M4A or raw ADTS AAC. Review the title and track count before confirming. The app checks the folder listing again before downloading and stops if the filenames or sizes differ. A peer that limits search results or refuses folder requests can prevent a join. Search again or choose another edition. Wishlist checks never pick a join automatically.

**Settings → After downloading → Shorten silences of 30 seconds or more** is on by default. Repairs and joins check compatible AAC-LC books for sustained near-silence. A brief tape click can interrupt a long pause. The app leaves about three seconds of quiet and skips cuts that would cross a chapter marker. It moves later markers with the audio and keeps the uncut original or source tracks in M4B Originals, even with automatic cleanup on.

The app copies whole audio packets without another encode. It verifies every retained packet, timestamp, chapter and the full decode before accepting a cut. If the trim fails verification, the app keeps the full audio and can still repair the metadata. Other formats and unsupported timing layouts keep their audio intact. Turn off shortening to preserve long pauses during repairs. **Inspect** and the [CLI check command](terminal.md) never edit a book.

### Scan and repair

Once transfers finish, choose **Library → Scan & Repair… → Scan Library**. The scan inspects local M4Bs in the download folder and subfolders. It skips links, hidden folders, partial files and originals. It writes a private index and leaves the books alone. Subsequent scans reuse results for unchanged files. Select **Recheck unchanged files** to start fresh, including after you update the private catalog.

**Select Ready** selects books with a proposed fix and no review warnings. Command-click to choose other rows. **Repair Selected…** runs the usual catalog checks and enabled cover and chapter checks. It can fix a known issue even when a different detail still needs review. Files awaiting **Retry Repair** stay in Downloads. A library repair always retains a backup in M4B Originals, verifies the audio packets and leaves long pauses intact. It refreshes completed file details without completing wishes.

The app cleans escaped line breaks such as `\n` in description tags and removes an unnumbered series or grouping that simply repeats the author. A conflicting spoken narrator needs corroboration from a matching single-reader catalog edition with the embedded recording ID. Other conflicts stay visible for review. Verified changes are stored privately by audio fingerprint, duration, author and title. Another performance of the same book gets its own check.

With **Find missing chapters** enabled, the app also checks generic tracks, unusually long, short or evenly spaced numbered chapters, and conflicting spoken numbers. It can detect chapter numbering that restarts with each part. Replacing an existing multi-marker timeline requires a second reading of the new spoken sequence. A publisher preview needs a confirmed closing announcement followed by a confirmed preview. Named sections survive this check. Unresolved cases keep their existing boundaries.

### Compare with Audiobookshelf

Expand **Audiobookshelf** in Scan & Repair. Enter the server URL, library ID and API key for your [Audiobookshelf server](https://api.audiobookshelf.org/). Use HTTPS or a loopback URL on the same Mac. The connection is optional. Its details stay in Keychain until you disconnect.

Turn on **Automatically sync verified downloads and repairs** for future Mac app saves in the library. Existing connections stay manual until you enable it. While open, idle and online, the app retries pending updates once a minute, allowing up to a day for indexing. Closing the app preserves pending updates. Turning off automatic sync or disconnecting clears them. If a book is still waiting, rescan it in Audiobookshelf. A server outage leaves local processing available.

For existing books, scan after Audiobookshelf has indexed the files. Review the fields shown for each row and use **Sync Selected…**. Scans leave the server unchanged.

Both sync modes require a unique single-file match by relative path, filename, size, duration and book credits. If each author has a separate source folder, the server path must also match the author folder and filename together. The app can fill missing credits and genres, clean a placeholder subtitle or description, remove a false author series and copy chapters over a missing or generic server index. It rechecks proposed changes and reads back the result.

Two authors can look identical when an accent is stored as a separate character. New author folders and standardized author tags use Unicode NFC, keeping the accent. If Audiobookshelf scanned the file before repair, sync can correct an equivalent spelling on a single author with an empty profile. It leaves a profile with a photo, biography or identifier for review. For an older file, repair it first. In Audiobookshelf, check the linked books and biographies before merging. Renaming a duplicate to the exact name of an existing author in the same library moves its books to the existing profile and removes the renamed profile.

The app can restore a missing **Jr** or **Sr** on a single author when the recording ID, title, narrator and rest of the name agree and the server author profile has no picture, biography or identifier. It can also correct AAC timing on the server when encoder padding explains every boundary and all chapter names match. Other conflicting credits, subtitles and named chapters stay available for review.

### Library evidence

After [indexing catalog records](terminal.md#optional-library-records),
open file details to see the catalog source, record number, title match,
available alternate title and earliest matching edition date in the index.
This evidence uses the normalized title and author. It does not identify the
audio edition. A directly matching earlier edition blocks a later automatic
first-publication suggestion. Alternate titles are advisory. Catalog dates
never become original years or recording dates. Private catalog dates retain
priority. Translators and library contributors never replace reader credits.
