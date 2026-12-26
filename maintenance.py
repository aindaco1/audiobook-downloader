"""Library maintenance has no transfer or wishlist authority."""
import hashlib

from mutagen import MutagenError

import audiobookshelf as shelf
import book_actions
import library
import preferences
import repair
from net import Problem


def inspect(path):
    result = repair.run(path, dry_run=True, maintenance=True)
    report = result["report"]
    fixes = []
    if result["status"] == "preview":
        if result["tags"] or result["language"]:
            fixes.append("Normalize metadata")
        if result["chapters"] or not fixes:
            fixes.append("Repair chapter index")
    return dict(report=report, fixes=fixes, digest=result["original_sha256"])


def row_for(path, entry, pending):
    report = entry["report"]
    warnings = report["warnings"]
    fixes = entry["fixes"].copy()
    target, hide = library.file_plan(path, report)
    if target != path:
        fixes.append("Rename to " + target.name)
    if hide:
        fixes.append("Hide Finder extension")
    if pending:
        fixes, warnings = [], ["Use Retry Repair in Downloads to verify this transfer."]
    return dict(id=entry["id"], title=str(path.relative_to(library.root()).with_suffix("")),
                issues=fixes + warnings, review=bool(warnings),
                repairable=not pending and bool(fixes or warnings))


def run(request, progress, describe):
    command = request["command"]
    if command in ("connect", "disconnect", "automatic"):
        if command == "automatic":
            shelf.configure(request.get("automatic"))
        else:
            shelf.account(request)
        state = dict(shelfConnected=shelf.enabled(), shelfAutomatic=bool(shelf.automatic()))
        if command != "automatic":
            state.update(audit=[], auditSummary="Scan to refresh the library.")
        return state
    selected = request.get("selected", {})
    if command not in ("scan", "repair", "sync") or (command != "scan" and not (
            isinstance(selected, dict) and selected and all(isinstance(t, str) for t in selected.values()))):
        raise Problem("Scan the library and choose the books to update.")
    paths = list(library.media_files())
    cache = preferences.HOME / "library-scan.json"
    saved = preferences.read(cache, {})
    if not isinstance(saved, dict) or request.get("force") and command == "scan":
        saved = {}
    jobs = preferences.read(preferences.HOME / "downloads.json", [])
    if not isinstance(jobs, list):
        raise Problem("Check the Downloads queue before scanning.")
    pending = {j.get("path") for j in jobs if isinstance(j, dict) and j.get("pendingRepairSHA256")}
    server, unavailable = None, None
    try:
        server = shelf.account()
        if server:
            server.items()
    except Problem as exc:
        server, unavailable = None, str(exc)
    if command == "sync" and not server:
        raise Problem(unavailable or "Connect to Audiobookshelf before syncing.")
    rows, refreshed, index = [], [], {}
    reused = repaired = synced = 0
    if command != "scan":
        paths = [p for p in paths if isinstance(saved.get(str(p)), dict)
                 and saved[str(p)].get("id") in selected]
        if len(paths) != len(selected):
            raise Problem("The library changed. Scan again before updating.")
        index = saved.copy()
    for i, path in enumerate(paths, 1):
        label = f"{i} of {len(paths)} · {path.stem}"
        progress(label)
        previous = key = str(path)
        entry = saved.get(key)
        try:
            stamp = list(library.media_stamp(path))
            cached = (isinstance(entry, dict) and entry.get("stamp") == stamp
                      and isinstance(entry.get("report"), dict) and entry.get("digest"))
            update = command != "scan"
            verified = False
            if update and (not cached or key in pending or path.is_symlink()):
                raise Problem("File changed or awaiting a download retry. Scan again.")
            if command == "repair":
                if not row_for(path, entry, False)["repairable"]:
                    raise Problem("No repair was offered. Scan again.")
                result = book_actions.fix(path, lambda msg: progress(label + " · " + msg),
                                          expected_sha256=entry["digest"], maintenance=True)
                verified = result["status"] == "verified"
                entry = dict(report=result["report"], fixes=[],
                             digest=result["repaired_sha256"] if verified else entry["digest"])
                _, hide = library.file_plan(path, entry["report"])
                path = library.organize(path, entry["report"])
                key = str(path)
                if previous != key:
                    index.pop(previous, None)
                    verified = True  # The repair rechecked the selected digest before renaming.
                repaired += int(verified or (hide and not library.file_plan(path, entry["report"])[1]))
                stamp = list(library.media_stamp(path))
            elif command == "sync":
                if not selected[entry["id"]] or repair.file_hash(path) != entry["digest"]:
                    raise Problem("File or selection changed. Scan again.")
            elif cached:
                reused += 1
            else:
                entry = inspect(path)
            if path.is_symlink() or list(library.media_stamp(path)) != stamp:
                raise Problem("File changed during inspection. Scan again.")
            ident = hashlib.sha256((key + entry["digest"]).encode()).hexdigest()
            entry.update(id=ident, stamp=stamp)
            row = row_for(path, entry, key in pending)
            queued = shelf.enqueue(path, entry["report"], entry["digest"]) if verified else None
            if queued and queued != shelf.QUEUED:
                row.update(server=queued, review=True)
            elif server and key not in pending and not queued:
                approved = selected[ident] if command == "sync" else None
                status, token = shelf.check(server, path, entry["report"], approved)
                if status != shelf.MATCH:
                    row.update(server=status, syncToken=token)
                    row["review"] |= not token
                elif approved:
                    synced += 1
            if update:
                detail = describe(path, entry["report"])
                if key != previous:
                    detail["previousPath"] = previous
                refreshed.append(detail)
            index[key] = entry
            if row["issues"] or row.get("server"):
                rows.append(row)
        except (OSError, Problem, MutagenError, ValueError, TypeError, KeyError, IndexError) as exc:
            index.pop(key, None)
            message = str(exc) if isinstance(exc, Problem) else "Inspection failed. Check the file and scan again."
            rows.append(dict(id=hashlib.sha256(key.encode()).hexdigest(), title=path.stem,
                             issues=[message], review=True, repairable=False))
    preferences.save_json(cache, index)
    if command == "scan":
        summary = f"{len(paths)} books · {reused} unchanged since last scan · {len(rows)} to check"
    else:
        summary = f"{repaired} repaired · {synced} synced · {len(rows)} selected books still need attention"
    if unavailable:
        summary += " · " + unavailable
    return dict(audit=rows, refreshed=refreshed, auditSummary=summary, shelfConnected=shelf.enabled())
