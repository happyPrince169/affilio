"""Measure Studio on this machine. Only ever runs against a database whose name ends in
`_bench`, and never writes under the originals it is given.

    python -m affilio.scripts.studio_benchmark ingest --clips DIR --work DIR [--copies 6]
        [--workers 1,2,3] [--threads 2] [--scratch DIR] [--originals ROOT --studio DIR]
        [--output results.jsonl] [--baseline baseline.jsonl]
    python -m affilio.scripts.studio_benchmark library [--assets 540000]

`ingest` processes copies of real clips with one or more worker processes and prints what it
measured. `library` fills the registry with synthetic rows and times the queries people and
workers wait for.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from affilio.core.config import Settings, get_settings
from affilio.core.enums import MembershipRole, StudioIngestJobStatus
from affilio.db.session import get_session_factory
from affilio.modules.identity import workspaces
from affilio.modules.identity.models import Organization
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import ingest, metrics, service
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioIngestJob


def out(data: object) -> None:
    sys.stdout.write(json.dumps(data, default=str) + "\n")
    sys.stdout.flush()


def require_bench(settings: Settings) -> None:
    name = make_url(settings.database_url.get_secret_value()).database or ""
    if not name.endswith("_bench"):
        raise SystemExit(f"Refusing to run: database '{name}' does not end in '_bench'")


def new_actor(session) -> Actor:
    org = Organization(name="Bench", slug=f"bench-{uuid.uuid4().hex[:8]}")
    session.add(org)
    session.flush()
    return Actor(org.id, None, MembershipRole.OWNER)


def cpu_name() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.partition(":")[2].strip()
    except OSError:
        pass
    return platform.processor()


def compare(result: dict, baseline: Path) -> None:
    """How many times the throughput of the same configuration in the baseline file."""
    for line in baseline.read_text().splitlines():
        row = json.loads(line)
        if (row["workers"], row["threads_each"]) == (result["workers"], result["threads_each"]):
            out(
                {
                    "baseline_machine": row["machine"],
                    "baseline_mode": row["mode"],
                    "times_baseline": round(
                        result["media_seconds_per_hour"] / row["media_seconds_per_hour"], 2
                    ),
                }
            )


# ------------------------------------------------------------------------------ ingest


def run_ingest(args: argparse.Namespace) -> None:
    clips = sorted(p for p in Path(args.clips).rglob("*") if p.suffix.lower() in {".mp4", ".mov"})
    if not clips:
        raise SystemExit("No clips found")
    for count in (int(x) for x in args.workers.split(",")):
        run = f"run-{uuid.uuid4().hex[:8]}"
        base = Path(args.work) / run
        base.mkdir(parents=True)
        studio = Path(args.studio) / run if args.studio else base / "studio"
        studio.mkdir(parents=True)
        names = []
        if args.originals:  # real clips where they are (a read-only network mount), not copied
            originals = Path(args.originals)
            names = [c.relative_to(originals).as_posix() for c in clips[: args.copies]]
        else:
            originals = base / "originals"
            originals.mkdir()
            for index in range(args.copies):
                name = f"{index:03d}-{clips[index % len(clips)].name}"
                shutil.copy2(clips[index % len(clips)], originals / name)
                names.append(name)
        env = {
            **os.environ,
            "MEDIA_ORIGINALS_PATH": str(originals),
            "MEDIA_STUDIO_PATH": str(studio),
            "STUDIO_SETTLE_SECONDS": "0",
            "STUDIO_THREADS": str(args.threads),
            "STUDIO_MAX_RUNNING": str(count),
            "STUDIO_MAX_RUNNING_PER_HOST": str(count),
            "STUDIO_MAX_LOAD_PER_CPU": "1000",
            "STUDIO_YIELD_TO_EXPORTS": "false",
            "STUDIO_HOST_NAME": run,
            "STUDIO_SCRATCH_PATH": str(Path(args.scratch) / run) if args.scratch else "",
            "STUDIO_DEDICATED": "false",
            "LOG_LEVEL": "ERROR",
        }
        os.environ.update(env)
        get_settings.cache_clear()
        settings = get_settings()
        registry = MediaRootRegistry.from_settings(settings)
        factory = get_session_factory()
        with factory() as session:
            waiting = select(StudioIngestJob.id).where(
                StudioIngestJob.status == StudioIngestJobStatus.QUEUED
            )
            if session.scalar(waiting.limit(1)) is not None:
                raise SystemExit("Other jobs are queued here; use a database without a library run")
            actor = new_actor(session)
            workspace = service.create_workspace(
                session, actor, s.WorkspaceCreate(name="Bench", type="internal")
            )
            for start in range(0, len(names), 20):
                service.enrol(
                    session,
                    actor,
                    s.EnrolRequest(
                        workspace_id=workspace.id,
                        relative_paths=names[start : start + 20],
                        slate_not_required=True,
                    ),
                    settings=settings,
                    registry=registry,
                )
            session.commit()
            begun = time.monotonic()
            processes = [
                subprocess.Popen(  # noqa: S603
                    [sys.executable, "-m", "affilio.worker.studio", "--once", "--slot", str(slot)],
                    env=env,
                    stdout=subprocess.DEVNULL,
                )
                for slot in range(1, count + 1)
            ]
            for process in processes:
                process.wait()
            wall = time.monotonic() - begun
            m = metrics.measure(session, actor, settings, registry, workspace_id=None, days=1)
        result = {
            "machine": platform.node(),
            "cpu": cpu_name(),
            "mode": "scratch" if args.scratch else "in place",
            "originals": "mounted" if args.originals else "local copy",
            "workers": count,
            "threads_each": args.threads,
            "cpus": os.cpu_count(),
            "clips": len(names),
            "succeeded": m.succeeded,
            "failed": m.failed,
            "wall_seconds": round(wall, 1),
            "media_seconds": m.media_seconds,
            "source_gb": round(m.source_bytes / 1e9, 3),
            "working_gb": round(m.working_bytes / 1e9, 4),
            "media_seconds_per_hour": round(m.media_seconds / wall * 3600),
            "clips_per_hour": round(m.succeeded / wall * 3600, 1),
            "run_seconds": m.run_seconds.model_dump(),
            "wait_seconds": m.wait_seconds.model_dump(),
            "work_per_media_second": m.work_per_media_second.model_dump(),
            "transfer_in_seconds": m.transfer_in_seconds.model_dump(),
            "publish_seconds": m.publish_seconds.model_dump(),
            "cpu_seconds": m.cpu_seconds.model_dump(),
            "peak_rss_mb": m.peak_rss_mb.model_dump(),
            "disk_read_mb": m.disk_read_mb.model_dump(),
            "disk_write_mb": m.disk_write_mb.model_dump(),
            "files_kept_in": str(base),
        }
        out(result)
        if args.output:
            with Path(args.output).open("a") as handle:
                handle.write(json.dumps(result, default=str) + "\n")
        if args.baseline:
            compare(result, Path(args.baseline))


# ----------------------------------------------------------------------------- library

SEED = """
WITH n AS (SELECT generate_series(1, :assets) AS i),
p AS (SELECT id, workspace_id, row_number() OVER (ORDER BY id) - 1 AS r FROM studio_projects
      WHERE organization_id = :org),
pick AS (SELECT n.i, p.id AS project, p.workspace_id AS ws, gen_random_uuid() AS media,
                gen_random_uuid() AS sa
         FROM n JOIN p ON p.r = n.i % :projects),
m AS (INSERT INTO media_assets (id, organization_id, workspace_id, title, status, asset_kind,
        thumbnail_status, ingest_source, duration_seconds)
      SELECT media, :org, ws, 'C' || i, 'active', 'footage', 'skipped', 'scan', 10 FROM pick),
v AS (INSERT INTO media_file_variants (id, asset_id, media_root_id, kind, status, relative_path,
        file_name, extension, file_size, modified_at, last_seen_at, fingerprint)
      SELECT gen_random_uuid(), media, :root, 'original', 'present', 'bench/d' || i % 400 || '/C' ||
        i || '.MP4', 'C' || i || '.MP4', '.mp4', 300000000, now(), now(), md5(i::text) FROM pick),
a AS (INSERT INTO studio_assets (id, organization_id, workspace_id, media_asset_id, project_id,
        source_type, media_type, processing_status, identification, proxy_state, recorded_at,
        fps_num, fps_den, frame_count, created_at, frame_map)
      SELECT sa, :org, ws, media, project, 'real', 'video', 'ready', 'not_required', 'matched',
        now() - i * interval '1 minute', 50, 1, 500, now() - i * interval '1 minute',
        '{"pts_runs": [[1, 499]]}' FROM pick),
j AS (INSERT INTO studio_ingest_jobs (id, organization_id, studio_asset_id, status, stage,
        attempt, max_attempts, lane_id, queued_at, started_at, next_attempt_at)
      SELECT gen_random_uuid(), :org, sa,
        CASE WHEN i <= :backlog THEN 'queued' ELSE 'succeeded' END,
        CASE WHEN i <= :backlog THEN 'queued' ELSE 'done' END, 1, 3, project,
        now() - i * interval '1 minute',
        CASE WHEN i <= :backlog THEN NULL ELSE now() - i * interval '1 minute' END,
        CASE WHEN i <= :backlog THEN now() ELSE NULL END FROM pick),
r AS (INSERT INTO studio_ingest_runs (organization_id, workspace_id, studio_asset_id, attempt,
        worker_host, queued_at, started_at, finished_at, outcome, wait_seconds, run_seconds,
        media_seconds, source_bytes, working_bytes)
      SELECT :org, ws, sa, 1, 'h', now(), now(), now() - i * interval '1 minute', 'succeeded',
        i % 100, 40, 10, 300000000, 4000000 FROM pick WHERE i > :backlog)
INSERT INTO studio_shots (id, organization_id, workspace_id, studio_asset_id, in_frame, out_frame,
        source_in_frame, source_out_frame, in_seconds, out_seconds, origin, label)
SELECT gen_random_uuid(), :org, ws, sa, g * 250, g * 250 + 250, g * 250, g * 250 + 250, g * 5,
       g * 5 + 5, 'auto', CASE WHEN i % 5000 = 0 THEN 'red dress spin' END
FROM pick CROSS JOIN generate_series(0, 1) AS g
"""


def peak_mb() -> int:
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024


def run_library(args: argparse.Namespace) -> None:
    settings = get_settings()
    registry = MediaRootRegistry.from_settings(settings)
    factory = get_session_factory()
    with factory() as session:
        actor = new_actor(session)
        roots = registry.ensure_db_roots(session, actor.organization_id)
        spaces = [
            workspaces.create_workspace(
                session,
                actor.organization_id,
                name=f"W{i}",
                type="internal",
                source_prefix=None,
                brand_kit={},
            )
            for i in range(args.workspaces)
        ]
        projects = [
            service.create_project(
                session,
                actor,
                s.ProjectCreate(
                    workspace_id=spaces[i % len(spaces)].id, name=f"P{i}", production_mode="montage"
                ),
            )
            for i in range(200)
        ]
        session.commit()
        begun = time.monotonic()
        session.execute(
            text(SEED),
            {
                "assets": args.assets,
                "org": actor.organization_id,
                "root": roots["originals"].id,
                "projects": len(projects),
                "backlog": min(5000, args.assets // 10),
            },
        )
        session.commit()
        out({"seeded_assets": args.assets, "seconds": round(time.monotonic() - begun, 1)})
    with get_session_factory()() as session:
        session.connection(execution_options={"isolation_level": "AUTOCOMMIT"}).execute(
            text("ANALYZE")
        )
    memory = peak_mb()
    space, project = spaces[0].id, projects[0].id
    shots, assets = service.ShotFilters, service.AssetFilters

    def call(function, *extra, **kw):
        return lambda db: function(db, actor, *extra, **kw)

    cases = {
        "shots: first page": call(service.list_shots, shots(space)),
        "shots: page 100": call(service.list_shots, shots(space, page=100)),
        "shots: one project": call(service.list_shots, shots(space, project_id=project)),
        "shots: status": call(service.list_shots, shots(space, status="ready")),
        "shots: text in label": call(service.list_shots, shots(space, q="red dress")),
        "shots: text in path": call(service.list_shots, shots(space, q="d7/C")),
        "assets: first page": call(service.list_assets, assets(space)),
        "footage not enrolled": call(service.unenrolled_footage, space, None),
        "claim next job": lambda db: ingest.claim_next(
            db, "bench", max_running=10**6, max_running_per_host=10**6
        ),
        "metrics, one workspace": call(
            metrics.measure, settings, registry, workspace_id=space, days=30
        ),
        "metrics, everything": call(
            metrics.measure, settings, registry, workspace_id=None, days=30
        ),
    }
    for name, function in cases.items():
        times = []
        for _ in range(5):
            with factory() as session:
                begun = time.monotonic()
                function(session)
                times.append((time.monotonic() - begun) * 1000)
                session.rollback()
        times.sort()
        out({"query": name, "median_ms": round(times[2], 1), "max_ms": round(times[-1], 1)})
    out({"peak_memory_mb_before": memory, "peak_memory_mb_after": peak_mb()})


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    one = sub.add_parser("ingest")
    one.add_argument("--clips", required=True)
    one.add_argument("--work", required=True)
    one.add_argument("--copies", type=int, default=6)
    one.add_argument("--workers", default="1")
    one.add_argument("--threads", type=int, default=2)
    one.add_argument("--scratch", help="local SSD folder")
    one.add_argument("--originals", help="root that holds --clips; read in place, never copied")
    one.add_argument("--studio", help="where working copies go (e.g. a test folder on the share)")
    one.add_argument("--output")
    one.add_argument("--baseline")
    two = sub.add_parser("library")
    two.add_argument("--assets", type=int, default=540_000)
    two.add_argument("--workspaces", type=int, default=20)
    args = parser.parse_args()
    require_bench(get_settings())
    (run_ingest if args.mode == "ingest" else run_library)(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
