"""Small, shared snapshots for the foreground and batch displays."""
from dataclasses import dataclass
import preferences

QUEUE = preferences.HOME / "queue.json"


def batch_action(ident):
    return preferences.read(preferences.HOME / "batch-actions.json", {}).get(ident, "")


def clock(seconds):
    minutes, sec = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02}m" if hours else f"{minutes}:{sec:02}"


@dataclass(frozen=True)
class Stage:
    label: str
    fraction: float

    def __str__(self):
        return f"{self.label} · {self.fraction:.1%}"


@dataclass(frozen=True)
class PeerWait:
    idle: int
    busy: bool = False
    position: int | None = None

    def __str__(self):
        if self.position:
            return f"Soulseek · waiting for peer · queue position {self.position} · {clock(self.idle)}"
        if self.busy:
            return "Soulseek · waiting for peer to finish another book"
        return f"Soulseek · waiting for peer · {self.idle}s / 120s"


@dataclass(frozen=True)
class Transfer:
    done: int
    total: int
    rate: float
    peers: int | None = None
    idle: int = 0
    seeds: int | None = None

    @property
    def fraction(self):
        return min(1., max(0., self.done / self.total)) if self.total else None

    def __str__(self):
        parts = []
        if self.total:
            parts.append(f"{self.fraction:.1%} of {self.total / 1e6:.0f} MB")
        else:
            parts.append("Waiting for file list")
        if self.peers is not None:
            parts.append("No connected peers" if not self.peers else f"{self.peers} connected")
        if self.seeds is not None:
            parts.append(f"{self.seeds} seed{'s' if self.seeds != 1 else ''}")
        if 0 < self.rate < 1000:
            parts.append(f"{self.rate:.0f} B/s")
        elif self.rate > 0:
            parts.append(f"{self.rate / 1e6:.1f} MB/s" if self.rate >= 1e6 else f"{self.rate / 1e3:.1f} kB/s")
        if self.idle >= 15:
            parts.append("No progress for " + clock(self.idle))
        return " · ".join(parts)


def bar(fraction, width, tick=0):
    width = max(3, width)
    if fraction is None:
        pos = tick % (width-2)
        return "[" + ("═" * 3).rjust(pos + 3).ljust(width) + "]"
    filled = int(width * min(1., max(0., fraction)))
    return "[" + "█" * filled + "·" * (width - filled) + "]"
