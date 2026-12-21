# App–engine contract

[Engine.swift](../macos/Sources/Services/Engine.swift) starts the packaged [engine.py](../engine.py) as `BookEngine` for one request. It writes one JSON object to stdin and closes the pipe. Stdout contains newline-delimited JSON. Progress events precede one final event. Keep all diagnostics away from stdout. The CLI imports Python directly and its human-readable output is a separate interface.

## Requests and replies

| Action | Important inputs | Final response |
| --- | --- | --- |
| `settings` | None | Effective `settings` and Soulseek `enabled` |
| `wishlist` | `command` of list, add, remove or clear. Add takes `title` and optional `author`. Remove takes `wish`. | Current `wishes` with stable IDs, cached and owned flags |
| `find` | `field`, `query`, `page`, `expanded`. Optional author filter, `literal` and `queue` | `books`, `ticket`, `hidden`, `more`, `warnings` and optional `recommendedID` |
| `saved` | Optional `wish` | Same page envelope for local listings |
| `copy`, `probe` | `ticket` and edition `id` | A link or a peer report |
| `get` | `ticket` and `id`, optional job UUID and `force` | Report, error or a prompt awaiting an explicit choice |
| `check`, `repair` | Local `path` | Report for a regular M4B |
| `network` | None | Provider rows with state, detail and elapsed milliseconds |
| `soulseek` | Boolean `enable` | Result message and effective switch |
| `account` | See below | Safe account snapshot and effective switch |
| `diagnostics` | None | Packaged dependencies and readiness |

A result ID is an index into one cached page. A ticket is 24 lowercase hexadecimal characters. Unpinned pages expire after one hour. Pending jobs pin tickets in `downloads.json`. A wish ID identifies a work and a job UUID identifies one transfer. Keep these identifiers separate.

For example, in an isolated home, a list after clearing can look like this.

~~~json
{"action":"wishlist","command":"list"}
~~~

~~~json
{"wishes":[]}
~~~

Progress carries `progress` and optionally `fraction`, `peerIdle` and `provider`. A final report can include `path`, `message`, `facts`, `detail`, `chapters`, `warnings`, `provider` and `removedWishIDs`. A successful response can still warn about skipped repairs. Only explicit removed IDs authorize immediate UI removal. A final `error` can include `networkStall` for a retryable Soulseek failure. [Models.swift](../macos/Sources/Models/Models.swift) keeps optional fields compatible across versions.

## Soulseek account

The `command` defaults to `status`. Local status reads the scoped Keychain entry and checks the active client over a private socket. `test` signs in with the saved login without indexing files. `login` takes a username and password through stdin only, verifies the login and server reply, then stores the credential. `forget` requires confirmation in the client and takes the login lock. It deletes the current scope's Keychain item and removes the shared enablement file.

The reply contains `username`, `scope`, `enabled`, `sharing`, `eligible`, `session` and `note` inside `account`. No password belongs in replies, logs, queue rows, persistent settings, arguments or fixtures from real accounts. Test with a fake Keychain. See [account tests](../tests/test_account.py).

## Local state

[preferences.py](../preferences.py) defaults to `~/Library/Application Support/Audiobook Downloader`. Python honors `M4B_HOME` and `M4B_CACHE`. The app supplies its own home to the helper. A temporary state directory alone does not redirect the library, Keychain or network.

| Relative path | Owner and use |
| --- | --- |
| `settings.json` | Swift writes preferences atomically. Python validates types and absolute paths. |
| `wishlist.json` and `wishlist.lock` | Shared locked edit path. `saved.json` can supply the initial shortlist. |
| `downloads.json` and `Transfers/<UUID>/` | Swift jobs and private engine checkpoints, including pending repair state |
| `queue.json` and `batch-actions.json` | Legacy batch status and saved controls |
| `Cache/` | Provider results, window tickets and share eligibility fingerprints |
| `soulseek.on`, `soulseek.lock` and local sockets | Shared enablement, session ownership and communication |

`download` and `share` default to the Desktop Audiobooks folder. `concurrentDownloads` defaults to 3 and accepts 1–8. `expanded` defaults off. `sharing`, `auto`, `artwork`, `names`, `repair`, `hide` and `retryOnNetworkChange` default on. The Soulseek provider starts off independently of `sharing`. A partial settings file without valid sharing data disables sharing. Update both Python defaults and Swift decoding when changing these fields.

See [architecture](architecture.md) for ownership and [security](../SECURITY.md) for privacy considerations.
