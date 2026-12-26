"""Keyboard interface for the same finder, transfer and repair functions as the CLI."""
import curses
import json
import os
import subprocess
import textwrap
import time
from pathlib import Path

import audio
import fallback
import chapters
from cli import facts
import join_audio
import preferences
import recovery
import network
import peer
import library as storage
import soulseek
import wishlist
from select_books import edition_title, language
from finder import ORDERS, display_books, find
from net import Client, Problem
from progress import QUEUE, bar, clock
from book_actions import fix as fix_copy, link, route, shortlist

ENTER = ("\n", "\r", curses.KEY_ENTER)
BACK = ("q", "\x1b", curses.KEY_LEFT)


def draw(win, y, line, attr=0):
    height, width = win.getmaxyx()
    if 0 <= y < height:
        text = "".join(c if c.isprintable() else " " for c in str(line))
        if len(text) > width-4:
            text = text[:max(0, width-5)] + "…"
        try:
            win.addstr(y, 2, text, attr)
        except curses.error:
            pass  # narrow window or a double-width character at the right edge


def screen(win, title, footer=""):
    win.erase()
    draw(win, 1, "M4B Finder   /   " + title, curses.A_BOLD | curses.color_pair(1))
    draw(win, win.getmaxyx()[0]-2, footer, curses.A_BOLD)


def message(win, title, lines, wait=True, footer=None):
    screen(win, title, footer or ("Enter  Back" if wait else "Ctrl+C  Cancel"))
    y = 3
    height, width = win.getmaxyx()
    for line in lines:
        for row in textwrap.wrap(str(line), max(12, width-5)):
            if y < height-3:
                draw(win, y, row)
                y += 1
    win.refresh()
    if wait:
        win.get_wch()


def prompt(win, label, *, secret=False):
    value = ""
    while True:
        screen(win, label, "Enter  Continue     Esc  Back")
        display = "•" * len(value) if secret else value
        draw(win, 4, "> " + display[-max(1, win.getmaxyx()[1]-8):] + "▏")
        key = win.get_wch()
        if key in ENTER or key == "\x1b":
            return "" if key == "\x1b" else (value if secret else value.strip())
        if key in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            value = value[:-1]
        elif isinstance(key, str) and key.isprintable():
            value += key


def choose(win, title, rows, footer, selected=0, detail=None, empty=(), *, shortcuts=()):
    while True:
        height, width = win.getmaxyx()
        count = max(1, height - (10 if detail else 7))
        start = max(0, selected-count+1)
        position = f"     {selected+1} of {len(rows)}" if len(rows) > count else ""
        screen(win, title + position, footer)
        for i in range(start, min(len(rows), start+count)):
            draw(win, 3+i-start, (" › " if i == selected else "   ") + rows[i],
                 curses.A_REVERSE | curses.A_BOLD if i == selected else 0)
        if detail and rows:
            for i, line in enumerate(detail(selected)):
                draw(win, height-6+i, line, curses.A_DIM if i == 2 else 0)
        if not rows:
            y = 3
            for line in empty or ["No matches on this page."]:
                for row in textwrap.wrap(line, max(12, width-5)):
                    if y < height-3:
                        draw(win, y, row)
                        y += 1
        key = win.get_wch()
        if isinstance(key, str):
            key = key.lower()
        if key in shortcuts:
            return key, selected
        if key in (curses.KEY_UP, "k", curses.KEY_DOWN, "j") and rows:
            selected = (selected + (-1 if key in (curses.KEY_UP, "k") else 1)) % len(rows)
        elif key != curses.KEY_RESIZE:
            return key, selected


def indicator(win, title):
    start = time.monotonic()

    def update(info):
        elapsed = time.monotonic()-start
        width = min(45, win.getmaxyx()[1]-8) if win is not None else 30
        fraction = getattr(info, "fraction", None)
        lines = [bar(fraction, width, int(elapsed*4)), str(info), "Elapsed " + clock(elapsed)]
        message(win, title, lines, False)
    return update


def downloads(win):
    win.timeout(1000)
    try:
        while True:
            try:
                data = json.loads(QUEUE.read_text())
            except (OSError, ValueError):
                data = {}
            stale = time.time() - data.get("updated", 0) > 45
            active = data.get("running") and not stale
            title = "Downloads" if active or not data else "Downloads   /   Last update"
            footer = "Enter  Back"
            if data:
                stamp = time.strftime("%H:%M:%S", time.localtime(data["updated"]))
                footer += ("     Live · " if active else "     Last report · ") + stamp
            screen(win, title, footer)
            width = min(24, win.getmaxyx()[1]-9)
            items = data.get("items", [])
            if not items:
                draw(win, 3, "No pending batch downloads. New transfers show progress as you save.")
            for i, item in enumerate(items):
                y = 3 + 3*i
                if y+1 >= win.getmaxyx()[0]-2:
                    draw(win, win.getmaxyx()[0]-3, f"{len(items)-i} more · enlarge the window")
                    break
                fraction = item["fraction"]
                title = item["title"]
                if fraction is not None:
                    title = bar(fraction, width) + "  " + title
                draw(win, y, title, curses.A_BOLD)
                draw(win, y+1, item["status"])
            try:
                if win.get_wch() in ENTER + BACK:
                    return
            except curses.error:
                pass  # refresh on timeout
    finally:
        win.timeout(-1)


def check_peers(win, b, preview, result=None):
    while True:
        result = result or peer.probe(b.release, indicator(win, b.title))
        if result.ready and not preview:
            return True
        actions = "R  Check again     Enter  Back"
        if not preview:
            actions = "D  Try anyway     " + actions
        message(win, b.title, result.lines(), False, actions)
        key = win.get_wch()
        result = None
        if key not in ("r", "R"):
            return not preview and key in ("d", "D")


def process(win, path, fix, joined=None, *, downloaded=None, source=None):
    status = "Joined" if joined else "Checked"
    r = joined
    if fix:
        result = fix_copy(path, indicator(win, path.name), source=source)
        status = "Repaired" if result["status"] == "verified" else "Checked · unchanged"
        r = result.get("report")
    r = r or audio.inspect(path)
    if r.get("originals"):
        status += " · Originals · " + r["originals"]
    if fix or downloaded:
        path = storage.organize(path, r, downloaded)
    if downloaded:
        wishlist.fulfill(downloaded, r)
    m = r["metadata"]
    lines = [str(path), f"{m['author'] or '?'}   ·   Read by {m['narrator'] or '?'}",
             f"{language(m['language']) or '?'}   ·   {r['codec']} {r['kbps'] or '?'} kb/s   ·   {len(r['chapters'])} markers",
             *r["warnings"]]
    if m.get("published"):
        lines.insert(2, "Published " + m["date"])
    if m.get("comment"):
        lines.insert(3, m["comment"])
    if fix and "covr" in result["tags"]:
        lines.insert(1, "New cover embedded and verified")
    if fix and (result["chapters"] or {}).get("asin"):
        lines.insert(1, "Chapter names matched to edition " + result["chapters"]["asin"])
    labels = [c["title"] for c in r["chapters"] if not chapters.generic(c["title"])]
    if labels:
        lines.append("Chapter titles · " + "   /   ".join(labels[:3]) + (" …" if len(labels) > 3 else ""))
    message(win, status, lines)


def copy_link(win, url, label):
    subprocess.run(["pbcopy"], text=True, input=url, check=True)
    message(win, "Link copied", [label])


def network_screen(win):
    while True:
        message(win, "Network", ["Checking providers…"], False)
        lines = [network.describe(row) for row in network.check()]
        message(win, "Network · from this Mac", lines, False, "R Refresh    Enter Back")
        if win.get_wch() not in ("r", "R"):
            return


def wishes(win):
    index = 0
    while True:
        rows = wishlist.edit()
        labels = [("✓ " if row["owned"] else "") + " · ".join(filter(None, (row["title"], row["author"])))
                  for row in rows]
        index = min(index, max(0, len(rows)-1))
        key, index = choose(win, "Wishlist", labels, "Enter Find   + Add   - Remove   C Clear   Esc Back",
                            index, empty=["Press + to add a title and author."])
        if key in BACK:
            return
        if key == "+":
            title = prompt(win, "Book title")
            if title:
                author = prompt(win, "Author (required)")
                if author:
                    wishlist.edit("add", title=title, author=author)
        elif rows and key == "-":
            wishlist.edit("remove", ident=rows[index]["id"])
        elif rows and key == "c":
            message(win, "Clear active wishes?", ["Completed wishes, files and downloads will stay as they are."], False,
                    "Y Clear active wishes   Any other key Back")
            if win.get_wch() in ("y", "Y"):
                wishlist.edit("clear")
        elif rows and key in ENTER:
            results(win, "title", rows[index]["title"], rows[index]["author"])


def results(win, field, query, author=""):
    prefs = preferences.settings()
    page, all_editions, index = 1, prefs["expanded"], 0
    order, m4b_only = "preferred", False
    client = Client()
    while True:
        hidden = 0
        if field == "saved":
            books = shortlist()
            more = False
        else:
            client.notify = indicator(win, query)
            terms = {"author": author, field: query}
            groups, hidden, more = find(client, **terms, page=page, show_all=all_editions, source="all")
            books = [b for group in groups for b in group]
        def label(b):
            action = route(b)
            source = "Golden · " if b.golden else "Soulseek · " if b.soul and action != "Soulseek" else ""
            if b.archive:
                source = "Archive · " + (b.edition.capitalize() + " · " if b.edition else "")
            lang = f"{b.lang} · " if b.lang else ""
            return f"{action:8}  " + source + lang + ("[Collection] " if b.collection else "") + edition_title(b)
        original = books
        warnings = list(dict.fromkeys(client.warnings))
        empty = ["No matching individual M4Bs on this page." if not all_editions else "No matches on this page."]
        if hidden and not all_editions:
            empty.append(f"Press A to see {hidden} hidden matches, including collections.")
        empty.extend(warnings[:4])
        if field != "saved":
            empty.append("R  Retry search     S  Open saved shortlist")
        note = warnings[0] if warnings else "English first   ·   P2P uses public peers"
        if any("saved Bay" in w for w in warnings):
            note = next((w for w in warnings if w.startswith("AudioBook Bay:")), "Bay unavailable")
            note = note.replace("AudioBook Bay:", "Bay ·") + " Saved matches · R retry"

        def details(i):
            b = books[i]
            path = audio.destination(b)
            if path.is_file():
                source = soulseek.availability(b) if b.soul else note
                return [str(path),
                        "Enter checks the saved copy. Other editions share this filename.", source]
            data = facts(b)
            order = ("Files", "Chapters", "Duration", "Audio", "Size")
            summary = " · ".join(data[k] for k in order if k in data)
            if b.soul and not b.parts:
                partial = soulseek.partial_path(b, storage.staging())
                resume = f"Resume from {partial.stat().st_size/b.size:.1%}" if partial.is_file() else b.files[0]
                return [f"{b.author or 'Author unknown'} · {soulseek.availability(b)}", summary, resume]
            if b.parts:
                rule = join_audio.listing(b)
                warning = soulseek.availability(b) if b.soul else note
                if rule and rule.get("damaged"):
                    warning = "Damaged source · some speech may be missing"
                sizes = " · ".join(f"{data[k]} {label}" for k, label in
                                   (("Source size", "source"), ("Joined size", "joined")) if k in data)
                return [f"{b.author}   ·   {b.narrator or 'Reader unknown'}", summary, sizes or data["Output"], warning]
            return [f"{b.author}   ·   {b.narrator or 'Reader unknown'}", summary, note]

        while True:
            books = display_books(original, order, m4b_only)
            rows = [label(b) for b in books]
            title = query + (f"   /   {page}" if page>1 else "") + "   ·   " + ORDERS[order]
            if m4b_only:
                title += "   ·   M4B only"
            footer = "O Sort  M M4B only  "
            if books:
                footer += "Enter Save/view  + Wish  P Peers  L Copy  "
            if field != "saved":
                footer += ("N Next  " if more else "") + ("B Prev  " if page>1 else "") + ("A Best  " if all_editions else "A All  ")
            footer += "Esc Back"
            index = min(index, max(0,len(rows)-1))
            hint = ["No single M4B files on this page. Press M to show all formats."] if m4b_only and original else empty
            key, index = choose(win, title, rows, footer, index, details, hint)
            if key in BACK:
                return
            if key == "m":
                m4b_only, index = not m4b_only, 0
                continue
            if key == "o":
                choices = list(ORDERS)
                order = choices[(choices.index(order) + 1) % len(choices)]
                index = 0
                continue
            if key == "a" and field != "saved":
                all_editions, page, index = not all_editions, 1, 0
                break
            if key == "r" and field != "saved":
                client = Client()
                break
            if key == "s" and field != "saved":
                wishes(win)
                break
            if (key == "n" and more) or (key == "b" and page>1):
                page, index = page + (1 if key == "n" else -1), 0
                break
            if not books:
                continue
            b = books[index]
            if key == "+":
                row = wishlist.edition_entry(b)
                wishlist.edit("add", title=row["title"], author=row["author"])
                message(win, "Saved to wishlist", [row["title"]])
            elif key == "l":
                url = link(client, b)
                if url:
                    copy_link(win, url, b.title)
            elif key in ENTER or key == "p":
                try:
                    current = route(b)
                    if current == "Active":
                        message(win, "Already downloading", [b.title, "This transfer is running in another process.",
                                                            "Press D at the main menu to see the batch."])
                        continue
                    progress = indicator(win, b.title)
                    auto = prefs["auto"]
                    if current in ("P2P", "Resume") and key == "p":
                        check_peers(win, b, True)
                        continue
                    if current == "P2P":
                        availability = peer.probe(b.release, progress)
                        if not availability.ready:
                            if auto and b.author:
                                progress(availability.lines()[0] + " · Checking other sources…")
                            alternate = fallback.alternatives(client, b, progress=progress) if auto else None
                            if alternate:
                                process(win, alternate[0], prefs["repair"], downloaded=b,
                                        source=client.transfer_book or b)
                                continue
                            if not check_peers(win, b, False, availability):
                                continue
                            auto = False  # Already exhausted alternatives for this selection.
                    elif b.soul and key == "p":
                        message(win, b.title, [soulseek.availability(b), "One peer offered this file. R refreshes the search."])
                        continue
                    elif key == "p":
                        message(win, b.title, ["Peer checks apply to P2P and Resume entries only."])
                        continue
                    if current == "Saved":
                        process(win, audio.destination(b), False)
                        continue
                    if current == "Link" and b.golden:
                        subprocess.run(["open", b.golden], check=True)
                        continue
                    if current == "Join":
                        rule = join_audio.listing(b)
                        lines = [f"Join {facts(b)['Files']} into one M4B at 128 kbps AAC.",
                                 "AAC is lossy. New tracks go to Trash after complete verification."
                                 if prefs["trashOriginals"] else "AAC is lossy. Original tracks stay in M4B Originals.",
                                 "Use the verified chapter map for this recording." if rule else
                                 "Use embedded chapters where available, otherwise mark each track."]
                        if rule and rule.get("damaged"):
                            lines.append("Damaged source · some speech may be missing. Save a recovered copy?")
                        message(win, b.title, lines, False, "Enter  Join and verify     Esc  Back")
                        if win.get_wch() not in ENTER:
                            continue
                    progress("Connecting…")
                    path, info = fallback.download(client, b, progress=progress, auto=auto, artwork=prefs["artwork"],
                                                   metadata=prefs["repair"], names=prefs["names"])
                    process(win, path, prefs["repair"] and not b.parts, info if b.parts else None, downloaded=b,
                            source=client.transfer_book or b)
                except KeyboardInterrupt:
                    message(win, "Stopped", ["Completed downloads remain in your library."])
                except (Problem, OSError, RuntimeError) as exc:
                    message(win, "Could not finish", [str(exc)])


def soulseek_screen(win):
    while True:
        try:
            lines = soulseek.account_lines(soulseek.account())
        except Problem as exc:
            lines = [soulseek.configure("status"), str(exc)]
        message(win, "Soulseek account", lines + ["The Mac app and terminal use one Keychain login."],
                False, "E On/off   T Test   L Login   I Import   F Forget   R Refresh   Esc Back")
        key = win.get_wch()
        if isinstance(key, str):
            key = key.lower()
        if key in BACK or key in ENTER:
            return
        if key == "e":
            action = "off" if soulseek.ENABLED.is_file() else "on"
            prefs = preferences.settings()
            lines = (["Keep the login in Keychain and stop including Soulseek results."] if action == "off" else
                     ["Create or reuse a free login in this Mac’s Keychain.",
                      "The Mac app may stay connected while open. Peers can see searches and your IP.",
                      "Share completed M4Bs while connected in " + prefs["share"]
                      if prefs["sharing"] else "Sharing is off."])
            message(win, "Soulseek", lines, False, f"Enter Turn {action}    Esc Back")
            if win.get_wch() in ENTER:
                message(win, "Soulseek", ["Changing settings…"], False)
                soulseek.configure(action)
            continue
        username = password = ""
        if key == "l":
            username = prompt(win, "Replace shared login · unused names may register · username")
            if not username:
                continue
            password = prompt(win, "Password · Enter to test and save in Keychain", secret=True)
            if not password:
                continue
        elif key == "i":
            message(win, "Import previous terminal login?", ["Test and copy it to the shared Keychain entry.",
                    "An existing shared login will be kept."], False, "Y Import    Any other key Cancel")
            if win.get_wch() not in ("y", "Y"):
                continue
        elif key == "f":
            message(win, "Forget shared login?", ["This turns off Soulseek in the app and terminal.",
                    "A generated password may be lost."],
                    False, "Y Forget    Any other key Cancel")
            if win.get_wch() not in ("y", "Y"):
                continue
        elif key != "t":
            continue
        message(win, "Soulseek", ["Working…"], False)
        profile = soulseek.account({"t": "test", "l": "login", "i": "import", "f": "forget"}[key], username, password)
        password = ""
        message(win, "Soulseek account", soulseek.account_lines(profile))


def retained(win):
    folders = sorted((preferences.HOME / "Recovery").glob("*/recovery.json"))
    rows = [preferences.read(f, {}).get("book", {}).get("title", "Unknown") + " · " + f.parent.name
            for f in folders]
    key, index = choose(win, "Retained downloads", rows, "Enter  Retry verification     R  Repair and verify     Esc  Back",
                        empty=["No retained terminal downloads."])
    if rows and (key in ENTER or key == "r"):
        folder = recovery.terminal_folder(folders[index].parent.name)
        book, path, _ = recovery.recover(folder, "repair" if key == "r" else "verify", indicator(win, rows[index]))
        process(win, path, key == "r", downloaded=book, source=book)


def main(win):
    curses.curs_set(0)
    if curses.has_colors():
        curses.use_default_colors()
        curses.init_pair(1, curses.COLOR_CYAN, -1)
    items = ["T   Search by title", "A   Search by author", "S   Wishlist · Saved shortlist", "D   Downloads",
             "V   Verify or repair a retained download", "N   Network status", "C   Check local file", "R   Repair local file", ""]
    index = 0
    while True:
        items[-1] = "K   Soulseek account · " + soulseek.configure("status").removeprefix("Soulseek ")
        key, index = choose(win, "Audiobooks", items, "↑ ↓  Choose     Enter  Select     Q  Quit", index,
                            shortcuts=("k",))
        if key in ENTER:
            key = items[index][0].lower()
        try:
            if key in BACK:
                return
            if key == "s":
                wishes(win)
            elif key == "d":
                downloads(win)
            elif key == "v":
                retained(win)
            elif key == "k":
                soulseek_screen(win)
            elif key == "n":
                network_screen(win)
            elif key in ("t", "a"):
                field = "title" if key == "t" else "author"
                query = prompt(win, "Search by " + field)
                if query:
                    results(win, field, query)
            elif key in ("c","r"):
                raw = prompt(win, "Drop an M4B here or type its path")
                if raw:
                    path = Path(raw.strip("'\x22").replace("\\ ", " ")).expanduser()
                    process(win, path, key == "r")
        except KeyboardInterrupt:
            continue
        except (Problem, OSError, RuntimeError, subprocess.CalledProcessError) as exc:
            message(win, "Could not finish", [str(exc)])


def run():
    os.environ.setdefault("ESCDELAY", "30")
    curses.wrapper(main)
