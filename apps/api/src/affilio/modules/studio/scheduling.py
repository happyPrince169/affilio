"""When a Studio worker may start another job: it never competes with the machine's other work."""

from __future__ import annotations

import os
import socket
from pathlib import Path

from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.modules.media import exports


def host_name(settings: Settings) -> str:
    return settings.studio_host_name or socket.gethostname()


def available_memory_mb() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return None


def load_per_cpu() -> float | None:
    """Of the whole machine, also inside a container."""
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except OSError:
        return None


def reason_to_wait(session: Session, settings: Settings) -> str | None:
    load = load_per_cpu()
    if load is not None and load > settings.studio_max_load_per_cpu:
        return "machine_busy"
    memory = available_memory_mb()
    if memory is not None and memory < settings.studio_min_available_memory_mb:
        return "low_memory"
    if settings.studio_yield_to_exports and exports.any_running(session):
        return "export_running"
    return None
