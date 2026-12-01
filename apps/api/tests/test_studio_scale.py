"""Studio under load: fair and bounded queue, several machines, measurements, bounded lists."""

from __future__ import annotations

import os
import shutil
import threading
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, func, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from affilio.core.enums import (
    MembershipRole,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioProcessingStatus,
    StudioProductionMode,
    WorkspaceType,
)
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.studio import ingest, metrics, scheduling, service
from affilio.modules.studio import schemas as s
from affilio.modules.studio.ingest import StudioIngestor, claim_next, recover_stale
from affilio.modules.studio.models import (
    StudioAsset,
    StudioIngestJob,
    StudioIngestRun,
    StudioShot,
)
from affilio.worker.studio import StudioWorker
from tests.media_helpers import MediaDirs, requires_ffmpeg
from tests.studio_helpers import StudioEnv, cut_video, make_env

pytestmark = [pytest.mark.database, requires_ffmpeg]


@pytest.fixture
def env(media_dirs) -> StudioEnv:
    return make_env(media_dirs)


@pytest.fixture
def factory(schema: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=schema, autoflush=False, expire_on_commit=False)


@pytest.fixture
def actor(organization) -> Actor:
    return Actor(organization.id, None, MembershipRole.OWNER)


@pytest.fixture
def workspace(db_session, actor):
    row = service.create_workspace(
        db_session, actor, s.WorkspaceCreate(name="Shop", type=WorkspaceType.INTERNAL)
    )
    db_session.commit()
    return row


def _project(session, actor, workspace, name):
    return service.create_project(
        session,
        actor,
        s.ProjectCreate(
            workspace_id=workspace.id, name=name, production_mode=StudioProductionMode.MONTAGE
        ),
    )


def _clips(env: StudioEnv, *names: str) -> None:
    first = env.dirs.originals.parent / "clip.mp4"
    if not first.exists():
        cut_video(first)
    for name in names:
        target = env.dirs.originals / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(first, target)


def _enrol(session, actor, env, workspace, *paths, project=None):
    results = service.enrol(
        session,
        actor,
        s.EnrolRequest(
            workspace_id=workspace.id,
            project_id=project.id if project else None,
            relative_paths=list(paths),
            slate_not_required=True,
        ),
        settings=env.settings,
        registry=env.registry,
    )
    session.commit()
    assert all(r.ok for r in results), results
    return results


def test_projects_take_turns(db_session, actor, workspace, env, factory) -> None:
    big = _project(db_session, actor, workspace, "Big delivery")
    small = _project(db_session, actor, workspace, "Small client")
    _clips(env, *[f"big{i}.mp4" for i in range(5)], "small0.mp4", "small1.mp4")
    _enrol(db_session, actor, env, workspace, *[f"big{i}.mp4" for i in range(5)], project=big)
    _enrol(db_session, actor, env, workspace, "small0.mp4", "small1.mp4", project=small)
    order = []
    for _ in range(7):
        with factory() as session:
            job = claim_next(session, "w", max_running=100, max_running_per_host=100)
            order.append("small" if job.lane_id == small.id else "big")
            session.commit()
    # The small project does not wait behind the five clips queued before it.
    assert order[:4] in (["big", "small"] * 2, ["small", "big"] * 2)
    assert order.count("big") == 5 and order.count("small") == 2


def test_concurrent_claims_never_exceed_the_limits(
    db_session, actor, workspace, env, factory
) -> None:
    names = [f"c{i}.mp4" for i in range(8)]
    _clips(env, *names)
    _enrol(db_session, actor, env, workspace, *names)
    claimed: list[tuple[str, object]] = []
    lock, start = threading.Lock(), threading.Barrier(12)

    def worker(index: int) -> None:
        host = f"host{index % 2}"
        start.wait()
        with factory() as session:
            job = claim_next(session, f"w{index}", host=host, max_running=5, max_running_per_host=3)
            session.commit()
            if job is not None:
                with lock:
                    claimed.append((host, job.id))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(claimed) == len({job for _, job in claimed}) == 5
    assert all(sum(h == host for h, _ in claimed) <= 3 for host in ("host0", "host1"))


def test_two_machines_share_one_queue(db_session, actor, workspace, media_dirs, env, factory):
    """Different processes, host names and settings; the same database and storage."""
    names = [f"m{i}.mp4" for i in range(6)]
    _clips(env, *names)
    results = _enrol(db_session, actor, env, workspace, *names)
    workers = [
        StudioWorker(
            make_env(
                media_dirs, studio_host_name=host, studio_max_running=2, studio_heartbeat_seconds=1
            ).settings,
            registry=env.registry,
            session_factory=factory,
            worker_id=f"{host}:1",
        )
        for host in ("nas", "workstation")
    ]

    def drain(worker: StudioWorker) -> None:
        while worker.run_once():
            pass

    threads = [threading.Thread(target=drain, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    db_session.expire_all()
    for result in results:
        asset = db_session.get(StudioAsset, result.asset_id)
        assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(StudioShot)
                .where(StudioShot.studio_asset_id == asset.id)
            )
            == 3
        )
    runs = db_session.scalars(
        select(StudioIngestRun).where(StudioIngestRun.organization_id == actor.organization_id)
    ).all()
    assert len(runs) == 6 and {r.outcome for r in runs} == {"succeeded"}
    assert {r.worker_host for r in runs} == {"nas", "workstation"}


def test_another_machine_resumes_with_its_own_mounts_and_clock_rounding(
    db_session, actor, workspace, env, factory, tmp_path, monkeypatch
) -> None:
    class Died(BaseException):
        pass

    def die(stage: StudioIngestStage) -> None:
        if stage == StudioIngestStage.WORKING_COPY:
            raise Died

    _clips(env, "a.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "a.mp4")
    with factory() as session:
        job = claim_next(session, "nas")
        session.commit()
    with pytest.raises(Died):
        StudioIngestor(env.settings, env.registry, factory, worker_id="nas", after_stage=die).run(
            job.id
        )
    with factory() as session:
        recover_stale(session, stale_after=timedelta(seconds=-1))
        session.commit()

    # The same storage as a workstation sees it: other paths, whole-second file times.
    other = tmp_path / "mnt"
    shutil.copytree(env.dirs.originals, other / "originals")
    shutil.copytree(env.studio, other / "studio")
    for path in (other / "originals").rglob("*.mp4"):
        stamp = int(path.stat().st_mtime)
        os.utime(path, (stamp, stamp))
    dirs = MediaDirs(
        other / "originals",
        env.dirs.proxies,
        env.dirs.thumbnails,
        env.dirs.exports,
        env.dirs.finals,
    )
    remote = make_env(dirs)
    monkeypatch.setattr(ingest, "full_hash", lambda _: pytest.fail("the file was hashed again"))
    monkeypatch.setattr(
        ingest.video, "working_copy_args", lambda *_: pytest.fail("the copy was made again")
    )
    worker = StudioWorker(
        remote.settings, registry=remote.registry, session_factory=factory, worker_id="ws"
    )
    assert worker.run_once()
    db_session.expire_all()
    asset = db_session.get(StudioAsset, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    outcomes = db_session.scalars(
        select(StudioIngestRun.outcome)
        .where(StudioIngestRun.studio_asset_id == asset.id)
        .order_by(StudioIngestRun.finished_at)
    ).all()
    assert outcomes == ["retried", "succeeded"]


def test_worker_waits_while_the_machine_is_busy(
    db_session, actor, workspace, media_dirs, factory, monkeypatch
) -> None:
    env = make_env(media_dirs, studio_max_load_per_cpu=0.5, studio_min_available_memory_mb=500)
    _clips(env, "a.mp4")
    _enrol(db_session, actor, env, workspace, "a.mp4")
    worker = StudioWorker(
        env.settings, registry=env.registry, session_factory=factory, worker_id="w"
    )
    monkeypatch.setattr(scheduling, "load_per_cpu", lambda: 0.9)
    monkeypatch.setattr(scheduling, "available_memory_mb", lambda: 4000)
    assert not worker.run_once() and worker.waiting == "machine_busy"
    monkeypatch.setattr(scheduling, "load_per_cpu", lambda: 0.1)
    monkeypatch.setattr(scheduling, "available_memory_mb", lambda: 100)
    assert not worker.run_once() and worker.waiting == "low_memory"
    monkeypatch.setattr(scheduling, "available_memory_mb", lambda: 4000)
    monkeypatch.setattr(scheduling.exports, "any_running", lambda _: True)
    env.settings.studio_yield_to_exports = True
    assert not worker.run_once() and worker.waiting == "export_running"
    job = db_session.scalar(
        select(StudioIngestJob).where(StudioIngestJob.organization_id == actor.organization_id)
    )
    assert (job.status, job.attempt) == (StudioIngestJobStatus.QUEUED, 0)  # nothing was used up
    env.settings.studio_yield_to_exports = False  # e.g. on a dedicated machine
    assert worker.run_once() and worker.waiting is None


def test_measurements(db_session, actor, workspace, env, factory, organization) -> None:
    client = service.create_workspace(
        db_session,
        actor,
        s.WorkspaceCreate(name="Client", type=WorkspaceType.CLIENT, source_prefix="client"),
    )
    _clips(env, "a.mp4", "b.mp4", "client/c.mp4")
    (env.dirs.originals / "broken.mp4").write_bytes(b"not a video at all")
    _enrol(db_session, actor, env, workspace, "a.mp4", "b.mp4", "broken.mp4")
    _enrol(db_session, actor, env, client, "client/c.mp4")
    for job in db_session.scalars(
        select(StudioIngestJob).where(StudioIngestJob.organization_id == organization.id)
    ):
        past = datetime.now(UTC) - timedelta(seconds=120)
        job.queued_at = job.next_attempt_at = past
    db_session.commit()
    worker = StudioWorker(
        env.settings, registry=env.registry, session_factory=factory, worker_id="w"
    )
    assert worker.run_once()

    def measure(who: Actor = actor, workspace_id=None) -> s.MetricsResponse:
        return metrics.measure(
            db_session, who, env.settings, env.registry, workspace_id=workspace_id, days=1
        )

    before = measure()
    assert before.queued == 3 and before.oldest_queued_seconds >= 119
    while worker.run_once():
        pass
    result = measure()
    assert (result.succeeded, result.failed, result.queued, result.running) == (3, 1, 0, 0)
    assert result.media_seconds == pytest.approx(9.0)
    assert [(f.code, f.count) for f in result.failures] == [("timing_unreadable", 1)]
    assert result.wait_seconds.median >= 119
    assert result.run_seconds.maximum > 0 and result.work_per_media_second.average > 0
    assert result.storage.files == 4 and result.storage.working_bytes == result.working_bytes > 0
    assert result.storage.free_bytes > 0
    assert measure(workspace_id=client.id).succeeded == 1
    # Figures of a client are not part of what ungranted staff can see.
    assert measure(Actor(organization.id, None, MembershipRole.EDITOR)).succeeded == 2


def test_folder_enrolment_is_batched_and_repeatable(
    db_session, actor, workspace, env, monkeypatch
) -> None:
    from affilio.core.enums import ScanJobStatus, ScanTrigger
    from affilio.modules.media.scanner import MediaScanner
    from affilio.modules.media.service import enqueue_scan
    from tests.media_helpers import FakeProber

    service.create_workspace(
        db_session,
        actor,
        s.WorkspaceCreate(name="Client", type=WorkspaceType.CLIENT, source_prefix="day/client"),
    )
    _clips(env, *[f"day/c{i}.mp4" for i in range(5)], "other/x.mp4", "day/client/secret.mp4")
    job = enqueue_scan(db_session, actor.organization_id, env.registry, trigger=ScanTrigger.CLI)
    MediaScanner(db_session, env.registry, env.settings, prober=FakeProber()).run(job)
    job.status = ScanJobStatus.SUCCEEDED
    db_session.commit()
    monkeypatch.setattr(service, "FOLDER_BATCH", 2)
    # Enrolment reads no media: that is the workers' job.
    monkeypatch.setattr(ingest, "quick_fingerprint", lambda *_: pytest.fail("file was read"))
    added = []
    for _ in range(4):
        result = service.enrol_folder(
            db_session,
            actor,
            s.EnrolFolderRequest(workspace_id=workspace.id, folder="day"),
            settings=env.settings,
            registry=env.registry,
        )
        db_session.commit()
        added.append((result.added, result.remaining))
    assert added == [(2, True), (2, True), (1, False), (0, False)]
    paths = [
        a.media_asset.main_variant().relative_path
        for a in service.list_assets(db_session, actor, service.AssetFilters(workspace.id))[0]
    ]
    assert sorted(paths) == [f"day/c{i}.mp4" for i in range(5)]


def test_lists_are_bounded_and_light(db_session, actor, workspace, env, factory) -> None:
    for index in range(5):
        _project(db_session, actor, workspace, f"P{index}")
    _clips(env, "a.mp4")
    _enrol(db_session, actor, env, workspace, "a.mp4")
    StudioWorker(
        env.settings, registry=env.registry, session_factory=factory, worker_id="w"
    ).run_once()
    pages = [
        service.list_projects(db_session, actor, workspace.id, page=p, page_size=2)
        for p in (1, 2, 3)
    ]
    assert [len(p) for p in pages] == [2, 2, 1]
    assert len({p.id for page in pages for p in page}) == 5
    with factory() as fresh:
        [asset], _ = service.list_assets(fresh, actor, service.AssetFilters(workspace.id))
        assert "frame_map" in inspect(asset).unloaded  # never read for a list
    shots, total = service.list_shots(
        db_session, actor, service.ShotFilters(workspace.id, page_size=2)
    )
    assert (len(shots), total) == (2, 3)


def test_workspace_scoping_is_one_rule(db_session, actor, workspace) -> None:
    viewer = Actor(actor.organization_id, None, MembershipRole.VIEWER)
    assert [w.id for w in workspaces.list_workspaces(db_session, viewer)] == [workspace.id]
