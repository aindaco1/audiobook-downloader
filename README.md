# Audiobook Downloader

Search for an author or title, compare recordings, and save a verified M4B in an author folder. The Mac app, keyboard menu and command line use one Python engine.

[Download the Mac app](https://github.com/aindaco1/audiobook-downloader/releases/latest) · [User guide](docs/user-guide.md) · [Troubleshooting](docs/troubleshooting.md) · [What changed](CHANGELOG.md)

## Check your library

Open [Library → Scan & Repair](docs/user-guide.md#scan-and-repair) to review metadata and chapter issues, repair selected files or compare books with Audiobookshelf.

## Check a publication year

A book can be much older than its recording. Use the [optional catalog command](docs/terminal.md#optional-library-records) to import selected records from Harvard or the Library of Congress. Open file details to see the matching edition alongside your existing metadata. No catalog search runs automatically.

## Start on a Mac

On an Apple silicon Mac with macOS 15 or later, download the release ZIP, unzip it and move **Audiobook Downloader** to **Applications**. The app includes Python, FFmpeg, FFprobe and the offline Whisper speech checker. Use **Settings → Updates** to check the installed version or request an update.

1. In **Search**, enter a title such as `crime punishment` or a surname such as `hemingway`. Add an author filter to narrow a title search. Both fields support phrases and Boolean expressions.
2. Compare the language, chapter information, recording, size and source. Individual novels come first. The app favors English, then Spanish, with a preference for chaptered, single-file M4Bs. [**Join**](docs/user-guide.md#files-chapters-and-sound) converts ordered tracks into one M4B. To retain all source tracks and repair backups, turn off **Move verified originals to Trash** in Settings.
3. Choose **Download**. Follow progress in **Downloads** or return to Search while the book transfers. The default destination is `~/Desktop/Audiobooks/Author Name/Full Title.m4b`.

[**Wishlist**](docs/user-guide.md#keep-a-wishlist) accepts a title and author, bookmarks or a [CSV template](docs/wishlist-template.csv). Check once or enable Auto-queue to check immediately, on new additions and every 12 hours by default while the Mac app is open. Each check queues up to one matching M4B per work. Verified wishes move to Completed.

## Before connecting

The Mac app, [terminal menu and CLI](docs/terminal.md#soulseek-account) use one Soulseek login in Keychain. In **Settings**, review the sharing folder and enable **Search Soulseek**. Choose **Stay connected while the Mac app is open** to sign in automatically and keep sharing between jobs. [Check your session](docs/user-guide.md#soulseek-account) to see which files qualify.

Use material you have permission to download and share. Searches contact enabled providers. BitTorrent peers can exchange pieces and see your IP. Soulseek is optional and starts off. Enabling it also enables sharing of completed M4Bs in the configured folder by default. Review both settings before connecting. See [privacy and security](SECURITY.md).

## Terminal

From a source checkout with Python 3.11, FFmpeg and FFprobe on your path, run the following commands.

~~~sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./m4b
~~~

Use `./m4b --help` for commands or follow the [terminal guide](docs/terminal.md) for shortcuts, search examples and repair previews.

## Working on the project

| Goal | Start here |
| --- | --- |
| Resume work in Codex | [AGENTS.md](AGENTS.md) and [project handoff](docs/codex-project-handoff.md) |
| Find the code that owns a behavior | [Architecture](docs/architecture.md) and [app–engine contract](docs/cli-app-contract.md) |
| Build, test or report an issue | [Contributing](CONTRIBUTING.md) and [testing](docs/testing.md) |
| Prepare and verify an update | [Release runbook](docs/release-runbook.md) |
| Review priorities or history | [Roadmap](ROADMAP.md) and [changelog](CHANGELOG.md) |

[All documentation](docs/README.md) · [GPL-3.0-or-later](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
