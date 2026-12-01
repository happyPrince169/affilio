"""The machines that process Studio jobs: who they are and what they may do."""

from __future__ import annotations

import os
import platform
import re
import subprocess
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.orm import Session

from affilio import __version__
from affilio.core.config import Settings
from affilio.core.errors import NotFoundError
from affilio.modules.studio import scheduling
from affilio.modules.studio.models import StudioWorkerSlot

ALIVE_SECONDS = 90
_MACHINE_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class RegistrationRefused(Exception):  # noqa: N818 - a refusal, not a fault
    pass


def db_now(session: Session) -> datetime:
    """The one clock every machine shares."""
    return session.scalar(select(func.clock_timestamp()))


def machine_id(settings: Settings) -> str:
    value = scheduling.host_name(settings).lower()
    if settings.studio_dedicated and not settings.studio_host_name:
        raise RegistrationRefused("A dedicated worker needs STUDIO_HOST_NAME")
    value = re.sub(r"[^a-z0-9-]", "-", value)[:63]
    if not _MACHINE_ID.match(value):
        raise RegistrationRefused("STUDIO_HOST_NAME must be 2-63 letters, digits or dashes")
    return value


def worker_id(settings: Settings, slot: int, instance: str) -> str:
    return f"{slot_prefix(settings, slot)}{instance}"


def slot_prefix(settings: Settings, slot: int) -> str:
    return f"{machine_id(settings)}/{slot}/"


def install_id(settings: Settings) -> str:
    """Kept on the machine's own disk: tells two machines with one name apart."""
    base = settings.studio_scratch_path
    if base is None:
        return f"host:{platform.node()}"
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = base / "install-id"
    try:
        with path.open("x") as handle:
            handle.write(uuid.uuid4().hex)
    except FileExistsError:
        pass
    return path.read_text().strip()


def capabilities(settings: Settings) -> dict[str, Any]:
    try:
        first = subprocess.run(  # noqa: S603
            [settings.media_ffmpeg_path, "-version"], capture_output=True, timeout=10, check=False
        ).stdout.splitlines()[0]
        ffmpeg = first.decode("utf-8", "replace")[:80]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        ffmpeg = None
    return {
        "cpus": os.cpu_count(),
        "memory_mb": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 1024**2,
        "ffmpeg": ffmpeg,
        "accelerators": [],  # CPU only; see docs/deployment/studio-pc-worker.md
    }


def limits(settings: Settings) -> dict[str, Any]:
    return {
        "threads": settings.studio_threads,
        "max_running_per_host": settings.studio_max_running_per_host,
        "max_running": settings.studio_max_running,
        "max_load_per_cpu": settings.studio_max_load_per_cpu,
        "min_available_memory_mb": settings.studio_min_available_memory_mb,
        "nice": settings.studio_nice,
        "scratch": settings.studio_scratch_path is not None,
    }


def register(session: Session, settings: Settings, *, slot: int, instance: str) -> None:
    """Announce this process. One live process per machine and slot: the caller holds the local
    slot lock, so an older process of this machine is gone; another machine with the same name
    is refused while it is alive. Commits nothing."""
    machine, install = machine_id(settings), install_id(settings)
    session.execute(select(func.pg_advisory_xact_lock(0x5D11)))
    row = session.scalar(
        select(StudioWorkerSlot).where(
            StudioWorkerSlot.machine_id == machine, StudioWorkerSlot.slot == slot
        )
    )
    now = db_now(session)
    others = session.scalars(
        select(StudioWorkerSlot).where(
            StudioWorkerSlot.machine_id == machine, StudioWorkerSlot.install_id != install
        )
    )
    for other in others:
        alive = now - other.last_seen_at < timedelta(seconds=ALIVE_SECONDS)
        if alive and other.stopped_at is None:
            raise RegistrationRefused(f"Another machine named '{machine}' is running")
    values = {
        "instance_id": instance,
        "install_id": install,
        "hostname": platform.node()[:255],
        "version": __version__,
        "limits": limits(settings),
        "capabilities": capabilities(settings),
        "started_at": now,
        "last_seen_at": now,
        "stopped_at": None,
        "state": "starting",
    }
    if row is not None:
        session.execute(
            update(StudioWorkerSlot).where(StudioWorkerSlot.id == row.id).values(**values)
        )
        return
    # `enabled` is left to its default (off) on a dedicated machine: an admin lets it in. The
    # worker's database account cannot write that column at all.
    if not settings.studio_dedicated:
        values["enabled"] = True
    session.execute(insert(StudioWorkerSlot).values(machine_id=machine, slot=slot, **values))


def seen(
    session: Session, settings: Settings, *, slot: int, instance: str, state: str
) -> StudioWorkerSlot | None:
    """Update this process's row. None: another process took the slot over."""
    done = session.execute(
        update(StudioWorkerSlot)
        .where(
            StudioWorkerSlot.machine_id == machine_id(settings),
            StudioWorkerSlot.slot == slot,
            StudioWorkerSlot.instance_id == instance,
        )
        .values(
            last_seen_at=func.clock_timestamp(),
            state=state[:64],
            resources={
                "load_per_cpu": scheduling.load_per_cpu(),
                "available_memory_mb": scheduling.available_memory_mb(),
                "scratch_free_bytes": _free(settings.studio_scratch_path),
            },
        )
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:
        return None
    return session.scalar(
        select(StudioWorkerSlot)
        .where(StudioWorkerSlot.machine_id == machine_id(settings), StudioWorkerSlot.slot == slot)
        .execution_options(populate_existing=True)
    )


def _free(path: Path | None) -> int | None:
    try:
        info = os.statvfs(path) if path else None
    except OSError:
        return None
    return info.f_bavail * info.f_frsize if info else None


def stopped(session: Session, settings: Settings, *, slot: int, instance: str) -> None:
    session.execute(
        update(StudioWorkerSlot)
        .where(
            StudioWorkerSlot.machine_id == machine_id(settings),
            StudioWorkerSlot.slot == slot,
            StudioWorkerSlot.instance_id == instance,
        )
        .values(stopped_at=func.clock_timestamp(), state="stopped")
        .execution_options(synchronize_session=False)
    )


# ------------------------------------------------------------------------------- admin


def list_slots(session: Session) -> list[StudioWorkerSlot]:
    return list(
        session.scalars(
            select(StudioWorkerSlot)
            .order_by(StudioWorkerSlot.machine_id, StudioWorkerSlot.slot)
            .limit(200)
        )
    )


def configure(
    session: Session, machine: str, *, enabled: bool | None, max_running: int | None, set_max: bool
) -> list[StudioWorkerSlot]:
    rows = list(
        session.scalars(select(StudioWorkerSlot).where(StudioWorkerSlot.machine_id == machine))
    )
    if not rows:
        raise NotFoundError("Worker not found")
    for row in rows:
        if enabled is not None:
            row.enabled = enabled
        if set_max:
            row.max_running = max_running
    session.flush()
    return rows
