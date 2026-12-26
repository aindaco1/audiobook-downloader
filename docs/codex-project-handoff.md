# Codex project handoff

Read [AGENTS.md](../AGENTS.md) first. This guide gives a new session enough context to pick a code path and a test. Live queue state, credentials and individual reading lists belong on the user's Mac.

## Product decisions

- Keep one M4B per work, under the author's name. Match the full title and store the subtitle separately. Strip source numbering, narrator credits and release labels from filenames. Default to hiding the extension in Finder.
- Prefer individual novels and novellas. Keep collections and alternate editions discoverable. Favor English, then Spanish, and chaptered single files. Prefer direct transfers when otherwise comparable. A multi-track join needs an explicit choice.
- Keep Search usable while downloads wait. Downloads owns progress, source, pause, resume and removal. Network checks availability separately. Wishlist stores reading intent independently of a provider or peer.
- Standardize metadata and chapters without re-encoding existing M4Bs. Use a single 128 kb/s AAC encode for joins. Keep source tracks after audio repairs and the uncut source after [silence trimming](../silence.py). Other new backups and track sets can qualify for [recoverable cleanup](user-guide.md#files-chapters-and-sound) after verification. Avoid invented chapter times or names.
- Keep the app personal and standalone. It uses native SwiftUI controls, dark surfaces and a cyan accent. The pinned media runtime has an external origin documented in [third-party notices](../THIRD_PARTY_NOTICES.md).

## Find the current baseline

~~~sh
git status -sb
git log -3 --oneline --decorate
plutil -extract CFBundleShortVersionString raw -o - script/Info.plist
plutil -extract CFBundleVersion raw -o - script/Info.plist
~~~

Compare these with the [changelog](../CHANGELOG.md). If asked about distribution, also check the live release and the installed app. A local tag alone establishes neither.

## Pick the shortest path

| Symptom | First stop | Regression coverage |
| --- | --- | --- |
| Search omits or misranks a book | [Search and selection](architecture.md#search-and-selection) | `test_finder.py`, `test_wishlist.py` |
| Wishlist checks run at the wrong time or interrupt Search | [Wishlist scheduling](../macos/Sources/Stores/Wishlist.swift) | `WishlistTests.swift` |
| A wish disappears too early or stays after a transfer | [Verified completion](architecture.md#verified-completion) | `test_wishlist.py`, `WishlistTests.swift` |
| A stalled peer blocks new books | [Queue and network](architecture.md#queue-and-network) | `Tests.swift`, `WishlistTests.swift`, `test_sources.py` |
| A finished transfer fails verification | [Local recovery](../recovery.py), [media processing](architecture.md#media-processing) | `test_recovery.py`, `test_postprocessing.py`, `Tests.swift` |
| Soulseek appears offline or has the wrong login | [Session and account](cli-app-contract.md#soulseek-account) | `test_account.py`, `test_soulseek_session.py`, `test_app.py` |
| A library scan or server comparison is wrong | [Library maintenance](cli-app-contract.md#library-maintenance) | `test_maintenance.py`, `MaintenanceTests.swift` |
| A join, cover, tag or chapter is wrong | [Media processing](architecture.md#media-processing) | `test_join.py`, `test_duplicates.py`, `test_postprocessing.py`, `test_book_metadata.py`, `test_covers.py` |
| The app and CLI disagree | [App–engine contract](cli-app-contract.md) | `test_app.py`, `Tests.swift` |
| A build works locally but fails to update | [Release runbook](release-runbook.md) | Signed helper, feed and previous-version test |

Python tests live in [tests](../tests/) and Swift tests in [macos/Tests](../macos/Tests/). Start with the [testing guide](testing.md). Read the [roadmap](../ROADMAP.md) only when planning work.

## Finish a session

Report the behavior changed, test evidence, any live operations performed and remaining uncertainty. Distinguish a simulated route change from a real Wi-Fi switch. Keep volatile job status in the app. Update durable decisions here only when they change.
