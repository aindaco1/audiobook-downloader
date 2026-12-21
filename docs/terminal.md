# Terminal menu and CLI

Follow [setup](../README.md#terminal) first. Run commands from the repository root. The launcher prefers `.venv`. Running `./m4b` opens the keyboard menu. The Mac app and terminal share preferences and the wishlist. They have separate transfer lifecycles and Keychain entries.

## Keyboard menu

| Key | Home | Results |
| --- | --- | --- |
| T / A | Search title or author | A toggles alternate editions |
| S | Wishlist | Open wishlist |
| + | | Add the selected book to the wishlist |
| N / B | N opens Network | Next or previous page |
| D | View batch downloads | |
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
./m4b find --help
~~~

The source options are `all`, `both`, `shelf`, `bay`, `golden`, `soulseek` and `saved`. The default `all` includes enabled providers. The older `both` option combines Shelf and Bay. `saved` reads saved Bay listings. `--json` can include temporary URLs and peer data. Keep it private.

Replace `RESULT_ID` with the exact edition identifier from the results. A wish ID identifies a work in your list and cannot select a recording.

~~~sh
./m4b get RESULT_ID
./m4b get RESULT_ID --no-fallback --output "/path/to/target-folder"
./m4b get --help
~~~

`--output` is the exact destination directory. The default uses the configured author folder. Use `--no-repair` to skip optional post-processing of a single M4B, `--no-cover` to keep artwork and `--no-names` to skip edition matching. Choosing a multi-track result ID requests a lossy AAC join. **Check the edition and source count before running get.**

## Manage wishes

~~~sh
./m4b wishlist add "Persuasion" --author "Jane Austen"
./m4b wishlist list
./m4b wishlist remove ITEM_ID
~~~

Use the first column of the list for `ITEM_ID`. `./m4b wishlist clear --yes` clears every entry. A verified download removes its matching wishes automatically. An explicitly cleared list stays empty on restart.

## Inspect or repair a local book

~~~sh
./m4b check "/path/to/Book.m4b" --json
./m4b repair --dry-run --no-cover --no-names "/path/to/Book.m4b"
./m4b repair "/path/to/Book.m4b"
~~~

The preview leaves the file unchanged. Online metadata requests depend on the options selected. The optional `--listen` flag uses a separately installed local Whisper model. On `get` it requires repair. Keep originals until you have checked the output.

## Network

`./m4b network` checks provider connectivity. Read [sharing defaults](../SECURITY.md) before enabling Soulseek. Reopen the menu after changing settings elsewhere.

## Soulseek account

Press **K** on the home screen. The menu and CLI use the same terminal login. The signed app has its own Keychain entry. Both read the same search switch and sharing folder.

| Key | Command | Effect |
| --- | --- | --- |
| R | `./m4b soulseek status` | Read the saved terminal username, live local session and eligible file count |
| T | `./m4b soulseek test` | Test the terminal login and server response without searching or sharing |
| L | `./m4b soulseek login` | Ask for a username and masked password, then test before saving |
| E | `./m4b soulseek on` or `./m4b soulseek off` | Create or reuse a dedicated login when enabling, retain it when disabling |
| F | `./m4b soulseek forget --yes` | Delete the terminal login and turn off the shared switch |

Use an interactive terminal for login. Never pass a password as a command argument. An unused name may register a new account. Saving a login leaves the search switch unchanged. Forgetting a generated password can lose access to the account. The app login and remote account remain intact.
