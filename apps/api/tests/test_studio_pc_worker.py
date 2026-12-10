"""The dedicated machine: transfers, interruptions, identity, and what its account may do."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from datetime import datetime as real_datetime
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy import Engine, create_engine, func, select, text, update
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlalchemy.orm import Session, sessionmaker

from affilio.core.config import Settings
from affilio.core.enums import (
    MembershipRole,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioProcessingStatus,
    WorkspaceType,
)
from affilio.db.session import connect_args
from affilio.modules.identity.workspaces import Actor
from affilio.modules.studio import ingest, service, storage, workers
from affilio.modules.studio import schemas as s
from affilio.modules.studio.ingest import claim_next, recover_stale
from affilio.modules.studio.models import (
    StudioAsset,
    StudioIngestJob,
    StudioIngestRun,
    StudioShot,
    StudioWorkerSlot,
)
from affilio.modules.studio.storage import Mount, Scratch, TransferError
from tests.media_helpers import requires_ffmpeg
from tests.studio_helpers import StudioEnv, cut_video, make_env, make_worker

REPO = Path(__file__).resolve().parents[3]
PC = REPO / "infrastructure" / "docker" / "studio-worker"
NAS_COMPOSE = REPO / "infrastructure" / "docker" / "synology" / "docker-compose.yml"
pytestmark = [pytest.mark.database, requires_ffmpeg]


@pytest.fixture
def env(media_dirs) -> StudioEnv:
    return make_env(media_dirs)


@pytest.fixture
def scratch(tmp_path) -> Path:
    path = tmp_path / "scratch"
    path.mkdir()
    return path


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


@pytest.fixture
def clip(db_session, actor, workspace, env) -> uuid.UUID:
    cut_video(env.dirs.originals / "a.mp4")
    [result] = service.enrol(
        db_session,
        actor,
        s.EnrolRequest(
            workspace_id=workspace.id, relative_paths=["a.mp4"], slate_not_required=True
        ),
        settings=env.settings,
        registry=env.registry,
    )
    db_session.commit()
    assert result.ok
    return result.asset_id


def _asset(session: Session, asset_id) -> StudioAsset:
    session.expire_all()
    return session.get(StudioAsset, asset_id)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _files(path: Path) -> list[str]:
    return sorted(p.name for p in path.rglob("*") if p.is_file())


def noop() -> None:
    pass


def _identity(path: Path) -> dict:
    return ingest.StudioIngestor._identity(path)


# ------------------------------------------------------------------------------ mounts


def _mounts(originals="cifs", proxies="cifs", studio="cifs", ro=True) -> dict:
    return {"originals": (originals, ro), "proxies": (proxies, ro), "studio": (studio, False)}


def test_dropped_or_unsafe_mounts_are_noticed(env, media_dirs) -> None:
    strict = env.settings.model_copy(update={"studio_dedicated": True})

    def verdict(**kw) -> str | None:
        paths = {
            "originals": media_dirs.originals,
            "proxies": media_dirs.proxies,
            "studio": env.studio,
        }
        mounts = [Mount("/", "ext4", False)] + [
            Mount(os.path.realpath(paths[k]), fs, ro)
            for k, (fs, ro) in _mounts(**kw).items()
            if fs is not None
        ]
        return storage.problem(strict, env.registry, mounts=mounts)

    assert verdict() == "studio_marker_missing"
    (env.studio / storage.MARKER).touch()
    assert verdict() is None and verdict(originals="nfs4") is None
    # The share dropped: only the empty local folder is left.
    assert verdict(originals=None) == "originals_not_mounted"
    assert verdict(studio=None) == "studio_not_mounted"
    assert verdict(proxies="ext4") == "proxies_not_mounted"
    # Originals must be mounted read-only: the operating system guards them, not only our code.
    assert verdict(ro=False) == "originals_mounted_writable"
    assert storage.problem(env.settings, env.registry) is None  # the NAS itself: no such rules


def test_mountinfo_is_parsed() -> None:
    lines = [
        "36 35 98:0 / / rw,noatime - ext4 /dev/root rw",
        r"90 36 0:50 / /mnt/a\040b rw,relatime shared:1 - cifs //nas/x ro,vers=3.1.1",
        "91 36 0:51 / /mnt/ro ro,relatime - nfs4 nas:/x rw",
        "garbage",
    ]
    mounts = storage.parse_mountinfo(lines)
    assert mounts[1:] == [Mount("/mnt/a b", "cifs", True), Mount("/mnt/ro", "nfs4", True)]
    assert storage.mount_of(Path("/mnt/a b/c"), mounts) == mounts[1]
    assert storage.mount_of(Path("/mnt/a bc"), mounts) == mounts[0]


def test_scratch_must_be_local_and_roomy(env, scratch) -> None:
    dedicated = env.settings.model_copy(update={"studio_dedicated": True})
    assert storage.scratch_problem(dedicated) == "scratch_not_configured"
    ready = dedicated.model_copy(update={"studio_scratch_path": scratch})
    assert storage.scratch_problem(ready) is None
    remote = [Mount(os.path.realpath(scratch), "cifs", False)]
    assert storage.scratch_problem(ready, mounts=remote) == "scratch_is_remote"
    full = ready.model_copy(update={"studio_min_free_bytes": 10**18})
    assert storage.scratch_problem(full) == "scratch_full"


# --------------------------------------------------------------------------- transfers


def test_input_is_verified_reused_and_never_trusted_when_damaged(
    tmp_path, scratch, monkeypatch
) -> None:
    source = tmp_path / "C1.MP4"
    source.write_bytes(os.urandom(3_000_000))
    digest, job = _digest(source), uuid.uuid4()
    folder = Scratch(scratch, job)
    local, got, copied = folder.fetch(source, _identity(source), None, noop)
    assert (got, copied) == (digest, True) and _digest(local) == digest
    assert folder.fetch(source, _identity(source), digest, noop)[2] is False  # complete: reused
    # Damaged on the local disk: fetched again.
    local.write_bytes(local.read_bytes()[:-1] + b"x")
    assert folder.fetch(source, _identity(source), digest, noop)[2] is True
    # A crash in the middle of a copy leaves a part file, which is never taken for the input.
    local.unlink()
    (folder.folder / "input.mp4.part").write_bytes(b"half")
    assert folder.fetch(source, _identity(source), digest, noop)[2] is True
    assert _digest(local) == digest
    with pytest.raises(TransferError, match="checksum"):
        folder.fetch(source, _identity(source), "0" * 64, noop)
    # Bytes damaged on the way.
    real = storage._copy

    def damage(src, dst, beat):
        result = real(src, dst, beat)
        with dst.open("r+b") as handle:
            handle.write(b"!!")
        return result

    other = Scratch(scratch, uuid.uuid4())
    monkeypatch.setattr(storage, "_copy", damage)
    with pytest.raises(TransferError, match="checksum"):
        other.fetch(source, _identity(source), digest, noop)
    assert "input.mp4" not in _files(other.folder)
    monkeypatch.setattr(shutil, "disk_usage", lambda _: shutil._ntuple_diskusage(1, 1, 10))
    with pytest.raises(TransferError, match="space"):
        Scratch(scratch, uuid.uuid4()).fetch(source, _identity(source), digest, noop)


def test_publishing_is_all_or_nothing(tmp_path, monkeypatch) -> None:
    local, share = tmp_path / "out.mp4", tmp_path / "share"
    local.write_bytes(os.urandom(2_000_000))
    digest = _digest(local)
    target = share / "working" / f"x-{digest[:16]}.mp4"

    def run(still_ours=noop, beat=noop) -> None:
        storage.publish(local, target, digest, token="t", still_ours=still_ours, beat=beat)

    class LostError(Exception):
        pass

    def lost() -> None:
        raise LostError

    with pytest.raises(LostError):
        run(still_ours=lost)  # the lease went to another worker while copying
    assert _files(share) == []
    with pytest.raises(LostError):
        run(beat=lost)  # interrupted while copying
    assert _files(share) == []
    real = storage._copy

    def damage(src, dst, beat):
        result = real(src, dst, beat)
        with dst.open("r+b") as handle:
            handle.write(b"!!")
        return result

    monkeypatch.setattr(storage, "_copy", damage)
    with pytest.raises(TransferError, match="checksum"):
        run()
    assert _files(share) == []
    monkeypatch.setattr(storage, "_copy", real)
    run()
    assert _files(share) == [target.name] and _digest(target) == digest
    monkeypatch.setattr(storage, "_copy", lambda *_: pytest.fail("copied again"))
    run()  # the same result again: nothing to do


def test_whole_job_on_local_scratch(db_session, env, factory, clip, scratch) -> None:
    source = env.dirs.originals / "a.mp4"
    before = (_digest(source), source.stat().st_mtime_ns)
    source.chmod(0o444)
    env.dirs.originals.chmod(0o555)  # nothing can be created or changed beside the originals
    try:
        worker = make_worker(env, factory, studio_scratch_path=scratch)
        assert worker.run_once()
    finally:
        env.dirs.originals.chmod(0o755)
    asset = _asset(db_session, clip)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert (_digest(source), source.stat().st_mtime_ns) == before
    assert asset.content_hash == before[0]
    [name] = _files(env.studio)
    published = next(env.studio.rglob("*.mp4"))
    assert name == f"studio-wc-v1-{_digest(published)[:16]}.mp4"
    assert not any(p.name.startswith("studio-job-") for p in scratch.iterdir())
    run = db_session.scalar(
        select(StudioIngestRun).where(StudioIngestRun.studio_asset_id == asset.id)
    )
    assert {
        "transfer_in_seconds",
        "transfer_in_bytes",
        "publish_seconds",
        "working_copy_seconds",
        "cpu_seconds",
        "peak_rss_mb",
        "disk_read_mb",
        "disk_write_mb",
    } <= set(run.stats)
    assert run.stats["cpu_seconds"] > 0 and run.stats["peak_rss_mb"] > 10
    assert run.stats["transfer_in_bytes"] == source.stat().st_size
    assert run.wait_seconds >= 0
    worker.close()


# ----------------------------------------------------------------------- interruptions


class Died(BaseException):
    pass


@pytest.mark.parametrize("stop", [StudioIngestStage.FINGERPRINTED, StudioIngestStage.WORKING_COPY])
def test_restart_after_a_crash_continues_at_once_without_copying_again(
    db_session, env, factory, clip, scratch, monkeypatch, stop
) -> None:
    worker = make_worker(env, factory, host="pc-1", studio_scratch_path=scratch)

    def die(stage: StudioIngestStage) -> None:
        if stage == stop:
            raise Died

    worker.ingestor.after_stage = die
    with pytest.raises(Died):
        worker.run_once()
    assert _asset(db_session, clip).job.status == StudioIngestJobStatus.RUNNING
    with pytest.raises(workers.RegistrationRefused):
        make_worker(env, factory, host="pc-1", studio_scratch_path=scratch).register()
    worker._lock.close()  # the process is gone: the system released its lock

    copies = []
    real = storage._copy
    monkeypatch.setattr(
        storage, "_copy", lambda src, *a: (copies.append(src.name), real(src, *a))[1]
    )
    again = make_worker(env, factory, host="pc-1", studio_scratch_path=scratch)
    assert again.run_once()  # no waiting for the lease to run out
    asset = _asset(db_session, clip)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert "a.mp4" not in copies  # the verified local input was used again
    assert len(_files(env.studio)) == 1
    again.close()


def test_storage_outage_uses_no_attempt_and_the_job_resumes(
    db_session, env, factory, clip, scratch, monkeypatch
) -> None:
    worker = make_worker(env, factory, studio_scratch_path=scratch)
    away = {"now": None}
    real = storage.problem
    monkeypatch.setattr(storage, "problem", lambda *a, **k: away["now"] or real(*a, **k))

    def drop(stage: StudioIngestStage) -> None:
        if stage == StudioIngestStage.ANALYZED:
            away["now"] = "studio_not_mounted"
            raise OSError(112, "Host is down")

    worker.ingestor.after_stage = drop
    assert worker.run_once()
    job = _asset(db_session, clip).job
    assert (job.status, job.attempt) == (StudioIngestJobStatus.QUEUED, 0)
    assert job.error_code == "storage_unavailable"
    assert not worker.run_once() and worker.waiting == "studio_not_mounted"  # nothing is claimed
    away["now"] = None
    worker.ingestor.after_stage = None
    db_session.execute(
        update(StudioIngestJob)
        .where(StudioIngestJob.id == job.id)
        .values(next_attempt_at=func.now())
    )
    db_session.commit()
    assert worker.run_once()
    assert _asset(db_session, clip).processing_status == StudioProcessingStatus.READY
    worker.close()


def test_the_same_error_with_healthy_storage_counts(
    db_session, env, factory, clip, scratch
) -> None:
    worker = make_worker(env, factory, studio_scratch_path=scratch)

    def fail(stage: StudioIngestStage) -> None:
        raise OSError(5, "Input/output error")

    worker.ingestor.after_stage = fail
    assert worker.run_once()
    job = _asset(db_session, clip).job
    assert (job.status, job.attempt) == (StudioIngestJobStatus.QUEUED, 1)
    worker.close()


def _flaky(factory, broken: dict):
    def open_session():
        if broken["on"]:
            raise OperationalError("SELECT 1", {}, Exception("server closed the connection"))
        return factory()

    return open_session


def test_a_short_database_interruption_does_not_cost_the_encode(
    db_session, env, factory, clip, scratch, monkeypatch
) -> None:
    broken, missed = {"on": False}, []
    worker = make_worker(env, factory, studio_scratch_path=scratch, studio_heartbeat_seconds=0)
    worker.ingestor.session_factory = _flaky(factory, broken)
    real = ingest.video.run_ffmpeg

    def during(args, *, beat, **kw):
        broken["on"] = True
        beat()
        missed.append(1)
        broken["on"] = False
        return real(args, beat=beat, **kw)

    monkeypatch.setattr(ingest.video, "run_ffmpeg", during)
    assert worker.run_once() and missed
    assert _asset(db_session, clip).processing_status == StudioProcessingStatus.READY
    worker.close()


def test_nothing_is_published_without_a_confirmed_lease(
    db_session, env, factory, clip, scratch, monkeypatch
) -> None:
    broken = {"on": False}
    worker = make_worker(env, factory, studio_scratch_path=scratch)
    worker.ingestor.session_factory = _flaky(factory, broken)
    real = ingest.video.run_ffmpeg

    def during(args, **kw):
        result = real(args, **kw)
        broken["on"] = True  # gone before publishing, and stays away
        return result

    monkeypatch.setattr(ingest.video, "run_ffmpeg", during)
    assert worker.run_once()
    assert _files(env.studio) == []
    job = _asset(db_session, clip).job
    assert (job.status, job.stage) == (StudioIngestJobStatus.RUNNING, StudioIngestStage.ANALYZED)
    broken["on"] = False
    monkeypatch.setattr(ingest.video, "run_ffmpeg", real)
    assert worker.run_once()  # the same process takes its interrupted job up again
    assert _asset(db_session, clip).processing_status == StudioProcessingStatus.READY
    worker.close()


def test_a_worker_that_lost_its_lease_changes_nothing(
    db_session, env, factory, clip, scratch, tmp_path, monkeypatch
) -> None:
    slow = make_worker(env, factory, host="slow", studio_scratch_path=scratch)
    fast = make_worker(env, factory, host="fast", studio_scratch_path=tmp_path / "other")
    real = ingest.video.run_ffmpeg
    stage: list[str] = []

    def during(args, **kw):
        result = real(args, **kw)
        if not stage:  # while `slow` encodes, its lease runs out and `fast` does the whole job
            stage.append("taken")
            with factory() as session:
                assert len(recover_stale(session, stale_after=timedelta(seconds=-1))) == 1
                session.commit()
            assert fast.run_once()
        return result

    monkeypatch.setattr(ingest.video, "run_ffmpeg", during)
    assert slow.run_once()
    asset = _asset(db_session, clip)
    assert asset.processing_status == StudioProcessingStatus.READY
    assert asset.job.worker_host == "fast"
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(StudioShot)
            .where(StudioShot.studio_asset_id == asset.id)
        )
        == 3
    )
    assert len(_files(env.studio)) == 1
    slow.close()
    fast.close()


def test_leases_ignore_the_machine_s_own_clock(db_session, env, factory, clip, monkeypatch) -> None:
    class Ahead(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + timedelta(days=2)

    with factory() as session:
        assert claim_next(session, "nas/1/x", host="nas") is not None
        session.commit()
    monkeypatch.setattr(ingest, "datetime", Ahead)
    with factory() as session:
        assert recover_stale(session, stale_after=timedelta(minutes=15)) == []
        # … and a claim on the wrong clock would not be due "in the past" or "in the future".
        assert claim_next(session, "pc/1/x", host="pc", max_running=9) is None


def test_scratch_of_finished_jobs_is_swept_and_nothing_else(
    db_session, env, factory, clip, scratch
) -> None:
    job_id = _asset(db_session, clip).job.id
    kept = Scratch(scratch, job_id).folder
    gone = Scratch(scratch, uuid.uuid4()).folder
    (scratch / "my-notes").mkdir()
    worker = make_worker(env, factory, studio_scratch_path=scratch)
    worker.register()
    assert kept.is_dir() and (scratch / "my-notes").is_dir() and not gone.exists()
    worker.close()


# ---------------------------------------------------------------------------- identity


def test_one_name_is_one_machine(env, factory, tmp_path) -> None:
    name = f"pc-{uuid.uuid4().hex[:6]}"
    first = make_worker(env, factory, host=name, studio_scratch_path=tmp_path / "a")
    first.register()
    clone = make_worker(env, factory, host=name, studio_scratch_path=tmp_path / "b")
    with pytest.raises(workers.RegistrationRefused, match="Another machine"):
        clone.register()
    second_slot = make_worker(env, factory, host=name, studio_scratch_path=tmp_path / "a")
    second_slot.slot = 2
    second_slot.register()  # same machine, another process
    second_slot.close()
    first.close()
    clone.register()  # the name is free again
    clone.close()
    assert clone.worker_id.startswith(f"{name}/1/")


def test_names_are_validated(env) -> None:
    for name in ("", "x" * 80, "-a"):
        settings = env.settings.model_copy(
            update={"studio_host_name": name, "studio_dedicated": True}
        )
        if name == "x" * 80:
            assert len(workers.machine_id(settings)) <= 63
            continue
        with pytest.raises(workers.RegistrationRefused):
            workers.machine_id(settings)


def test_admin_lets_a_new_machine_in_and_can_drain_it(
    db_session, env, factory, clip, scratch, monkeypatch
) -> None:
    monkeypatch.setattr(storage, "problem", lambda *a, **k: None)
    worker = make_worker(env, factory, studio_scratch_path=scratch, studio_dedicated=True)
    machine = workers.machine_id(worker.settings)
    assert not worker.run_once() and worker.waiting == "not_enabled"
    workers.configure(db_session, machine, enabled=True, max_running=0, set_max=True)
    db_session.commit()
    assert not worker.run_once() and worker.waiting is None  # allowed in, but zero jobs at once
    workers.configure(db_session, machine, enabled=None, max_running=1, set_max=True)
    db_session.commit()
    assert worker.run_once()
    worker.close()
    # A restart does not forget the decision.
    workers.configure(db_session, machine, enabled=False, max_running=None, set_max=False)
    db_session.commit()
    again = make_worker(
        env, factory, host=machine, studio_scratch_path=scratch, studio_dedicated=True
    )
    assert not again.run_once() and again.waiting == "not_enabled"
    row = db_session.scalar(
        select(StudioWorkerSlot)
        .where(StudioWorkerSlot.machine_id == machine)
        .execution_options(populate_existing=True)
    )
    assert row.limits["threads"] == 2 and row.capabilities["cpus"] >= 1
    assert row.resources["scratch_free_bytes"] > 0 and row.state == "idle"
    again.close()


# ---------------------------------------------------------------------------- security


@pytest.fixture
def restricted(schema: Engine, test_database_url) -> Engine:
    """The worker's own database account, made from the shipped SQL."""
    role = f"studio_worker_{uuid.uuid4().hex[:8]}"
    sql = (PC / "worker-role.sql").read_text().replace("affilio_studio_worker", role)
    sql = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    with schema.begin() as connection:
        try:
            for statement in filter(str.strip, sql.split(";")):
                connection.execute(text(statement))
        except ProgrammingError as exc:  # pragma: no cover - environment dependent
            pytest.skip(f"cannot create roles here: {exc.__class__.__name__}")
        connection.execute(text(f"ALTER ROLE {role} PASSWORD 'test-only'"))
    url = schema.url.set(username=role, password="test-only")
    engine = create_engine(url, connect_args=connect_args(Settings(app_env="test")))
    yield engine
    engine.dispose()
    with schema.begin() as connection:
        connection.execute(text(f"DROP OWNED BY {role}"))
        connection.execute(text(f"DROP ROLE {role}"))


def test_restricted_account_runs_a_whole_job(
    db_session, env, clip, scratch, restricted, monkeypatch
) -> None:
    monkeypatch.setattr(storage, "problem", lambda *a, **k: None)
    factory = sessionmaker(bind=restricted, autoflush=False, expire_on_commit=False)
    worker = make_worker(env, factory, studio_scratch_path=scratch, studio_dedicated=True)
    assert not worker.run_once()
    workers.configure(
        db_session,
        workers.machine_id(worker.settings),
        enabled=True,
        max_running=None,
        set_max=False,
    )
    db_session.commit()
    assert worker.run_once()
    asset = _asset(db_session, clip)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert len(_files(env.studio)) == 1
    worker.close()


def test_restricted_account_reaches_nothing_else(restricted, schema, clip) -> None:
    def denied(sql: str) -> None:
        with restricted.connect() as connection, pytest.raises(ProgrammingError) as caught:
            connection.execute(text(sql))
        assert "permission denied" in str(caught.value)

    allowed = {
        "media_roots",
        "media_assets",
        "media_file_variants",
        "studio_shoots",
        "studio_looks",
        "studio_assets",
        "studio_ingest_jobs",
        "studio_ingest_runs",
        "studio_takes",
        "studio_shots",
        "studio_workers",
        # S1.1: what to render and its own place in the queue (ADR 0022).
        "studio_edits",
        "studio_recipes",
        "studio_tracks",
        # S1.2: localization requests, what their stages made, and the calls on record.
        "studio_localizations",
        "studio_provider_calls",
        "studio_artifacts",
    }
    with schema.connect() as connection:
        tables = set(
            connection.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
        )
    assert {"users", "account_credentials", "user_sessions", "publication_jobs"} <= tables
    for table in sorted(tables - allowed):
        denied(f"SELECT 1 FROM {table} LIMIT 1")  # noqa: S608 - catalogue names
    denied("UPDATE studio_workers SET enabled = true")
    denied("UPDATE studio_workers SET max_running = 99")
    denied("UPDATE media_assets SET workspace_id = NULL")
    denied("UPDATE media_assets SET handoff_status = 'approved'")
    denied("UPDATE media_assets SET source_class = 'owned'")
    denied("UPDATE media_assets SET asset_kind = 'footage'")
    denied("DELETE FROM media_final_sources")
    denied("INSERT INTO media_usage_confirmations DEFAULT VALUES")
    denied("UPDATE studio_assets SET source_platform = NULL")
    denied("UPDATE studio_assets SET workspace_id = workspace_id")
    denied("INSERT INTO studio_ingest_jobs DEFAULT VALUES")
    denied("DELETE FROM media_assets")
    denied("DELETE FROM media_file_variants")
    denied("DELETE FROM studio_assets")
    # Edits: the machine renders; it cannot hand itself a final or undo a cancellation.
    denied("INSERT INTO media_assets (id) VALUES (gen_random_uuid())")
    denied("INSERT INTO media_final_sources DEFAULT VALUES")
    denied("UPDATE studio_edits SET final_asset_id = NULL")
    denied("UPDATE studio_edits SET cancel_requested = false")
    denied("UPDATE studio_edits SET source_asset_id = source_asset_id")
    denied("UPDATE studio_recipes SET body = '{}'")
    denied("DELETE FROM studio_edit_runs")
    denied("CREATE TABLE x (i int)")


def test_worker_machines_are_admin_business(env, organization, db_session, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.db.session import dispose_engine
    from tests.auth_helpers import sign_in

    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.EDITOR)
        assert client.get("/api/v1/studio/workers").status_code == 403
        body = {"enabled": True}
        assert client.patch("/api/v1/studio/workers/pc", json=body).status_code == 403
        client.cookies.clear()
        assert client.get("/api/v1/studio/workers").status_code == 401
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        rows = client.get("/api/v1/studio/workers")
        assert rows.status_code == 200 and "install_id" not in rows.text
        assert client.patch("/api/v1/studio/workers/nope", json=body).status_code == 404
    dispose_engine()
    get_settings.cache_clear()


def test_deployment_files_expose_nothing() -> None:
    nas = yaml.safe_load(NAS_COMPOSE.read_text())
    # Nothing of the NAS project listens on the network except the web port. PostgreSQL and
    # the api publish one port each on the NAS's own loopback, for the PC's SSH tunnel (ADR 0022).
    for name, config in nas["services"].items():
        for port in config.get("ports", []):
            if name != "web":
                assert str(port).startswith("127.0.0.1:"), (name, port)
    assert nas["services"]["postgres"]["ports"] == [
        "127.0.0.1:${AFFILIO_PG_LOOPBACK_PORT:-15432}:5432"
    ]
    assert nas["services"]["api"]["ports"] == ["127.0.0.1:${AFFILIO_API_LOOPBACK_PORT:-18000}:8000"]
    # The Studio folder is read-only wherever AFFILIO mounts it.
    for name in ("api", "worker", "publisher", "exporter"):
        studio = [v for v in nas["services"][name]["volumes"] if v.get("target") == "/data/studio"]
        assert len(studio) == 1 and studio[0]["read_only"] is True, name
    assert not any("redis" in name for name in nas["services"])  # AFFILIO has none
    pc = yaml.safe_load((PC / "docker-compose.yml").read_text())
    [worker] = pc["services"].values()
    assert "ports" not in worker and worker["read_only"] and worker["cap_drop"] == ["ALL"]
    volumes = {v["target"]: v for v in worker["volumes"]}
    assert volumes["/media/originals"]["read_only"] and volumes["/media/proxies"]["read_only"]
    assert "/media/finals" not in volumes
    # No Meta, AI or encryption secret belongs on the worker machine.
    names = {
        *worker["environment"],
        *(line.split("=")[0] for line in (PC / ".env.example").read_text().splitlines()),
    }
    # The one credential it does hold is the key that may only ask the server to register a
    # render (ADR 0022, scope `studio:register`); its value is never in these files.
    names.discard("STUDIO_API_KEY")
    assert not [n for n in names if any(w in n for w in ("META_", "SECRET", "TOKEN", "API_KEY"))]
    assert "STUDIO_API_KEY=\n" in (PC / ".env.example").read_text() + "\n"
    assert worker["environment"]["STUDIO_API_KEY"] == "${STUDIO_API_KEY:-}"


def test_network_database_settings() -> None:
    plain = connect_args(Settings(app_env="test", database_tcp_user_timeout_ms=0))
    assert set(plain) == {"connect_timeout"}
    remote = connect_args(Settings(app_env="test", database_tcp_user_timeout_ms=30_000))
    assert remote["tcp_user_timeout"] == 30_000 and remote["keepalives"] == 1
    assert issubclass(OperationalError, DBAPIError)


def test_empty_path_settings_mean_off_not_the_current_folder(monkeypatch) -> None:
    monkeypatch.setenv("MEDIA_STUDIO_PATH", "")
    monkeypatch.setenv("STUDIO_SCRATCH_PATH", " ")
    settings = Settings(app_env="test")
    assert settings.media_studio_path is None and settings.studio_scratch_path is None
