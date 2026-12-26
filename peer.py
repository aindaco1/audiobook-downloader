"""Resolve a public Bay release and select just its single audiobook."""
import fcntl
import os
import shutil
import time
import tempfile
from dataclasses import dataclass
from contextlib import contextmanager
from pathlib import Path

from net import Problem, Stalled
from progress import Transfer
from select_books import HASH

TRACKERS = ["udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
            "udp://tracker.torrent.eu.org:451/announce", "udp://tracker.dler.org:6969/announce",
            "udp://exodus.desync.com:6969/announce", "udp://open.tracker.cl:1337/announce",
            "udp://tracker.qu.ax:6969/announce", "udp://tracker.theoks.net:6969/announce",
            "udp://tracker.bittor.pw:1337/announce"]


def select(files):
    choices = []
    for i in range(files.num_files()):
        path = Path(files.file_path(i))
        if path.is_absolute() or ".." in path.parts or files.file_flags(i) & 8:  # symlink
            raise Problem("Unsafe path in the file list.")
        if path.suffix.lower() in (".m4b", ".mp3", ".aac", ".m4a", ".ogg", ".opus", ".flac", ".wav"):
            choices.append((i, path))
    if len(choices) != 1 or choices[0][1].suffix.lower() != ".m4b":
        raise Problem("This release does not contain exactly one M4B as its only audio.")
    return choices[0]


def partial(ref, directory):
    if not HASH.fullmatch(ref):
        raise Problem("Missing or invalid release ID.")
    return directory / (".m4b-" + ref.lower() + ".partial")


def state(ref, directory):
    try:
        fd = os.open(partial(ref, directory), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return "P2P"
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return "Resume"
    except BlockingIOError:
        return "Active"
    finally:
        os.close(fd)


def session(lt):
    settings = dict(alert_mask=int(lt.alert.category_t.error_notification | lt.alert.category_t.storage_notification |
                                  lt.alert.category_t.tracker_notification),
                    enable_upnp=False, enable_natpmp=False, enable_lsd=False,
                    listen_interfaces="0.0.0.0:0,[::]:0", enable_incoming_tcp=False,
                    allowed_fast_set_size=0, unchoke_slots_limit=0,
                    choking_algorithm=0, max_web_seed_connections=0, connections_limit=60,
                    dht_bootstrap_nodes="dht.libtorrent.org:25401,router.bittorrent.com:6881,router.utorrent.com:6881",
                    announce_to_all_trackers=True, announce_to_all_tiers=True)
    engine = lt.session(settings)
    blocked = lt.ip_filter()
    for lo, hi in [("0.0.0.0","0.255.255.255"), ("10.0.0.0","10.255.255.255"),
                   ("127.0.0.0","127.255.255.255"), ("169.254.0.0","169.254.255.255"),
                   ("172.16.0.0","172.31.255.255"), ("192.168.0.0","192.168.255.255"),
                   ("224.0.0.0","255.255.255.255"), ("::","1fff:ffff:ffff:ffff:ffff:ffff:ffff:ffff"),
                   ("4000::","ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff")]:
        blocked.add_rule(lo, hi, 1)
    engine.set_ip_filter(blocked)
    return engine


@contextmanager
def transfer(ref, directory, progress):
    """Keep partial audio across interruptions, with one writer per release."""
    folder = partial(ref, directory)
    try:
        folder.mkdir(mode=0o700)
        (folder / ".finder").touch()
    except FileExistsError:
        if folder.is_symlink() or not (folder / ".finder").is_file():
            raise Problem("An unrelated file or folder occupies the transfer path.")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    locked = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError:
            raise Problem("This download is already running.") from None
        if any(p.is_symlink() or (p.is_file() and p.stat().st_nlink > 1) for p in folder.rglob("*")):
            raise Problem("Unsafe links in the transfer folder.")
        data = folder / "data"
        data.mkdir(mode=0o700, exist_ok=True)
        yield fetch(ref.lower(), data, progress)
        shutil.rmtree(folder, ignore_errors=True)
    finally:
        if locked and folder.exists() and not (folder / "release.torrent").exists():
            try:
                (folder / "data").rmdir()
                (folder / ".finder").unlink()
                folder.rmdir()
            except OSError:
                pass
        os.close(fd)


@dataclass(frozen=True)
class Availability:
    contacts: int
    seeds: int | None
    others: int | None
    ready: bool

    def lines(self):
        if self.ready:
            label = "File list received · one M4B confirmed"
        elif not self.contacts:
            label = "No peers connected during this check"
        else:
            label = "Connected briefly · no usable file list yet"
        if self.seeds is None:
            trackers = "Tracker availability unknown"
        elif not self.seeds and not self.others:
            trackers = "No peers reported by responding trackers"
        else:
            trackers = (f"Trackers report up to {self.seeds} seed{'s' if self.seeds != 1 else ''}"
                        f" and {self.others} other peer{'s' if self.others != 1 else ''}")
        return [label, trackers]


def params(lt, ref, folder):
    if not HASH.fullmatch(ref):
        raise Problem("Invalid release ID.")
    p = lt.parse_magnet_uri("magnet:?xt=urn:btih:" + ref)
    p.save_path = str(folder.resolve())
    p.trackers = TRACKERS
    flags = lt.torrent_flags
    p.flags &= ~(flags.paused | flags.auto_managed)
    p.flags |= flags.default_dont_download | flags.override_web_seeds | flags.override_trackers
    return p


def library():
    try:
        import libtorrent
        return libtorrent
    except ImportError:
        raise Problem("Install libtorrent from requirements.txt or copy the magnet with L.") from None


def probe(ref, progress, seconds=12):
    """Ask trackers and try the metadata handshake. Never enable any file."""
    lt = library()
    with tempfile.TemporaryDirectory(prefix="m4b-check-") as temp:
        engine = session(lt)
        handle = engine.add_torrent(params(lt, ref, Path(temp)))
        seeds = others = None
        contacts = 0
        started = time.monotonic()
        try:
            for i in range(len(TRACKERS)):
                handle.scrape_tracker(i)
            while True:
                elapsed = time.monotonic() - started
                for alert in engine.pop_alerts():
                    if isinstance(alert, lt.scrape_reply_alert) and alert.complete >= 0 and alert.incomplete >= 0:
                        seeds = max(seeds or 0, alert.complete)
                        others = max(others or 0, alert.incomplete)
                status = handle.status()
                contacts = max(contacts, status.num_peers)
                if status.has_metadata:
                    handle.pause()
                    info = handle.torrent_file()
                    if str(info.info_hashes().v1) != ref.lower():
                        raise Problem("Release ID mismatch.")
                    select(info.layout())
                    return Availability(max(contacts, 1), seeds, others, True)
                if elapsed >= seconds:
                    return Availability(contacts, seeds, others, False)
                count = "waiting for tracker replies" if seeds is None else f"{seeds} seeds reported"
                progress(f"Checking peers · {status.num_peers} connected · {count} · {int(elapsed)}s / {seconds}s")
                time.sleep(.25)
        finally:
            handle.pause()
            engine.remove_torrent(handle)
            engine.pause()


def fetch(ref, folder, progress):
    lt = library()
    engine = session(lt)
    config = params(lt, ref, folder)
    metadata = folder.parent / "release.torrent"
    if metadata.is_file():
        config.ti = lt.torrent_info(str(metadata))
        if str(config.ti.info_hashes().v1) != ref:
            raise Problem("Saved release ID mismatch.")
    handle = engine.add_torrent(config)
    file = None
    last_wanted, updated = 0, time.monotonic()
    try:
        while True:
            state = handle.status()
            if state.errc.value():
                raise Problem("Torrent transfer failed. Check available space and try again.")
            if state.total_payload_upload:
                raise Problem("Unexpected upload. Transfer stopped.")
            if file is None and state.has_metadata:
                info = handle.torrent_file()
                if str(info.info_hashes().v1) != ref.lower():
                    raise Problem("Release ID mismatch.")
                files = info.layout()
                index, name = select(files)
                if not metadata.exists():
                    temp = metadata.with_suffix(".tmp")
                    temp.write_bytes(lt.bencode(lt.create_torrent(info).generate()))
                    temp.replace(metadata)
                size = files.file_size(index)
                if not 0 < size < shutil.disk_usage(folder).free:
                    raise Problem("Invalid size or insufficient free space.")
                file = folder / name
                handle.prioritize_files([4 if n == index else 0 for n in range(files.num_files())])
                handle.resume()
                updated = time.monotonic()
                continue
            # A boundary piece can also contain bytes from an unselected file.
            verified = handle.file_progress(lt.torrent_handle.piece_granularity)[index] if file else 0
            if file and state.is_finished and verified == size:
                handle.pause()
                handle.flush_cache()
                for _ in range(200):
                    if any(isinstance(a, lt.cache_flushed_alert) for a in engine.pop_alerts()):
                        if file.is_file() and not file.is_symlink() and file.stat().st_size == size:
                            return file
                        break
                    time.sleep(.1)
                raise Problem("Could not verify the completed file on disk.")
            # Incoming blocks keep a slow peer active even before a piece verifies.
            if state.total_wanted_done > last_wanted:
                last_wanted, updated = state.total_wanted_done, time.monotonic()
            if time.monotonic() - updated > (180 if file else 60):
                raise Stalled("No progress. Choose this release again later to resume.")
            progress(Transfer(verified, size if file else 0, state.download_payload_rate,
                              state.num_peers, int(time.monotonic() - updated), seeds=state.num_seeds))
            engine.pop_alerts()
            time.sleep(.5)
    finally:
        handle.pause()
        engine.remove_torrent(handle)
        engine.pause()
