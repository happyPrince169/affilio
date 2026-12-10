"""`python -m affilio.worker.studio` — Studio ingest worker (F0).

One file at a time per process, at low priority. Runs next to the files (NAS) or on a dedicated
machine with network mounts and a local scratch disk (docs/deployment/studio-pc-worker.md).

    python -m affilio.worker.studio [--slot N]    # loop until SIGTERM/SIGINT
    python -m affilio.worker.studio --once        # process everything that is due, then exit
    python -m affilio.worker.studio --check       # report configuration problems, change nothing
    python -m affilio.worker.studio --healthcheck # exit 0 when the heartbeat file is fresh
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import signal
import sys
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import structlog
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from affilio.core.config import Settings, get_settings
from affilio.core.enums import StudioIngestJobStatus
from affilio.core.logging import configure_logging
from affilio.db.session import get_session_factory
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import edits, localize, providers, scheduling, storage, workers
from affilio.modules.studio.ingest import StudioIngestor, claim_next, recover_stale, release
from affilio.modules.studio.models import StudioIngestJob

log = structlog.get_logger("affilio.studio")


class StudioWorker:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        registry: MediaRootRegistry | None = None,
        session_factory=None,
        slot: int = 1,
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = registry or MediaRootRegistry.from_settings(self.settings)
        self.session_factory = session_factory or get_session_factory()
        self.slot = slot
        self.instance = uuid.uuid4().hex[:12]
        self.worker_id = workers.worker_id(self.settings, slot, self.instance)
        self.stop_event = threading.Event()
        self.waiting: str | None = None
        self.registered = False
        self._lock = None
        self.ingestor = StudioIngestor(
            self.settings, self.registry, self.session_factory, worker_id=self.worker_id
        )
        self.ingestor.on_beat = lambda session: self._seen(session, "working")
        key = self.settings.studio_api_key
        remote = bool(self.settings.studio_api_url and key)
        registrar = None
        if remote:
            # Another machine: its database account may not create finals; the server does.
            self._http = httpx.Client(timeout=120.0)
            registrar = edits.ApiRegistrar(
                self.settings.studio_api_url,
                key.get_secret_value(),
                self._http.post,
                self.settings.api_v1_prefix,
            )
        self.renderer = edits.EditRenderer(
            self.settings,
            self.registry,
            self.session_factory,
            worker_id=self.worker_id,
            registrar=registrar,
        )
        self.renderer.on_beat = lambda session: self._seen(session, "working")
        enabled = self.settings.studio_edits_enabled
        can_register = remote or not self.settings.studio_dedicated
        self.renders_edits = can_register if enabled is None else enabled
        # Localization needs the three providers; a worker without them leaves it alone.
        self.localizes = providers.configured(self.settings)
        self.localizer: localize.Localizer | None = None

    # ------------------------------------------------------------------ identity
    def acquire_slot(self) -> bool:
        """One process per slot on this machine. The lock dies with the process, so holding it
        proves that an earlier process of the slot is gone."""
        if self._lock is not None:
            return True
        base = self.settings.studio_scratch_path or Path(tempfile.gettempdir())
        base.mkdir(parents=True, exist_ok=True)
        machine = workers.machine_id(self.settings)
        handle = (base / f"studio-worker-{machine}-{self.slot}.lock").open("w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._lock = handle
        return True

    def register(self) -> None:
        if not self.acquire_slot():
            raise workers.RegistrationRefused(f"Slot {self.slot} is in use on this machine")
        with self.session_factory() as session:
            workers.register(session, self.settings, slot=self.slot, instance=self.instance)
            prefix = workers.slot_prefix(self.settings, self.slot)
            left = release(session, prefix)
            left_edits = edits.release(session, prefix) if self.renders_edits else []
            session.commit()
        for job in left:
            log.warning("studio.ingest.released", job_id=str(job.id))
        for edit in left_edits:
            log.warning("studio.edit.released", edit_id=str(edit.id))
        self.registered = True
        self._sweep_scratch()

    def close(self) -> None:
        if self.registered:
            with contextlib.suppress(DBAPIError), self.session_factory() as session:
                workers.stopped(session, self.settings, slot=self.slot, instance=self.instance)
                session.commit()
        self.registered = False
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def _seen(self, session: Session, state: str):
        return workers.seen(
            session, self.settings, slot=self.slot, instance=self.instance, state=state
        )

    def _sweep_scratch(self) -> None:
        base = self.settings.studio_scratch_path
        if base is None:
            return
        with self.session_factory() as session:

            def keep(job_id: uuid.UUID) -> bool:
                job = session.get(StudioIngestJob, job_id)
                return job is not None and job.status in (
                    StudioIngestJobStatus.QUEUED,
                    StudioIngestJobStatus.RUNNING,
                )

            removed = storage.sweep(base, keep)
        if removed:
            log.info("studio.scratch.swept", folders=removed)

    # ---------------------------------------------------------------------- work
    def run_once(self) -> bool:
        """Recover lost jobs, then claim and run at most one. True if one ran."""
        if not self.registered:
            self.register()
        with self.session_factory() as session:
            # Nothing runs in this process now: a job still leased to it was interrupted.
            release(session, self.worker_id)
            for job in recover_stale(
                session, stale_after=timedelta(seconds=self.settings.studio_stale_after_seconds)
            ):
                log.warning("studio.ingest.recovered", job_id=str(job.id), status=job.status.value)
            stale = timedelta(seconds=self.settings.studio_stale_after_seconds)
            if self.localizes:
                localize.release(session, self.worker_id)
                for row in localize.recover_stale(session, stale_after=stale):
                    log.warning("studio.localize.recovered", id=str(row.id), state=row.state.value)
            if self.localizes or self.renders_edits:
                localize.sync_edits(session)  # finished renders settle their localizations
            if self.renders_edits:
                edits.release(session, self.worker_id)
            for edit in (
                edits.recover_stale(session, stale_after=stale) if self.renders_edits else ()
            ):
                log.warning("studio.edit.recovered", edit_id=str(edit.id), status=edit.status.value)
            session.commit()
            busy = (
                storage.problem(self.settings, self.registry)
                or storage.scratch_problem(self.settings)
                or scheduling.reason_to_wait(session, self.settings)
            )
            me = self._seen(session, busy or "idle")
            session.commit()
            if me is None:
                busy = "replaced"
            elif not me.enabled:
                busy = busy or "not_enabled"
            if busy is not None:
                if busy != self.waiting:
                    log.info("studio.ingest.waiting", reason=busy)
                self.waiting = busy
                return False
            self.waiting = None
            own = self.settings.studio_max_running_per_host
            job = claim_next(
                session,
                self.worker_id,
                host=workers.machine_id(self.settings),
                max_running=self.settings.studio_max_running,
                max_running_per_host=own if me.max_running is None else min(own, me.max_running),
            )
            if job is None:
                session.commit()
                return self._other_work(session, me, own)
            session.commit()
            job_id = job.id
        log.info("studio.ingest.start", job_id=str(job_id))
        self.ingestor.run(job_id)
        log.info("studio.ingest.end", job_id=str(job_id))
        return True

    def _other_work(self, session: Session, me, own: int) -> bool:
        """No footage waits: an edit to render, else a source to localize."""
        host = workers.machine_id(self.settings)
        if self.renders_edits:
            # Footage first, then edits: an edit waits for no ingest of its own source.
            limit = own if me.max_running is None else min(own, me.max_running)
            edit = edits.claim_next(
                session,
                self.worker_id,
                host=host,
                max_running=self.settings.studio_max_running,
                max_running_per_host=limit,
            )
            session.commit()
            if edit is not None:
                edit_id = edit.id
                log.info("studio.edit.start", edit_id=str(edit_id))
                session.close()
                self.renderer.run(edit_id)
                log.info("studio.edit.end", edit_id=str(edit_id))
                return True
        if not self.localizes:
            return False
        row = localize.claim_next(
            session,
            self.worker_id,
            host=host,
            daily_limit=self.settings.studio_localization_daily_limit,
        )
        session.commit()
        if row is None:
            return False
        row_id = row.id
        session.close()
        if self.localizer is None:  # the models are loaded when the first source needs them
            self.localizer = localize.Localizer(
                self.settings,
                self.registry,
                self.session_factory,
                providers.from_settings(self.settings),  # another machine: script by the server
                worker_id=self.worker_id,
            )
            self.localizer.on_beat = lambda s: self._seen(s, "working")
        log.info("studio.localize.start", id=str(row_id))
        self.localizer.run(row_id)
        log.info("studio.localize.end", id=str(row_id))
        return True

    def touch_heartbeat(self) -> None:
        try:
            self.settings.studio_heartbeat_path.write_text(datetime.now(UTC).isoformat())
        except OSError as exc:  # pragma: no cover - diagnostics only
            log.debug("studio.heartbeat_file_failed", error=str(exc))

    def run_forever(self) -> None:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: self.stop_event.set())
        log.info("studio.started", worker_id=self.worker_id)
        try:
            while not self.stop_event.is_set():
                self.touch_heartbeat()
                try:
                    did_work = self.run_once()
                except workers.RegistrationRefused as exc:
                    log.error("studio.registration_refused", reason=str(exc))
                    did_work = False
                except Exception as exc:
                    log.exception("studio.iteration_failed", error=exc.__class__.__name__)
                    did_work = False
                if not did_work:
                    self.stop_event.wait(self.settings.studio_poll_interval_seconds)
        finally:
            self.close()


def check(settings: Settings) -> list[str]:
    """Problems that would keep this machine from working. Reads only, except that it creates
    the scratch folder."""
    registry = MediaRootRegistry.from_settings(settings)
    found = [storage.problem(settings, registry), storage.scratch_problem(settings)]
    try:
        workers.machine_id(settings)
    except workers.RegistrationRefused as exc:
        found.append(str(exc))
    try:
        with get_session_factory()() as session:
            skew = abs((workers.db_now(session) - datetime.now(UTC)).total_seconds())
            if skew > 5:
                found.append(f"clock differs from the database by {skew:.0f}s")
    except DBAPIError as exc:
        found.append(f"database: {exc.__class__.__name__}")
    if workers.capabilities(settings)["ffmpeg"] is None:
        found.append("ffmpeg not found")
    return [f for f in found if f]


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    settings = get_settings()
    if "--healthcheck" in argv:
        # A long encode keeps the loop busy, so this only proves the process is not gone.
        try:
            age = time.time() - settings.studio_heartbeat_path.stat().st_mtime
        except OSError:
            return 1
        return 0 if age <= settings.studio_stale_after_seconds else 1
    configure_logging(level=settings.log_level, fmt=settings.log_format)
    if "--check" in argv:
        problems = check(settings)
        sys.stdout.write("\n".join(problems or ["ok"]) + "\n")
        return 1 if problems else 0
    slot = int(argv[argv.index("--slot") + 1]) if "--slot" in argv else 1
    if hasattr(os, "umask"):
        os.umask(0o027)
    worker = StudioWorker(settings, slot=slot)
    if "--once" in argv:
        count = 0
        try:
            while worker.run_once():
                count += 1
        finally:
            worker.close()
        sys.stdout.write(f"{count} Studio job(s) processed\n")
        return 0
    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
