# Using Audiobook Downloader

[Install the app](../README.md) · [Terminal guide](terminal.md) · [Troubleshooting](troubleshooting.md)

## Find a recording

Choose **Title** or **Author**. In title mode, **Add author filter** narrows results to a writer. Return runs the search. Case, accents, punctuation and spacing are normalized locally. You can omit words or use a surname. Each remote service still decides what its search returns.

| Input | Expected behavior |
| --- | --- |
| `crime punishment` | Can match *Crime and Punishment* |
| `hemingway NOT mollie` | Matches Hemingway author credits while excluding Mollie |
| `(crime OR mystery) AND punishment` | Requires punishment and either of the other words |
| `"old man" AND sea` | Keeps the phrase together and also requires sea |

NOT binds first, followed by AND, then OR. Parentheses change the order. Quote titles containing operator words. Use a positive term in every branch. The limit is six alternatives across both fields.

Individual works appear first. **Include collections and other editions** reveals additional recordings, languages and bundles. Search notices explain which providers returned partial results. Use the info button for more listing details.

| Provider | Transfer | Useful listing details when available |
| --- | --- | --- |
| I Am Going To Read | Direct HTTPS or join | File size, chapter data, ratings and votes |
| AudioBook Bay | BitTorrent | Audio size, torrent total, category, creation date, duration and chapter count |
| Golden Audiobooks | Direct HTTPS or join | MP3 count, combined source size, estimated duration and joined size, rate and channels |
| Soulseek | Peer to peer | File size, duration, bitrate mode, sample rate, bit depth, free slot or queue and historical upload speed |

A listing describes what the provider reports. The completed file is inspected separately. A torrent total can include artwork and extras. Golden estimates use short reads of the MP3 headers, up to 16 KiB per track. Combined totals require a complete set. The estimate for a join assumes 128 kb/s AAC and sample table overhead. Artwork and encoder output affect the result.

## Keep a wishlist

Type a title and optional author in **Wishlist**, then choose **Add**. Or use the bookmark next to an edition in Search. Saving a wish sends no search and starts no download. On first use the app imports the local shortlist, grouping duplicate editions under one work.

- **Find editions** runs a fresh search. The clock button opens old saved listings when available.
- **Find & queue** considers the first page. It requires an exact normalized title, a single matching author, an individual M4B, English or Spanish and no known abridgment or unusable chapter count. Unknown chapter details can still be eligible. Named chapters and direct transfers improve the preference. Review uncertain matches and joins yourself.
- **View download** takes you to an existing job. **In library** means a file exists at the expected path. Inspect that file to see its actual metadata.
- The minus button removes one wish. **Clear wishlist** asks for confirmation. Both actions preserve your files, downloads and provider records.

After a download passes final verification, the app removes matching wishes, including title-only entries. A wish with a different author or a different full title stays. For example, a wish for *Orbit* by A. Writer survives a download of *Orbit* by B. Writer. A wish for *Orbit* without an author is fulfilled by either recording. Use the full title and author if that distinction matters.

A failed transfer, interrupted verification, skipped repair or inspection of an existing file leaves the wish alone. Missing optional tags can produce a warning on a verified book. If the list cannot be saved, the book stays in the library and the completion report explains how to remove the wish manually.

## Manage transfers

**Download** switches to Downloads. The row shows the provider and protocol in use, including a switch to a fallback. Search remains available. Use **Settings → Downloads** to change the limit from one to eight simultaneous jobs. The default is three. Raising the limit fills free slots. Lowering it lets running jobs finish.

**Pause** releases a slot. **Resume** queues that job again. **Remove** stops a job and drops its private HTTP checkpoints. **Clear Completed** clears history. Saved books and originals stay on disk. Interrupted active jobs reopen paused. Terminal transfers and the older batch runner operate separately.

A peer check precedes BitTorrent transfers. With fallback enabled, a stall triggers a search for the same work. After 15 seconds without peer progress, a waiting book can yield its slot to a new one. A direct transfer resumes only if the server confirms the same version and byte range. A paused join may repeat decoding, encoding and verification.

Keep the Mac app open to retry stalled Soulseek jobs after a network change. The app waits for the route to settle, then uses the existing job and partial file. **Settings → Search and transfers** controls this separately from alternate sources. Paused jobs, sign-in rejections and storage failures require your attention.

## Soulseek account

Open **Settings → Manage Soulseek Account…** or use the same button in **Network**. Choose **Refresh** to read a local snapshot. The username identifies the saved Mac login. The terminal has a separate [account menu](terminal.md#soulseek-account).

- **Idle** means the app is signed out. It connects for searches and transfers, then disconnects. A checkmark beside **Search Soulseek** means permission to connect.
- **Signed in** reports the active client and how many files it indexed for that session. **Eligible** counts files in the configured folder that pass local checks. Neither count proves that another person has downloaded a file. During connection setup the app may report sharing as unconfirmed.
- **Test Login** connects without sharing or searching, checks for a server reply and closes the test session. Wait for other Soulseek activity to finish before testing or changing an account.
- **Test & Save Login** checks the entered username and password before replacing the Mac Keychain entry. An unused name may create an account. This action leaves the search switch as it was. Use **Settings → Search Soulseek** to enable searches.
- **Forget Login** deletes the local Mac login after confirmation and turns off the shared search switch. You can lose a generated password this way. To keep it, turn off **Search Soulseek** instead.

Review **Share on Soulseek** and **Share completed M4Bs during Soulseek sessions** in Settings before enabling searches. See [security and privacy](../SECURITY.md).

## Files, chapters and sound

The **Library** button opens the download folder. Configure downloads and Soulseek sharing separately. The default library is `~/Desktop/Audiobooks`. Each author gets a folder. Filenames retain the complete title and subtitle. The app strips padded series positions and trailing narrator credits. Finder's global extension setting takes precedence.

**Standardize metadata** sets title and album to the book title, artist and album artist to the author, and genre and media kind to Audiobook. It retains the previous descriptive genre in Original Genre. The narrator and publisher stay separate. Cover lookup can upgrade artwork when it finds a suitable match.

**Find missing chapters** uses recording fingerprints or edition metadata. New online timings require a complete table, a runtime match within half a second and local pauses at the proposed transitions. When confidence is low the engine preserves existing times, numbers generic markers from Chapter 1 and leaves named stories and credits intact. An unchaptered book can stay unchaptered. No chapter table is invented.

**Join** converts ordered MP3 tracks to one 128 kb/s AAC M4B. This is lossy. The engine keeps original tracks in **M4B Originals**, aligns channel counts and sample rates, then encodes once. Without a verified chapter map, each track starts a chapter. For Golden downloads, a failed decode can trigger a narrowly checked repair of a repeated byte block or a short incomplete final header. The original files stay untouched.

Metadata repairs on existing M4Bs preserve the audio packets and retain a backup before replacement. Use **Inspect** or the [CLI check command](terminal.md) to see duration, audio format, chapters, metadata and warnings.
