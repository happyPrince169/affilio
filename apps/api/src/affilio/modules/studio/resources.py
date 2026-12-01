"""What one job costs this machine: CPU time, memory, disk."""

from __future__ import annotations

import resource
import threading
from pathlib import Path

PAGE_MB = resource.getpagesize() / 1024 / 1024


def _rss_mb(pid: str) -> float:
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * PAGE_MB
    except (OSError, ValueError, IndexError):
        return 0.0


def family_rss_mb() -> float:
    """Memory of this process and the programs it started."""
    total = _rss_mb("self")
    try:
        for task in Path("/proc/self/task").iterdir():
            total += sum(_rss_mb(pid) for pid in (task / "children").read_text().split())
    except OSError:
        pass
    return total


class Meter:
    """`with Meter() as m: …; m.snapshot()`"""

    def __init__(self, interval: float = 0.25) -> None:
        self.interval = interval
        self.peak_mb = 0.0
        self._stop = threading.Event()

    def __enter__(self) -> Meter:
        self._start = self._usage()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _watch(self) -> None:
        while not self._stop.is_set():
            self.peak_mb = max(self.peak_mb, family_rss_mb())
            self._stop.wait(self.interval)

    @staticmethod
    def _usage() -> tuple[float, int, int]:
        own = resource.getrusage(resource.RUSAGE_SELF)
        kids = resource.getrusage(resource.RUSAGE_CHILDREN)
        return (
            own.ru_utime + own.ru_stime + kids.ru_utime + kids.ru_stime,
            own.ru_inblock + kids.ru_inblock,
            own.ru_oublock + kids.ru_oublock,
        )

    def snapshot(self) -> dict[str, float]:
        cpu, read, written = (b - a for a, b in zip(self._start, self._usage(), strict=True))
        return {
            "cpu_seconds": round(cpu, 2),
            "peak_rss_mb": round(self.peak_mb, 1),
            "disk_read_mb": round(read * 512 / 1e6, 1),  # local disk; network is transfer_*
            "disk_write_mb": round(written * 512 / 1e6, 1),
        }
