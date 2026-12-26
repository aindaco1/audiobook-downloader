# Roadmap

See the [changelog](CHANGELOG.md) for shipped features. These proposals have no promised release dates. Keep one shared engine and preserve existing libraries and settings.

## Next checks

| Question | Evidence needed |
| --- | --- |
| Can another peer retrieve a shared file? | Use two consenting clients and a generated M4B in a dedicated folder. Verify listing and transfer, repeat with sharing off, and confirm originals and unrelated files stay hidden. |
| Does retry work across real network changes? | Start a controlled stalled job, switch networks, and verify one retry on the same job. Retain partial bytes and leave paused jobs alone. Document server login, server reply and peer response separately. |
| Does the updater work on a fresh Mac? | Install a previous public ZIP in Applications on another supported machine, upgrade through the signed feed and confirm the helper, settings, wishlist and queue still work. |

## Internet Archive provider

Keep [LibriVox selection](docs/user-guide.md#choose-a-librivox-recording) manual until recording identity can be established reliably. Different recordings can share a filename, and some embed a filename instead of the work title. Test exact titles, author, language and recording evidence before considering automatic selection. Preserve the shared Wishlist and fallback checks.

## Possible improvements

- Give a book that stays on the wishlist after verification a short explanation when the title or author is ambiguous. Keep automatic removal conservative.
- Expand chapter coverage only with edition-specific evidence. Add fixtures for different readings of the same book and reject mismatched timing tables.
- Automate the offline checks on a clean macOS worker. Use disposable directories and generated audio. Keep signing and publication separate.

## Constraints

Preserve individual titles, chapter accuracy, free sources and explicit control of sharing. Avoid adding a second catalog, background sharing service or duplicate queue policy without a concrete need. Revisit priorities when a reproducible failure affects a reader.
