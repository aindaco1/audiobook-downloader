# Audiobook Downloader

Find audiobooks by title or author and keep one chaptered M4B per book. The macOS app, keyboard menu and command line use the same search, download and repair code.

[Download for Apple silicon](https://github.com/aindaco1/audiobook-downloader/releases/latest) · macOS 15 or later

Unzip the download, move **Audiobook Downloader** to Applications and open it. Python, FFmpeg and FFprobe are included. Use the gear or **⌘,** to change folders and processing options. **Check for Updates** uses a signed Sparkle feed on GitHub Releases.

The app checks once after startup when automatic checks are enabled. Sparkle also handles periodic checks. An offline launch leaves the library available. Choose when to install an update and relaunch. The app waits for active work to finish. **Settings → Updates** shows the installed version and last check time. **Check for Updates** also works with automatic checks disabled.

Downloads show the provider and transfer method alongside the title. During fallback the row switches to the new provider, then retains the successful source in history. Older app entries show the original selection when the actual provider was not recorded.

## Using the app

1. Choose **Title** or **Author** and press Return. Individual books come first, with English preferred and Spanish as a fallback. Enable **Include collections and other editions** to broaden results.
2. Choose an edition. **Download** saves a single file. **Join** offers to convert ordered MP3 tracks to one 128 kbps AAC M4B. Joining is lossy and keeps the original tracks. Verified chapter maps are used when available. Without a verified map, the file keeps its track boundaries and labels them Chapter 1, Chapter 2 and so on.
3. **Download** opens **Downloads** immediately. The app runs up to three books at once by default. In **Settings → Downloads**, choose **Concurrent downloads** from 1 to 8. Raising the limit fills the new slots immediately. Lowering it lets existing transfers finish. Add more from **Search** while a transfer waits for peers, downloads or processes audio. Each row shows its own progress. **Pause** releases the slot for the next book. **Resume** puts the book back in the queue. Unfinished app downloads reopen paused after a restart.
4. **Remove** stops a job and removes its row. **Clear Completed** removes only finished entries. Both keep saved books and originals. **Inspect** shows metadata and chapters. Completed files go to `Desktop/Audiobooks/Author Name/Full Title.m4b`. The filename keeps the subtitle and drops padded series positions such as “05”, trailing narrator credits and release labels. Existing copies are preserved. Finder can hide extensions without renaming files. Its global “Show all filename extensions” setting takes precedence.
5. **Network** checks provider reachability from this Mac. A successful connection does not guarantee a search result or available peers. Retrying respects the AudioBook Bay cooldown.

If a book goes 15 seconds without peer progress and another book needs a slot, it moves behind new work. It resumes automatically using the same checkpoint. When all remaining books are waiting for peers, the normal timeout and alternate-source checks run. The concurrency setting applies to the app queue. Separate terminal and batch jobs run independently.

Direct transfers reuse completed tracks and resume partial files when the server confirms the same version and byte range. If the server sends a fresh file, that transfer starts over. Joining and verification can repeat after a pause. Removing a job clears its private direct-download cache. BitTorrent and Soulseek keep their own resumable partial files outside the completed library.

Search covers I Am Going To Read, AudioBook Bay, Golden Audiobooks and optional Soulseek. Direct links can expire. A BitTorrent peer check runs before starting a transfer. If no peers respond, the app can look for another single-file edition before offering to try anyway. On a stall, fallback checks the author, title, language and chapter timing before accepting another source. A missing match leaves the original transfer eligible for retry.

### Search and wishlist

Enter a few words or a surname. Search ignores case and accents and tolerates punctuation, spacing changes, word prefixes and omitted words. Try `crime punishment` or `hemingway`. Use **Add author filter** to narrow title results. A provider can only return books that its own search finds.

| Search | What it does |
| --- | --- |
| `(crime OR mystery) AND punishment` | Looks for either word along with punishment |
| `hemingway NOT mollie` | Excludes Mollie from author matches |
| `"old man" AND sea` | Requires the phrase “old man” and the word sea |

NOT applies first, then AND, then OR. Parentheses change that order. Quote titles that contain operator words. Each alternative needs a positive term. To limit provider traffic, one search can contain up to six alternatives.

**Wishlist** starts with your saved shortlist. Add a title and optional author or bookmark a search result. **Find editions** opens a fresh search. The clock button shows previously saved listings. **Find & queue** uses the first page of results to select an unambiguous, exact, individual M4B in English or Spanish. It favors chapters and direct links. If the match is uncertain or requires a join, review the results and choose the edition yourself. Adding a wish alone never starts a transfer. Removing one or confirming **Clear wishlist** leaves your library and queue untouched.

After a network switch or reconnect, the Mac app retries stalled Soulseek jobs once the new route has settled. It reuses the same transfer and partial file. Paused jobs, removed jobs, completed books, sign-in rejections and file errors stay out of automatic retries. Turn this off in **Settings → Search and transfers**. Keep the app open to observe network changes.

Repairs preserve audio packets, keep a backup in **M4B Originals** and verify changes before replacement. Chapter titles require a known recording or an edition match with aligned times. The app can check Audnexus, Audible metadata and Open Library for suitable artwork. Missing or uncertain data may remain unchanged. Optional local Whisper speech checks are available in the Python edition with a separately installed model.

### Reading results and repairing books

Search notices appear above the results. Select the info button for more details. Data varies by listing and provider.

| Provider | Additional information when available |
| --- | --- |
| AudioBook Bay | Audio file size, separate torrent total, category, torrent creation date, audio copyright year, chapter count and advertised duration |
| I Am Going To Read | Rating and vote count, exact file size from the listing or headers |
| Golden Audiobooks | Combined source size, estimated listening time and joined M4B size, bitrate, channels and sample rate when available |
| Soulseek | Reported duration, bitrate mode, sample rate, bit depth and average peer upload speed |

Golden Audiobooks checks up to 16 KiB at the start of each MP3 under a short time budget. The app caches header information for a day. It displays totals only for a complete set of tracks. The joined estimate assumes 128 kb/s AAC and includes an allowance for the sample table. Artwork and encoder output vary.

If a Golden track fails to decode, the joiner checks for an exact repeated byte block interrupting an MP3 frame or a tiny incomplete final header before an ID3v1 tag. It repairs only temporary copies, checks every frame boundary and repeats strict decoding. Uncertain damage stops the join with the originals intact. The reviewed Chapterhouse Dune edits and 50-marker chapter map still require the exact recording.

The Network tab checks the enabled Soulseek login and requests a server reply without sharing or issuing a search. It leaves an existing session alone. A stall after sign-in can indicate a network restriction or service disruption. Try Refresh on another connection.

A duration marked ≈ is an estimate from file size and bitrate. Source size on a join refers to the original MP3s. The finished M4B may be a different size. Peer speed is a historical average. Availability and speed can change.

In Downloads the same button shows the latest alternate source checks. Inspecting a saved file refreshes its entry from disk.

The default post-processing settings apply to the app, terminal menu and command line. **Standardize metadata** sets Title and Album to the book title, Artist and Album Artist to the author, Genre to Audiobook and Media Kind to Audiobook. Narrator, artwork and publisher stay separate. Existing descriptive genres are preserved in an Original Genre tag.

For files with missing markers or generic numbered tracks, **Find missing chapters** first checks recording fingerprints. Otherwise the engine looks for a specific edition by identifier or a unique title, author, runtime and available narrator match. It requires a complete published table, a duration match within half a second and a local pause at every proposed transition. No recording is uploaded. When no edition matches, the engine preserves the existing boundaries and numbers generic tracks sequentially. It removes leading zeros from chapter numbers and preserves named chapters, subtitles and credits. Without any trustworthy timings, a file with zero markers stays unchaptered. The CLI accepts --no-names to skip online chapter matching.

## Privacy

Use only material you have permission to download and share. No audio, logins, personal shortlists, saved transfers or listening history ship with this project. The JSON resources contain edition reference data, including known chapter timings and cover matches.

- Searches send queries to enabled services. Metadata checks can send title, author and edition identifiers. Peers can see your IP address. BitTorrent transfers can exchange pieces with other peers.
- Soulseek starts off on a new installation. The signed app manages its own dedicated login in macOS Keychain. The terminal has a separate Keychain entry. A locked or inaccessible login leaves the other providers available. When upgrading from the original terminal version, if no app login has been set up, turn Soulseek off and on in Settings to register a dedicated app login. When connected, searches and transfers share verified M4Bs under the selected share folder by default. Other users can see their names and download them. Turn sharing off independently in Settings. No background sharing service runs between sessions.
- The default share folder is `Desktop/Audiobooks`. The share index skips originals, hidden folders, links, other formats and incomplete audio. Use a dedicated folder. The whole Desktop, home and filesystem root cannot be selected for sharing.
- Settings, local search selections, optional saved listings and queue snapshots live under `~/Library/Application Support/Audiobook Downloader`. Keep that directory and CLI JSON output private. macOS may ask for access to the selected folder. Local sockets in the private app directory let searches and parallel downloads use one Soulseek login. The connection closes shortly after the last transfer ends. A peer can still limit how many files it sends at once.

## Terminal

The terminal version requires Python 3.11, FFmpeg and FFprobe.

~~~sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./m4b
./m4b network
./m4b find --author "Jane Austen"
./m4b find --title "Persuasion"
./m4b find --title '(crime OR mystery) AND punishment' --author 'Dostoevsky'
./m4b wishlist add "Persuasion" --author "Jane Austen"
./m4b wishlist
./m4b wishlist remove ITEM_ID
./m4b get RESULT_ID
./m4b check "/path/to/Book.m4b"
./m4b repair --dry-run "/path/to/Book.m4b"
~~~

| Key | Home | Results |
| --- | --- | --- |
| T / A | Title or author | A toggles all editions |
| N | Network status | Next page |
| D | Batch downloads | |
| S | Wishlist | Wishlist |
| + | | Add current result to wishlist |
| K | Toggle Soulseek | |
| C / R | Inspect or repair | R retries the search |
| P / L | | Peer check or copy link |
| Enter | Choose | Save, join, resume or inspect |
| Esc / Q | Quit | Back |

In the wishlist, press **+** to add, **−** to remove, **C** to clear with confirmation or **Enter** to find editions. The terminal and Mac app share the same list.

`./m4b get --output DIR` writes directly to DIR. Run `./m4b get --help` for overrides. The Mac app and terminal share preferences. Restart the terminal menu after changing settings.

## Development

Use an Apple silicon Mac with Xcode, Git and Python 3.11. The build script creates a separate environment, freezes the engine and uses the pinned Podcast Visualizer media runtime. Set FFMPEG_ROOT to a compatible local runtime to skip that checkout.

~~~sh
git clone https://github.com/aindaco1/audiobook-downloader.git
cd audiobook-downloader
./script/build_and_run.sh --verify
M4B_HOME="$(mktemp -d)" dist/env/bin/python -m unittest discover -s tests
swift test --package-path macos -c release
~~~

For a release, update both version fields in script/Info.plist. Set IDENTITY to a Developer ID Application signing identity and NOTARY_PROFILE to a notarytool profile. Run `./script/build_and_run.sh --build` followed by `./script/release.sh`. The latter requires the matching Sparkle key under the bundle ID in Keychain (or set SPARKLE_ACCOUNT for an existing signing key), checks the signature, submits to Apple, staples the ticket and signs the ZIP and feed. Publish the versioned ZIP, appcast.xml and SHA256SUMS together on the matching GitHub release. For a fork, change the bundle ID, update feed and public key before distributing builds.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE) and [third-party notices](licenses/). The release includes library license texts. The interface reuses Podcast Visualizer’s section styling. The optional Python speech model is not distributed with the app.
