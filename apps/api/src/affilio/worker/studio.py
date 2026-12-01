"""`python -m affilio.worker.studio` — Studio ingest worker (F0).

One file at a time, at low priority. Not part of any compose file yet: run it where the
originals are readable and MEDIA_STUDIO_PATH is writable.

    python -m affilio.worker.studio               # loop until SIGTERM/SIGINT
    python -m affilio.worker.studio --once        # process everything that is due, then exit
    python -m affilio.worker.studio --healthcheck # exit 0 when the heartbeat file is fresh
"""

from __future__ import annotations

import os
import signal
import socket
import sys
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import structlog

from affilio.core.config import Settings, get_settings
from affilio.core.logging import configure_logging
from affilio.db.session import get_session_factory
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import scheduling
from affilio.modules.studio.ingest import StudioIngestor, claim_next, recover_stale

log = structlog.get_logger("affilio.studio")

WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


class StudioWorker:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        registry: MediaRootRegistry | None = None,
        session_factory=None,
        worker_id: str = WORKER_ID,
    ) -> None:
        self.settings = settings or get_settings()
        self.registry = registry or MediaRootRegistry.from_settings(self.settings)
        self.session_factory = session_factory or get_session_factory()
        self.worker_id = worker_id
        self.stop_event = threading.Event()
        self.waiting: str | None = None
        self.ingestor = StudioIngestor(
            self.settings, self.registry, self.session_factory, worker_id=worker_id
        )

    def run_once(self) -> bool:
        with self.session_factory() as session:
            for job in recover_stale(
                session, stale_after=timedelta(seconds=self.settings.studio_stale_after_seconds)
            ):
                log.warning("studio.ingest.recovered", job_id=str(job.id), status=job.status.value)
            session.commit()
            busy = scheduling.reason_to_wait(session, self.settings)
            if busy is not None:
                if busy != self.waiting:
                    log.info("studio.ingest.waiting", reason=busy)
                self.waiting = busy
                return False
            self.waiting = None
            job = claim_next(
                session,
                self.worker_id,
                host=scheduling.host_name(self.settings),
                max_running=self.settings.studio_max_running,
                max_running_per_host=self.settings.studio_max_running_per_host,
            )
            if job is None:
                return False
            session.commit()
            job_id = job.id
        log.info("studio.ingest.start", job_id=str(job_id))
        self.ingestor.run(job_id)
        log.info("studio.ingest.end", job_id=str(job_id))
        return True

    def touch_heartbeat(self) -> None:
        try:
            self.settings.studio_heartbeat_path.write_text(datetime.now(UTC).isoformat())
        except OSError as exc:  # pragma: no cover - diagnostics only
            log.debug("studio.heartbeat_file_failed", error=str(exc))

    def run_forever(self) -> None:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: self.stop_event.set())
        log.info("studio.started", studio_root=bool(self.registry.studio))
        while not self.stop_event.is_set():
            self.touch_heartbeat()
            try:
                did_work = self.run_once()
            except Exception as exc:
                log.exception("studio.iteration_failed", error=str(exc))
                did_work = False
            if not did_work:
                self.stop_event.wait(self.settings.studio_poll_interval_seconds)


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
    worker = StudioWorker(settings)
    if "--once" in argv:
        count = 0
        while worker.run_once():
            count += 1
        sys.stdout.write(f"{count} Studio job(s) processed\n")
        return 0
    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
