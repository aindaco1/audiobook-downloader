# Terminal menu and CLI

Follow [setup](../README.md#terminal) first. Run commands from the repository root. The launcher prefers `.venv`. Running `./m4b` opens the keyboard menu. The Mac app and terminal share preferences, the wishlist and the Soulseek login. Only the Mac app maintains the download queue.

The [M4B Originals folder](user-guide.md#files-chapters-and-sound) applies to both joins and repairs, including explicit output directories. To configure it without the app, set `originals` to an existing dedicated folder’s absolute path in [settings.json](cli-app-contract.md). Remove that key to restore the default.

By default, new repair backups and new source tracks go to Trash after verification with complete metadata. Set `"trashOriginals": false` in the same file to keep them all. Inspection, previews and previously saved originals are unaffected.

## Keyboard menu

| Key | Home | Results |
| --- | --- | --- |
| T / A | Search title or author | A toggles alternate editions |
| S | Wishlist | Open wishlist |
| + | | Add the selected book to the wishlist |
| N / B | N opens Network | Next or previous page |
| O / M | | Cycle through sort orders or toggle single M4B files only |
| D | View batch downloads | |
| V | Choose a retained terminal download | |
| K | Configure Soulseek | |
| C / R | Inspect or repair an M4B | R retries search |
| P / L | | Check peers or copy the link |
| Enter | Choose | Save, join, resume or inspect |
| Esc / Q | Quit | Back |

In the wishlist, **+** adds, **-** removes one selected entry, **C** asks before clearing and **Enter** looks for editions. Use the arrow keys to navigate. A terminal download runs in that terminal. It does not create a Mac queue row.

## Search and save

~~~sh
./m4b --help
./m4b find --author "Jane Austen"
./m4b find --title '("old man" OR fisherman) AND sea' --author Hemingway
./m4b find --title Persuasion --all --page 1
./m4b find --title Persuasion --sort size --m4b-only
./m4b find --help
~~~

The source options are `all`, `both`, `shelf`, `bay`, `golden`, `archive`, `soulseek` and `saved`. The default `all` includes enabled providers. The older `both` option combines Shelf and Bay. `saved` reads saved Bay listings. `--json` can include temporary URLs and peer data. Keep it private.

Use `./m4b find --source archive --title "As You Like It" --author Shakespeare --all` to [compare LibriVox recordings](user-guide.md#choose-a-librivox-recording). Run the printed `./m4b get` command for the chosen `ia-` ID. In the terminal menu, press **A** to show alternative editions.

The menu and CLI sort and filter the current page. Use `--sort size` or `size-desc` for completed size, including estimated joined size. Unknown sizes come last. Use `network` or `network-desc` to order by provider. These sorts give each edition its own row. The default `preferred` order groups editions by work. Use `--m4b-only` to keep single M4B files.

Replace `RESULT_ID` with the exact edition identifier from the results. A wish ID identifies a work in your list and cannot select a recording.

~~~sh
./m4b get RESULT_ID
./m4b get RESULT_ID --no-fallback --output "/path/to/target-folder"
./m4b get --help
~~~

`--output` is the exact destination directory. The default uses the configured author folder. Use `--no-repair` to skip optional metadata and chapter lookup on downloads and joins, `--no-cover` to keep artwork and `--no-names` to skip edition matching. Choosing a multi-track result ID requests a lossy AAC join. **Check the edition and source count before running get.**

## Manage wishes

~~~sh
./m4b wishlist add "Persuasion" --author "Jane Austen"
./m4b wishlist list
./m4b wishlist remove ITEM_ID
./m4b wishlist template books.csv
./m4b wishlist import books.csv
./m4b wishlist export active.csv
~~~

The menu and CLI list active wishes. Use the first column for `ITEM_ID`. Each new wish requires a title and author. Fill in the blank template before importing the [two-column UTF-8 CSV](user-guide.md#bring-in-a-list). Export writes a new file containing active wishes. Only the Mac app schedules checks. Terminal additions join the next full check.

Verified downloads move matching wishes to Completed. `./m4b wishlist clear --yes` clears Active and `./m4b wishlist clear-completed --yes` clears Completed. Both leave files and download jobs alone.

## Recover a download

After a failed check, press **V** at home, select the file, then press **Enter** to verify or **R** to repair and verify. The CLI prints a recovery ID. Use `./m4b recover ID` or `./m4b recover ID --repair`. Both reuse the same bytes and honor the original explicit output directory. Terminal copies live in `Recovery/ID` under the settings folder until saved. Mac app jobs stay in Downloads.

## Inspect or repair a local book

~~~sh
./m4b check "/path/to/Book.m4b" --json
./m4b repair --dry-run --no-cover --no-names "/path/to/Book.m4b"
./m4b repair "/path/to/Book.m4b"
~~~

The preview leaves the file unchanged and reports how many seconds of silence would be removed. Set `"trimSilence": false` in the shared settings to preserve long pauses during repairs and joins. Online metadata requests depend on the options selected. `--names` includes the [local spoken heading check](user-guide.md#files-chapters-and-sound) when chapters are missing. The optional `--listen` flag also checks language and existing numbered markers using Whisper. On `get` it requires repair. Keep originals until you have checked the output.

## Network

`./m4b network` checks provider connectivity. Read [sharing defaults](../SECURITY.md) before enabling Soulseek. Reopen the menu after changing settings elsewhere.

## Soulseek account

Press **K** on the home screen. The menu, CLI and Mac app use the same Keychain login, search switch and sharing folder. Terminal searches and downloads can use the Mac app’s [open connection](user-guide.md#stay-signed-in). Leave the app open until those transfers finish. With the app closed, terminal commands connect on demand.

| Key | Command | Effect |
| --- | --- | --- |
| R | `./m4b soulseek status` | Read the shared username, live local session and eligible file count |
| T | `./m4b soulseek test` | Test the login and server response without searching or sharing |
| L | `./m4b soulseek login` | Ask for a username and masked password, then test before saving for all clients |
| I | `./m4b soulseek import` | Test and copy the former terminal login only if the shared entry is empty |
| E | `./m4b soulseek on` or `./m4b soulseek off` | Enable or disable Soulseek everywhere. Enabling can start the Mac app’s persistent session. |
| F | `./m4b soulseek forget --yes` | Delete the shared login and turn off Soulseek everywhere |

If you previously used only the terminal, import your old login before creating a new one. If the Mac app already has a login, all three clients use it. The old terminal entry stays untouched and is never selected automatically. macOS may ask you to allow Keychain access when you first use the shared login from another client.

Before testing, replacing, importing or forgetting a login, turn off **Stay connected** in the app and finish Soulseek activity. Use an interactive terminal for login. Never pass a password as a command argument. An unused name may register a new account. Saving a login leaves the search switch unchanged. Forgetting a generated password can lose access to the account.

## Private book metadata

The app, CLI and TUI share an optional `book-metadata.json` in the [state directory](cli-app-contract.md#local-state). Use it for a preferred logline, a translation or a collection. Match one entry by full title and author. Supply the first publication year of the work. Series and position are optional.

~~~json
[
  {
    "title": "Orbit",
    "author": "Ann Li",
    "year": 1981,
    "logline": "Two stranded pilots have one orbit to find their way home.",
    "series": "Space",
    "position": 1
  }
]
~~~

Add `listed_title` for an alternate listing of the same work. Either title must match a single entry for that author. The app writes the preferred `title` to the book. For a local jacket, put its SHA-256 in `cover_sha256` and the image in `Cache/cover-<sha256>.jpg`. Normal image checks still apply.

For a verified performance, supply both `narrator` and `publisher`. Repairs require a matching `packet_sha256` from the audio check. An optional `alternative_packet_sha256` covers a second FFmpeg version verified on the same audio. Joins require `tracks_sha256` from the retained tracks’ `source.sha256`. A file checksum cannot substitute for either. Conflicting credits stay in place unless `misattributed_reader` matches both existing reader fields on a verified M4B. Corrections to a conflicting publisher also require its exact old value in `misattributed_publisher`.

For several performances of one work, put the fingerprints and credits in a `recordings` array within the same entry. Only a unique fingerprint match can supply a performance’s credits or optional `subtitle`. Keep the main title in `title` and use `listed_title` for a longer title already on the file.

If an independently verified MP3 set combines several original tracks per file, `track_groups` lists the number in each file. For example, `[3, 3, 2]` requires the labels `01/08`, `04/08` and `07/08` in both the track numbers and the track titles. The album and ordered `tracks_sha256` must match. Check that the recording is complete before supplying a grouping.

`repair` looks up missing metadata even during preview. `--no-names` disables online chapter matching. `--no-cover` skips artwork requests. Use `check` for a read-only local inspection.

## Optional library records

```sh
./m4b catalog --harvard "Pride and Prejudice" "Jane Austen"
./m4b catalog selected-records.json library-of-congress.xml
./m4b check "/path/to/Book.m4b"
./m4b repair --dry-run --no-cover --no-names "/path/to/Book.m4b"
```

The first command sends only the supplied search terms to Harvard LibraryCloud
and checks up to 35 results. The second reads local Harvard LibraryCloud JSON
or Library of Congress MARCXML exports (UTF-8, up to 16 MiB per file).
Use selected extracts. No bulk download or automatic library upload occurs.
The local library-records.sqlite3 index is stored under M4B_HOME and may be
removed to clear the evidence. For offline review use check. Repair previews
retain the app's existing online catalog behavior.
