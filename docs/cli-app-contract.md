# App–engine contract

[Engine.swift](../macos/Sources/Services/Engine.swift) starts the packaged [engine.py](../engine.py) as `BookEngine` for one request. It writes one JSON line to stdin and closes the pipe except for [the persistent Soulseek session](#soulseek-account). Stdout contains newline-delimited JSON. Progress events precede one final event. Keep all diagnostics away from stdout. The CLI imports Python directly and its human-readable output is a separate interface.

## Requests and replies

| Action | Important inputs | Final response |
| --- | --- | --- |
| `settings` | None | Effective `settings`, Soulseek `enabled` and optional `shelfConnected` and `shelfAutomatic` |
| `maintenance` | `command` of scan, repair, sync, connect, automatic or disconnect | Optional `audit`, `auditSummary`, `shelfConnected`, `shelfAutomatic` and `refreshed` |
| `shelf-sync` | None | Optional `shelfSummary` for pending automatic updates |
| `wishlist` | `command` of list, add, remove, clear, clearCompleted, import, export or template. Add requires `title` and `author`. It accepts `wish` only to correct an active title-only row. Remove takes `wish`. CSV commands take `path`. | Active `wishes`, optional `completedWishes` and CSV summary in `message`. Add and import return optional `addedWishIDs` for newly inserted or reopened rows. Template writes just the CSV headings and returns only `message`. |
| `find` | `field`, `query`, `expanded`. Optional `sources`, author filter, `literal`, `queue`, `wishID` and legacy `page` | `books`, `ticket`, `hidden`, `more`, `warnings` and optional `recommendedID` |
| `saved` | Optional `wish` or exact BitTorrent `release` | Same result envelope for local listings |
| `copy`, `probe` | `ticket` and edition `id` | A link or a peer report |
| `get` | `ticket` and `id`, optional job UUID, `wishID` and `force` | Report, error or a prompt awaiting an explicit choice |
| `recover` | Original job UUID, ticket, edition ID and `mode` of `verify` or `repair` | Report or error. Reads only the job's retained transfer, independent of the search cache. |
| `check`, `repair` | Local `path`. A completed transfer retry can include `repairID` on `repair`. | Report for a regular M4B |
| `network` | Optional `searchOnly` | Provider rows with name, state, detail, elapsed milliseconds and optional `source` |
| `soulseek` | Boolean `enable` | Result message and effective switch |
| `soulseek-session` | Mac app process ID in `parent` | Connection updates via `progress`, then `enabled` on shutdown or `error` |
| `account` | See below | Safe account snapshot and effective switch |
| `diagnostics` | None | Packaged dependencies and readiness |

The Mac app omits `page` to receive all matching works in one response. A positive `page` retains numbered results for older clients. The `expanded` flag controls which editions appear independently of pagination.

Edition rows can include `completedBytes` (integer or null) and `singleM4B` (boolean). Wishlist also uses the size for selection. Never use it to verify transferred bytes. It can be a rounded listing size or an estimated AAC join size. A true flag requires exactly one listed M4B with no join. Sort and filter locally, preserving the original ticket and edition ID for actions.

With `searchOnly`, the engine checks only book providers and tests the enabled Soulseek server without signing in. Only book providers have a `source` ID. The app sends the checked, reachable IDs in `sources`, for example `["shelf", "bay"]`. Valid IDs are `shelf`, `bay`, `golden`, `archive` and `soulseek`. Omitting the field searches all enabled providers. An invalid or empty selection fails. The engine rechecks Soulseek enablement before searching.

Internet Archive uses `archive` for network selection, `Internet Archive` for the provider, `Direct` for the route and the existing `facts.Edition` for numbered recordings. Copy returns the item page. The item identifier and checksum stay in the Python selection. Automatic searches for a wish ID skip Archive, and an Archive result can never be the recommended ID.

If a provider fails during a search, the optional `unavailable` map gives the reason by source ID. The app disables those sources until a successful check. An empty result alone leaves a source available.

Search rows omit `facts.Language` when the language is unknown. The English default applies only during post-processing. The terminal’s `check --json` also returns `stream_language` for the audio track, or `null` when undefined, separately from the book’s `metadata.language`. If the file contains a separate subtitle, `metadata.subtitle` holds it.

A result ID is an index into one cached result set. A ticket is 24 lowercase hexadecimal characters. Unpinned results expire after one hour. Pending jobs pin tickets in `downloads.json`. A wish ID identifies a work and a job UUID identifies one transfer. Keep these identifiers separate. Optional `workID` on editions supports duplicate detection. The app sends `wishID` for literal `queue` searches and persists it on the recommended job. Send it with `get` and `recover` to keep the job bound to that selection. Manual choices omit this field.

An error with `retained: true` offers local recovery. The optional `recovery` field on a saved job stores the chosen mode across restarts. The helper checks the selection and SHA-256 in `Transfers/<job>/recovery.json` against the private `unverified.part`. Missing or changed files fail locally. Completion or confirmed removal clears that job's workspace.

After a successful download with a skipped repair, the helper can return `pendingRepairSHA256` with zero verified bytes. Swift persists it and sends that job’s UUID as `repairID` on Retry Repair. The helper checks the completed job, path and original file digest before editing. Only successful verification can return positive `verifiedBytes` and consume the pending digest for that job. Inspect preserves both fields.

For a manual retry during a live batch countdown, the app sends the row ID as `release` in a `saved` request. It requires one matching edition with a P2P or Resume route. It persists the new job before sending `remove` to the batch and starts the regular `get` workflow with the new ticket. The batch leaves the partial on disk.

For example, in an isolated home, a list after clearing can look like this.

~~~json
{"action":"wishlist","command":"list"}
~~~

~~~json
{"wishes":[],"completedWishes":[]}
~~~

Progress carries `progress` and optionally `fraction`, `peerIdle` and `provider`. A final report can include `path`, `message`, `facts`, `detail`, `chapters`, `warnings`, `provider` and `removedWishIDs`. The existing string map `facts` can include `Title` for the inspected title, `Subtitle` for its optional separate subtitle, `Published` for a matched original year, `Released` for other dates and `Comments` for a generated logline. Older completed rows fall back to the listing title. A successful response can still warn about skipped repairs. Only explicit removed IDs authorize immediate removal from Active. Re-read the list for Completed. A final `error` can include `networkStall` for a retryable Soulseek failure. A refusal travels over the private pool socket as `refused` and returns `networkStall: false` so changing networks does not requeue it. Job-local `rejected-*` markers contain no audio or listing data and prevent repeatedly downloading failed alternates. [Models.swift](../macos/Sources/Models/Models.swift) keeps optional fields compatible across versions.

The packaged engine also uses a private `--speech-check` subprocess for one local request. It receives a path, duration, chapter labels, title and discovery flag over stdin. It only returns structured language, chapter or credit evidence.

## Library maintenance

A scan takes optional boolean `force`. Each audit row has an opaque `id`, display `title`, string array `issues`, booleans `review` and `repairable`, and optional `server` and `syncToken` strings. Repair and sync take a `selected` map keyed by row ID. Values are empty strings for local repair and the displayed row's token for sync. Selection replies replace just the selected rows. The optional `refreshed` array contains local reports with zero transfer bytes. When a file is renamed, the report includes optional `previousPath` alongside the final `path` so Downloads can update the matching completed row. Maintenance cannot fulfill wishes.

Connect takes `url`, `libraryID`, `password` (API key) and an optional boolean `automatic` over stdin. Automatic sync defaults off. The `automatic` command takes the same boolean for a connected library. Turning it off or disconnecting cancels pending updates. Disconnect also removes the Keychain entry.

The optional `Audiobookshelf` fact describes a comparison or queued update. Only verified Mac app downloads and verified repairs inside the library can queue automatic updates. The app checks for pending work once a minute while idle and online. The engine rechecks the file digest, reads its tags and chapters, confirms the same server changes as a manual sync and reads back the result. Scans never queue work. Sync has no transfer or wishlist authority.

## Soulseek account

The private pool can report a positive `position` for a waiting file or mark a wait as `busy` when another download from that peer is advancing. The engine formats the position in `progress` and keeps the waiting file’s own `peerIdle` time for slot rotation. Only the engine extends the timeout. The Mac queue can store an optional `retryAt` date on a queued manual Soulseek download after a retryable interruption. Relaunch restores it paused and clears the date.

The `command` defaults to `status`. Local status reads the shared Keychain entry and checks the active client over a private socket. All three clients use the existing app service with `scope` set to `Shared` in replies. `test` signs in with the saved login without indexing files. `login` takes a username and password through stdin only, verifies the login and server reply, then stores the credential. `import` performs the same check on the previous terminal item only when the shared item is empty. `forget` requires confirmation in the client and takes the login lock. It deletes the shared item and removes the enablement file. No command edits the legacy terminal item.

`soulseek-session` runs for the lifetime of the opted-in Mac app. It requires the actual parent PID, `soulseek.on` and `stayConnected`. It uses the existing pool lock, login lock and private sockets. It never accepts credentials or local file paths from socket clients. The store handles these progress events separately from foreground operations and queue jobs. The helper stops on parent exit, disablement or a permanent login failure.

Only for `soulseek-session`, the Mac app may keep stdin open after the JSON request line. A blank line signals a settled network change. It wakes a pending retry without stopping a working session. EOF closes this notification channel. The parent and preferences still control session lifetime.

For multipart results the window receives the existing `Join` route and display facts. The cached Python selection keeps ordered filenames and per-track byte counts. Before fetching parts, the local pool compares the selected folder fingerprint with the peer’s current directory listing. Individual transfers still use the same peer, path and size request.

Local account status reads the session label without a network request. During a session, `network` asks the signed-in client for its own server statistics and includes the returned shared-file count in the provider detail. A missing response leaves sharing unconfirmed.

The reply contains `username`, `scope`, `enabled`, `sharing`, `eligible`, `session` and `note` inside `account`. No password belongs in replies, logs, queue rows, persistent settings, arguments or fixtures from real accounts. Test with a fake Keychain. See [account tests](../tests/test_account.py).

## Local state

[preferences.py](../preferences.py) defaults to `~/Library/Application Support/Audiobook Downloader`. Python honors `M4B_HOME` and `M4B_CACHE`. The app supplies its own home to the helper. A temporary state directory alone does not redirect the library, Keychain or network.

| Relative path | Owner and use |
| --- | --- |
| `library-scan.json`, `Repair History/` | Private scan index and verified recording corrections. Regenerable, never transfer evidence. |
| `audiobookshelf.on` | A connection flag. Empty or JSON null means manual sync. Automatic sync uses a random ID specific to this opt-in. Connection details live in Keychain. |
| `Shelf Sync/*.json` | Private pending updates with the opt-in ID, file path, stamp, digest, creation time and chapter report. |
| `settings.json` | Swift writes preferences atomically. Python validates types and absolute paths. |
| `book-metadata.json` | Optional private array of work overrides. See [terminal guide](terminal.md#private-book-metadata). |
| `wishlist.json` and `wishlist.lock` | Shared locked edit path. Optional `completedAt` in Unix seconds marks completed wishes. An internal `reopened` flag exempts a reactivated wish from historical completion. `saved.json` can supply the initial shortlist. |
| `downloads.json` and `Transfers/<UUID>/` | Swift jobs and private engine checkpoints, including pending repair state. A final file report supplies optional `verifiedBytes`, the exact size of a verified transfer or zero for any other report. Swift saves it on the job only at transfer completion. Inspect refreshes file details without changing this value. Older jobs omit the field. |
| `Recovery/<ID>/` | Retained terminal transfers and local verification details |
| `queue.json` and `batch-actions.json` | Legacy batch status and saved controls |
| `Cache/` | Provider results, window tickets and share eligibility fingerprints |
| `soulseek.on`, `soulseek.lock` and local sockets | Shared enablement, session ownership and communication |

`download` and `share` default to the Desktop Audiobooks folder. The optional `originals` string selects an existing absolute folder for backups and source tracks. An absent or empty value keeps the previous layout under `M4B Originals` beside the library or inside a standalone file’s directory.

`trashOriginals` and `trimSilence` default to true. A verified repair or join can include `facts.Originals` describing retention or a move to Trash. Silence trimming always retains the source and reports the number of seconds removed in that field. Inspection has no cleanup side effects.

`wishlistAutoCheck` defaults off. `wishlistIntervalHours` accepts positive integers and defaults to 12. The optional `wishlistNextCheck` is a Unix timestamp in seconds. Enabling sets it to the current time. Interval changes and full checks reset the countdown. Checks of individual or newly added wishes leave it unchanged.

`concurrentDownloads` defaults to 3 and accepts 1–8. `expanded` and `stayConnected` default off. `sharing`, `auto`, `artwork`, `names`, `repair`, `hide` and `retryOnNetworkChange` default on. The Soulseek provider starts off independently of `sharing`. A partial settings file without valid sharing data disables sharing. Update both Python defaults and Swift decoding when changing these fields.

See [architecture](architecture.md) for ownership and [security](../SECURITY.md) for privacy considerations.

The optional file fact `Library evidence` is a read-only bibliographic
summary. CLI check and repair previews expose `library_evidence` when a
local match exists. Neither field is required by older clients.
