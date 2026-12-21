# Working on Audiobook Downloader

This file applies to the whole repository. Start with the [project handoff](docs/codex-project-handoff.md). Read the relevant section of the [documentation index](docs/README.md) before changing an unfamiliar subsystem.

## Orient yourself

- Run `git status -sb` and `git log -3 --oneline --decorate`. Check [script/Info.plist](script/Info.plist) for the build identity. Distinguish the checkout, the installed app and the latest published release.
- This is a personal, standalone macOS app with a shared Python engine. Keep the interface compact. Put matching, media, provider and wishlist policy in Python. Swift owns presentation, concurrent jobs, network changes and Sparkle.
- Prefer a small change to the existing owner. Trace its callers in [engine.py](engine.py), [cli.py](cli.py) and [tui.py](tui.py). Keep older saved jobs and settings readable. Pair new JSON fields with optional Swift fields and tests.
- Use [ROADMAP.md](ROADMAP.md) for proposals and [CHANGELOG.md](CHANGELOG.md) for shipped behavior. Neither is evidence of the current machine's queue or library.

## Protect the library

- Test with generated audio and a temporary `M4B_HOME`. The Mac app supplies its own Application Support path. Launching a development build can reach the real queue. See [test isolation](docs/testing.md).
- Never overwrite an existing destination. Keep source tracks and backups. For metadata repairs, verify unchanged audio packets before replacement. A join is a separate, explicit lossy conversion.
- Keep discovery broad and automatic selection strict. Require recording-specific evidence before changing chapter times. Keep named chapters and real subtitles.
- Only a verified transfer may fulfill a wish. Use `wishlist.fulfill` and the existing lock. A search hit, file on disk, inspection, partial, failed repair or progress percentage cannot establish success. The legacy batch has its own completion evidence.
- Keep credentials in Keychain. Keep personal listings, library files, paths, queue snapshots, caches, provider URLs with tokens and signing material out of commits and logs. Respect provider cooldowns. Use only authorized source material.

## Verify the change

Run from the repository root after [setup](CONTRIBUTING.md).

~~~sh
M4B_HOME="$(mktemp -d)" .venv/bin/python -m unittest discover -s tests
swift test --package-path macos -c release
git diff --check
~~~

Add focused regression tests. Update the user guide for visible behavior, the contract for protocol changes and the handoff if ownership or the starting workflow changes. Avoid repeating instructions across guides.

Use [the release runbook](docs/release-runbook.md) for authorized releases. Keep source changes separate from publishing. Preserve a rollback copy and active transfers. Report which checks actually ran, which used fixtures and which remain unverified.
