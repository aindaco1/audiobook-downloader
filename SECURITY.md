# Security and privacy

## What leaves the Mac

| Action | Exposure |
| --- | --- |
| Search or download | The Mac app sends search terms to selected providers. Download fallback can search other enabled providers. Direct hosts see your network address. |
| Wishlist checks | Checks send titles and authors to selected providers and can start downloads. Auto-queue checks immediately on enablement, when you add or import new wishes in the app and at the chosen interval. Network choices reset at launch. The CSV file stays local. |
| Provider check | The Mac app checks search providers at startup, on refresh and after network changes without sending search terms. It checks the enabled Soulseek server without signing in. The Network tab also checks metadata services and can sign in briefly to Soulseek without searching or sharing. |
| Book metadata, cover or chapter lookup | Book titles and authors can go to Open Library and Audible. Titles can go to Wikidata for publication years. Public edition identifiers can go to Audible and Audnexus. The app checks runtime and narration locally. Optional speech checking runs locally with a separately installed model. |
| BitTorrent | Trackers and peers can see swarm participation and your IP. Transfers can exchange pieces. |
| Soulseek | The server receives login information. Peers can see requests and your IP. During sharing sessions they can see and download indexed audio. |
| Updates | Sparkle checks a signed feed on GitHub. Automatic checks and installation are separate choices. |

## Control sharing

Soulseek starts disabled. Sharing is configured on by default for Soulseek sessions. Before enabling, choose a dedicated folder in Settings containing only files you intend and have permission to share. The default is `~/Desktop/Audiobooks`. The folder includes subfolders. Turn off **Share completed M4Bs during Soulseek sessions** for searches without uploads.

Opting into **Stay connected while the Mac app is open** makes eligible files available even while the app is idle if sharing is on. Quitting ends that connection. Terminal commands can independently start on-demand sessions.

The engine checks candidate M4Bs before indexing. It excludes hidden paths, links, partials and `M4B Originals`. A hidden `.m4b-originals` marker keeps custom backup folders excluded even after you change the setting. Leave this marker in place. The shared folder can include eligible files you placed there yourself. Eligibility, live indexing and successful uploads are different observations. Finish or stop active sessions before relying on a change of settings.

## Credentials and local data

Use [Manage Soulseek Account](docs/user-guide.md#soulseek-account) in the app or the [terminal account menu](docs/terminal.md#soulseek-account). The Mac app and terminal use the same Keychain entry. Automatic app connections never prompt for Keychain access. A replacement or import requires a successful login and reply without sharing. Forgetting the shared login disables Soulseek across all clients. It preserves the remote account and any separate legacy terminal entry.

Audiobookshelf comparisons are opt-in. The server address, library ID and API key share a separate Keychain item. The client requires HTTPS outside loopback and refuses redirects. Server writes require a confirmed selection or explicit automatic sync for verified saves. Disconnecting cancels pending writes. Treat scan results, pending updates and recording history as private library data.

Preferences, active and completed wishes, exported CSV files, queue rows, recent results, provider identifiers and partial transfers can disclose reading history. See the [storage map](docs/cli-app-contract.md#local-state). Keep those files private. Avoid sharing terminal history, screenshots with usernames, copied links or raw JSON. A separate `M4B_HOME` does not isolate Keychain or the default Desktop folder.

## Reporting a problem

For a sensitive issue use a private repository security report if available, or contact the maintainer privately. Share the affected version, macOS version, steps with synthetic data and the observed impact. Keep passwords, account names, signing keys, device identifiers, file paths and raw search responses out of public issues. For ordinary problems see [troubleshooting](docs/troubleshooting.md).
