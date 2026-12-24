# Troubleshooting

Start with the failed row in **Downloads** and the provider's status in **Network**. The status screen checks connectivity from this Mac. It cannot guarantee that a particular edition has a responding peer.

| Symptom | What to do |
| --- | --- |
| An author or title returns too few matches | Try a surname or two distinctive words. Remove quotes and author filters. Turn on alternate editions. Check notices for offline providers and cached listings. |
| No peers or an unknown seed count | An unanswered check means availability is unknown. Let fallback try another source, or inspect a direct edition. Keep the original partial if you plan to retry. |
| AudioBook Bay is rate limited | Wait for the displayed cooldown. Repeated searches during the cooldown may use saved listings. |
| Soulseek accepts the login, then stops replying | The connection cannot sustain sharing. Check whether the network allows Soulseek. Let transfers finish before changing connections. Keep **Stay connected** on to retry when the route changes, then use **Network → Refresh** to check the server count. A paused job needs Resume. |
| Soulseek login unavailable | Open [Manage Soulseek Account](user-guide.md#soulseek-account) in Settings. Unlock Keychain and check access to the shared login. If only the old terminal login exists, [import it](terminal.md#soulseek-account). Turn off **Stay connected** before using **Test Login**. Never paste a password into a report. |
| Sharing enabled but session idle | Check **Search Soulseek** and [Stay connected](user-guide.md#stay-signed-in). Review Network for login errors or the next retry. With **Stay connected** off, the app signs out between jobs. |
| A track fails to decode or repeats another track | Keep the numbered originals and `source.sha256` together. Retry can reuse them for [automatic checks and repairs](user-guide.md#files-chapters-and-sound). If verification still fails or the set lacks part of the book, choose another recording. |
| Peer refused this file | Choose another edition or retry manually. A network change can resume an interruption. It does not restart an explicit refusal. If an alternate lacks a language tag, the Mac app checks three audio samples locally. |
| Unreadable M4B metadata | Choose **Retry Repair**. A broken Nero index can be rebuilt when a complete, independently readable QuickTime table confirms every chapter. If the tags or chapter evidence are insufficient, keep the original. |
| Incomplete audio stream | Choose **Verify Again** on a retained file. Playback edits can hide packets. The app checks the stored count and requires a clean decode. **Repair & Verify** can fix some damaged headers. If packets are genuinely missing, try another recording. |
| Audio packet or timestamp mismatch | Choose **Retry Repair** on a saved book. Version 1.14.0 recognizes equivalent timestamp units. A real change in timing or encoded audio still blocks replacement. |
| Chapter stream copy failed on an Opus M4B | Update to 1.13.0 or later and choose **Downloads → Repair M4B…** on the saved file. The MP4 writer can preserve Opus audio while updating chapter labels. |
| Joined size is missing | One or more headers could not be read within the time budget. A future search can refresh cached data. Source size and joined size describe different files. |
| No chapters after repair | Check the edition, duration and narrator. Without reliable times the file stays unchaptered. Use a recording with an embedded table or provide a verified edition reference. |
| Repair skipped because the audio format or duration changed | Update to 1.19.2 or later and choose **Retry Repair** or **Downloads → Repair M4B…**. The app can preserve a QuickTime endpoint inside the final AAC frame. For Nero AAC files it accounts for encoder delay and padding when both chapter endpoints match the audio clock. If verification still fails, keep the original. |
| A Wishlist check skipped a book | Supply the full title and author. Check the selected networks, look for an existing job or library file and use **Find editions** to review listings without sizes or usable chapter information. |
| Automatic Wishlist checks paused for this session | The app could not save the next check time. Check free space and write access to the settings folder, then enable the schedule again. |
| A wish remains after a transfer | Check for a failed verification, skipped repair, author mismatch or list write warning. Inspect the saved copy before removing the wish manually. A partial search phrase is not an exact title. |
| Results expired | Search again and select a fresh edition. Leave existing cache files for any jobs still using them. |
| File already exists or an originals folder is occupied | Inspect that file. For a different edition choose another output directory. Never delete the original to force a retry. |
| A file extension is still visible | Check Finder's global **Show all filename extensions** preference. The physical filename retains `.m4b`. |

## Update and recovery

1. Let active work finish. Open **Settings → Updates** and note the installed version, last check and automatic check setting.
2. Use **Check for Updates**. If offline, try again after reconnecting. The library remains available without the update service.
3. Confirm the version after relaunch. If the update never appears, compare it with the [latest release](https://github.com/aindaco1/audiobook-downloader/releases/latest). Verify you opened the copy in Applications. Preserve the current app and library before replacing anything.
4. For a reproducible failure, include the app and macOS versions, provider, stage, approximate progress and a redacted error. Follow [security reporting guidance](../SECURITY.md). Developers can use the [release checks](release-runbook.md).

The app keeps state in `~/Library/Application Support/Audiobook Downloader`. Back it up while the app and terminal workers are idle before troubleshooting a damaged list or queue. Deleting the entire folder can lose pending selections and preferences.
