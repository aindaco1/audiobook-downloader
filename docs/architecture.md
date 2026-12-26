# Architecture

The native app owns windows and scheduling. The Python engine owns books, provider access, storage and verification. The CLI and terminal menu call the same Python functions directly. No web service runs between the app and the engine.

~~~text
SwiftUI → Store → Engine.start → BookEngine (engine.py)
                                      ↓
m4b → cli.py or tui.py → finder / book_actions / fallback
                                      ↓
                         audio or join_audio → repair
                                      ↓
                         library file → wishlist.fulfill
~~~

The [app–engine contract](cli-app-contract.md) documents requests, events, settings and storage. Follow the [testing guide](testing.md) to run a workflow without a live provider.

## Search and selection

1. [search_query.py](../search_query.py) parses partial terms, phrases and Boolean operators. [finder.py](../finder.py) dispatches provider queries and applies local checks. [net.py](../net.py) manages requests and caches.
2. [shelf.py](../shelf.py), [bay.py](../bay.py), [golden.py](../golden.py), [archive_org.py](../archive_org.py) and [soulseek.py](../soulseek.py) turn provider data into the shared `Book` model in [select_books.py](../select_books.py). Treat unknown fields as unknown. Listing facts can differ from verified media facts.
3. Selection groups editions by work. [library.py](../library.py) owns path components. [book_actions.py](../book_actions.py) resolves saved files, joins, direct links, peer routes and active jobs. Never derive a destination directly from a peer's path.
4. [wishlist.py](../wishlist.py) requires an exact full title and author for automatic selection. It supplies language, chapter and metadata priorities to the shared bitrate and source ranking in [select_books.py](../select_books.py). Listed size breaks ties after comparable bitrates. A manual choice is required for joins.

## Queue and network

[Store.swift](../macos/Sources/Stores/Store.swift) separates search, probe, account and per-job operations. [Downloads.swift](../macos/Sources/Stores/Downloads.swift) persists jobs and manages slots. A working transfer has its own process. A peer wait of 15 seconds can yield a slot under pressure. Interrupted work is recoverable from saved state. The older batch queue has separate status and controls.

[Wishlist.swift](../macos/Sources/Stores/Wishlist.swift) checks the saved deadline on the existing window refresh task. Full checks refresh the list. Single-book checks and newly added IDs use the latest rows already returned by the engine. All checks share one serial search operation and queue. Each automatic selection carries the wish ID and its own result ticket. The engine checks the wish before and after the search, binds the recommendation to the ticket, skips fallback and checks embedded credits before publication, including during recovery.

[peer.py](../peer.py) handles BitTorrent probes and transfers. [fallback.py](../fallback.py) compares work identity, source, language, edition and file shape, then verifies a replacement before accepting it. Never treat a peer count as a guarantee. [network.py](../network.py) probes configured services independently.

[soulseek_pool.py](../soulseek_pool.py) shares one login across app and terminal transfers, searches and status checks using private local sockets. The login lock prevents a second session from evicting the first. Normally the pool closes after a short idle period. With **Stay connected** enabled, Store starts a dedicated BookEngine child that keeps the pool open, checks server replies, refreshes verified shares and backs off after temporary failures. It watches the app PID and sharing preferences even while connecting.

[NetworkChanges.swift](../macos/Sources/Services/NetworkChanges.swift) observes route changes. The store limits automatic download retries to eligible stalls. Reconnecting the session leaves paused jobs alone.

## Media processing

| Stage | Owner | Invariant |
| --- | --- | --- |
| Download and inspect | [audio.py](../audio.py) | Check container, audio packets, duration, chapters and tags. Keep incomplete bytes separate. |
| Recover | [recovery.py](../recovery.py) | Bind rejected single files to the selected job. Check the original digest, try only a provable header repair and require a clean full decode. Never promote a rejected alternate. |
| Join | [join_audio.py](../join_audio.py), [mp3_repair.py](../mp3_repair.py), [duplicate_tracks.py](../duplicate_tracks.py) | Preserve and fingerprint ordered sources. Stop on repeated audio and accept only recognized repairs. Convert mixed rates and channel layouts for one AAC encode and verify the result. |
| Scan and reconcile | [maintenance.py](../maintenance.py), [repair_history.py](../repair_history.py), [audiobookshelf.py](../audiobookshelf.py) | Preview with the repair engine, reuse verified corrections by packet fingerprint and revalidate each change. Selected and automatic sync share one server comparison and readback. |
| Repair | [repair.py](../repair.py) | Edit a copy, retain the original, verify audio packet identity and planned changes before replacement. |
| Shorten long pauses | [silence.py](../silence.py) | Plan whole AAC frames using the recording's clock. Verify every omission, retained packet and chapter time before accepting a shorter copy. |
| Originals | [library.py](../library.py) | Choose the backup folder. After publishing a verified repair or join, check the final report and recheck the new original before moving it to Trash. Never sweep existing backups. |
| Tag a book | [book_metadata.py](../book_metadata.py) | Match first publication and descriptions by work. Require recording evidence for missing narrator and publisher credits. |
| Match chapters and covers | [chapters.py](../chapters.py), [covers.py](../covers.py), [speech_check.py](../speech_check.py) | Preserve names and timing when a recording match is uncertain. When fingerprints and catalog timing are unavailable, the local Whisper worker can return a sequence of spoken headings. [The Mac build](../script/speech.sh) bundles the CPU runtime and multilingual base model. The terminal uses Python Whisper. Both use the same chapter rules. |

Recording rules live in [repairs.json](../repairs.json), [joins.json](../joins.json) and [covers.json](../covers.json). The recordings in [catalog.json](../catalog.json) require an exact audio packet fingerprint for credits and a separate timeline match for track labels. A matching title alone cannot justify reusing another recording's timing or edits.

## Verified completion

The app's `engine.report` receives a downloaded book only on a successful transfer or successful continuation of its pending repair. The CLI and TUI call `wishlist.fulfill` at the equivalent point. The function locks the list, re-reads it, compares normalized full titles and authors, and atomically records the completion time on matching active rows. Swift removes those IDs from Active immediately. A list refresh reads both tables. CSV import validates outside the lock, then merges once using the same IDs. Only an explicit individual add can reopen a completed wish.

The original shortlist seeds the list once. An empty wishlist is valid. The legacy batch path reconciles only a known release with a completed **Saved and verified** record and the expected regular file.

When a saved download needs another repair, [the helper](../engine.py) can bind the retry to that job and file using the [saved digest](cli-app-contract.md#requests-and-replies). A successful retry uses the same locked completion path and respects explicitly reopened wishes. A standalone repair carries no transfer evidence.

Wishlist reads M4B tags in the relevant author folders outside the lock. A match can display **In library** and suppress automatic searches. To move an entry to Completed, the app also needs a verified transfer at that path with matching title, subtitle, author and size. Older jobs need the original success message or evidence of a completed provider join. Wishlist rechecks the file and the current wishes under the lock. Explicitly reopened wishes ignore historical matches.

If list access fails, surface a warning and keep the verified output. Avoid retrying a transfer to fix a list. See [regression tests](../tests/test_wishlist.py) for failure, concurrency, same-title and title-only cases.
