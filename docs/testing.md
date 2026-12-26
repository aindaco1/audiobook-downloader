# Testing

Use [local setup](../CONTRIBUTING.md#local-setup). Run from the repository root. Fixtures use generated audio, local temporary files, fake provider responses and simulated Keychain records. Keep private libraries and live services out of ordinary tests.

## Baseline

~~~sh
(
  export M4B_HOME="$(mktemp -d)"
  unset M4B_CACHE
  .venv/bin/python -m unittest discover -s tests
)
swift test --package-path macos -c release
git diff --check
~~~

Record failures and skipped tests. Check the full output after changing FFmpeg or SDK versions. To repeat one Python file use `-p 'test_wishlist.py'` after `discover -s tests`. For the native store use `swift test --package-path macos -c release --filter WishlistTests`.

| Area | First checks |
| --- | --- |
| Search and provider facts | `test_archive_org.py`, `test_finder.py`, `test_listing_facts.py`, `test_sources.py` |
| Wishlist, automatic selection, fallback and scroll memory | `test_wishlist.py`, `test_fallback.py`, `WishlistTests.swift` and `TabScrollTests.swift` |
| Account storage, session checks and sharing | `test_account.py`, `test_soulseek_session.py`, `test_app.py` and `test_sources.py` |
| Joins, audio fidelity, chapter timing and covers | `test_join.py`, `test_soulseek_parts.py`, `test_postprocessing.py` and `test_covers.py` |
| Queue, retained files and reconnection | `test_recovery.py`, `Tests.swift` and `WishlistTests.swift` |
| Guide links and current release heading | `test_docs.py` |

## Isolated terminal example

This example sets an explicit library root and disables sharing. It does not use any provider.

~~~sh
(
  export M4B_HOME="$(mktemp -d)"
  unset M4B_CACHE
  printf '{"download":"%s/Books","share":"%s/Books","sharing":false}\n' "$M4B_HOME" "$M4B_HOME" > "$M4B_HOME/settings.json"
  ./m4b wishlist add "Orbit" --author "A. Writer"
  ./m4b wishlist list
  ./m4b soulseek --help
)
~~~

The native app supplies its own state path. Launching a developer build from this shell can still read real state. For interactive tests use a separate macOS account or a disposable machine. An alternate Python home leaves Keychain service names unchanged.

## Packaged engine

After assembling the bundle, run the [offline scenario](../script/verify_bundle.py). A full system FFmpeg creates MP3 fixtures. The actual join uses the app's bundled media tools.

~~~sh
.venv/bin/python script/verify_bundle.py "${BUILD_DIR:-dist}/Audiobook Downloader.app"
~~~

The isolated speech worker must reject a non-speech clip with no user model cache. Expect the helper to save a blank CSV template, reject a row without an author and import two wishes once each. Changed sources and identical audio must preserve both wishes. With valid sources it should create one two-chapter book, move the matching wish to Completed, retain the other author and leave the originals unchanged. Re-adding a wish and inspecting the output must keep the wish.

## Manual acceptance

- Import the same CSV twice, check once, pause one job and verify another. Relaunch and reimport. Export only the active wish. Clear Wishlist and Downloads histories in both orders and check the other history and saved file each time. Confirm an overdue check runs once after wake.
- In Search, add a wish and check that saving alone starts no transfer. Find editions. Exercise a pause, restart and resume. Verify the chosen edition, provider, output path and wish after completion.
- Check Settings and Network for the same account controls and compare the saved username with the terminal. Distinguish enabled, connected and eligible files. Test a rejected replacement using a fake account backend. Never delete a real user's generated login to test the dialog.
- With **Stay connected** on, check for one idle login after launch. Try a terminal search, change sharing, then quit. Check that the app session closes. Repeat with the option off and check that launching leaves Soulseek idle.
- Use consenting peers and synthetic material for any live sharing test. A successful login test proves only authentication and a server response. A simulated route change covers scheduling logic. Test a real transition separately before claiming network recovery.
- Validate an actual signed upgrade using the [release runbook](release-runbook.md).
