"""Studio ingest: real ffmpeg, PostgreSQL, isolated folders."""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from affilio.core.enums import (
    MediaVariantKind,
    MembershipRole,
    ScanJobStatus,
    ScanTrigger,
    StudioIdentification,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioMediaType,
    StudioProcessingStatus,
    StudioProductionMode,
    StudioProxyState,
    StudioShotOrigin,
    StudioSourceType,
    WorkspaceType,
)
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media.models import MediaAsset, MediaFileVariant
from affilio.modules.media.probe import FFprobe
from affilio.modules.media.scanner import MediaScanner
from affilio.modules.media.service import enqueue_scan
from affilio.modules.studio import ingest, service, slate, takes
from affilio.modules.studio import schemas as s
from affilio.modules.studio.ingest import StudioIngestor, claim_next, recover_stale
from affilio.modules.studio.models import (
    StudioAsset,
    StudioIngestJob,
    StudioShot,
    StudioTake,
)
from affilio.worker.studio import StudioWorker
from tests.media_helpers import requires_ffmpeg
from tests.studio_helpers import (
    StudioEnv,
    cut_video,
    ffmpeg,
    grey_levels,
    grey_video,
    make_env,
    make_worker,
    slated_video,
)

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
def workspace(db_session: Session, actor: Actor):
    row = service.create_workspace(
        db_session, actor, s.WorkspaceCreate(name="Shop", type=WorkspaceType.INTERNAL)
    )
    db_session.commit()
    return row


def _shoot(session: Session, actor: Actor, workspace, name: str = "Autumn"):
    project = service.create_project(
        session,
        actor,
        s.ProjectCreate(
            workspace_id=workspace.id, name=name, production_mode=StudioProductionMode.MONTAGE
        ),
    )
    shoot = service.create_shoot(
        session, actor, s.ShootCreate(project_id=project.id, name=f"{name} day 1")
    )
    look = service.create_look(
        session,
        actor,
        s.LookCreate(
            shoot_id=shoot.id,
            name="Look 1",
            items=[s.LookItem(sku_label="SKU-A"), s.LookItem(sku_label="SKU-B")],
        ),
    )
    session.commit()
    return project, shoot, look


def _enrol(session: Session, actor: Actor, env: StudioEnv, workspace, *paths: str, **kw):
    results = service.enrol(
        session,
        actor,
        s.EnrolRequest(workspace_id=workspace.id, relative_paths=list(paths), **kw),
        settings=env.settings,
        registry=env.registry,
    )
    session.commit()
    return results


def _worker(env: StudioEnv, factory) -> StudioWorker:
    return make_worker(env, factory)


def _drain(env: StudioEnv, factory) -> int:
    worker, count = _worker(env, factory), 0
    while worker.run_once():
        count += 1
    return count


def _asset(session: Session, asset_id: uuid.UUID) -> StudioAsset:
    session.expire_all()
    return session.get(StudioAsset, asset_id)


def _digest(path: Path) -> tuple[str, int, int]:
    info = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns, info.st_mode


def test_ingest_leaves_the_original_alone_and_fills_everything(
    db_session, actor, workspace, env, factory
) -> None:
    source = cut_video(env.dirs.originals / "day" / "C0001.mp4")
    os.utime(source, (1_760_000_000, 1_760_000_000))
    before = _digest(source)
    tree = sorted(p.name for p in env.dirs.originals.rglob("*"))

    [result] = _enrol(db_session, actor, env, workspace, "day/C0001.mp4", slate_not_required=True)
    assert result.ok and result.queued
    assert _drain(env, factory) == 1

    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert _digest(source) == before
    assert sorted(p.name for p in env.dirs.originals.rglob("*")) == tree
    assert asset.content_hash == before[0]
    assert (asset.fps_num, asset.fps_den, asset.frame_count) == (30, 1, 90)
    assert asset.job.stage == StudioIngestStage.DONE
    assert asset.recorded_at_source == "file_time"
    shots = takes.asset_shots(db_session, asset)
    assert [(x.in_frame, x.out_frame) for x in shots] == [(0, 30), (30, 60), (60, 90)]
    assert [(x.in_seconds, x.out_seconds) for x in shots] == [(0, 1), (1, 2), (2, 3)]
    working = asset.media_asset.variant(MediaVariantKind.WORKING)
    assert working.recipe_key == "studio-wc-v1" and working.height == 180  # not cropped
    files = [p for p in env.studio.rglob("*") if p.is_file()]
    assert [f.name for f in files] == [
        f"studio-wc-v1-{_digest(files[0])[0][:16]}.mp4"
    ]  # complete, no leftovers
    assert {"working_copy_seconds", "fingerprint_seconds", "shots_seconds"} <= set(asset.job.stats)


def test_enrolling_and_ingesting_twice_changes_nothing(
    db_session, actor, workspace, env, factory
) -> None:
    cut_video(env.dirs.originals / "C0001.mp4")
    [first] = _enrol(db_session, actor, env, workspace, "C0001.mp4", slate_not_required=True)
    [queued_again] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    assert queued_again.ok and not queued_again.queued
    assert queued_again.asset_id == first.asset_id
    assert _drain(env, factory) == 1
    [target] = [p for p in env.studio.rglob("*.mp4")]
    stamp = target.stat().st_mtime_ns

    [again] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    assert again.asset_id == first.asset_id and not again.queued
    assert _drain(env, factory) == 0
    assert target.stat().st_mtime_ns == stamp

    def count(model) -> int:
        return db_session.scalar(
            select(func.count())
            .select_from(model)
            .where(model.organization_id == actor.organization_id)
        )

    assert (count(MediaAsset), count(StudioAsset), count(StudioIngestJob), count(StudioShot)) == (
        1, 1, 1, 3,
    )  # fmt: skip

    # An operator's full restart rebuilds the automatic shots once and keeps a manual one.
    asset = _asset(db_session, first.asset_id)
    shot = takes.asset_shots(db_session, asset)[0]
    service.update_shot(db_session, actor, shot.id, s.ShotUpdate(version=1, label="opening"))
    service.retry(db_session, actor, asset.id, settings=env.settings, restart=True)
    db_session.commit()
    assert _drain(env, factory) == 1
    asset = _asset(db_session, first.asset_id)
    shots = takes.asset_shots(db_session, asset)
    assert [(x.in_frame, x.origin.value, x.label) for x in shots] == [
        (0, "manual", "opening"),
        (30, "auto", None),
        (60, "auto", None),
    ]


@pytest.mark.parametrize(
    "stop_after",
    [
        StudioIngestStage.FINGERPRINTED,
        StudioIngestStage.ANALYZED,
        StudioIngestStage.WORKING_COPY,
        StudioIngestStage.SHOTS,
    ],
)
def test_interrupted_ingest_resumes(
    db_session, actor, workspace, env, factory, stop_after, monkeypatch
) -> None:
    """The process dies right after a stage (nothing runs its error handling)."""

    class Died(BaseException):
        pass

    def die(stage: StudioIngestStage) -> None:
        if stage == stop_after:
            raise Died

    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4", slate_not_required=True)
    with factory() as session:
        job = claim_next(session, "dead-worker")
        session.commit()
    with pytest.raises(Died):
        StudioIngestor(
            env.settings, env.registry, factory, worker_id="dead-worker", after_stage=die
        ).run(job.id)

    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.PROCESSING
    assert asset.job.stage == stop_after
    before = {p: p.stat().st_mtime_ns for p in env.studio.rglob("*.mp4")}
    assert _drain(env, factory) == 0  # still leased
    with factory() as session:
        assert len(recover_stale(session, stale_after=timedelta(seconds=-1))) == 1
        session.commit()
    hashed: list[Path] = []
    real = ingest.full_hash
    monkeypatch.setattr(ingest, "full_hash", lambda p, beat: (hashed.append(p), real(p, beat))[1])
    assert _drain(env, factory) == 1
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert hashed == []  # finished stages are not repeated
    assert len(takes.asset_shots(db_session, asset)) == 3
    for path, stamp in before.items():
        assert path.stat().st_mtime_ns == stamp


def test_killed_encode_leaves_no_half_file_and_restarts(
    db_session, actor, workspace, env, factory, monkeypatch
) -> None:
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4", slate_not_required=True)
    stale: list[Path] = []
    real = ingest.video.run_ffmpeg

    def broken(args, **kw):
        if args[-1].endswith(".tmp"):
            Path(args[-1]).write_bytes(b"half")
            stale.append(Path(args[-1]))
            raise ingest.video.FfmpegError("ffmpeg_failed", f"died on {args[-1]}")
        return real(args, **kw)

    monkeypatch.setattr(ingest.video, "run_ffmpeg", broken)
    assert _drain(env, factory) == 1
    asset = _asset(db_session, result.asset_id)
    assert asset.job.status == StudioIngestJobStatus.QUEUED  # retried with a delay
    assert asset.job.error_code == "ffmpeg_failed"
    assert str(env.studio) not in asset.processing_error  # no host paths
    assert asset.media_asset.variant(MediaVariantKind.WORKING) is None
    assert stale and not stale[0].exists()
    monkeypatch.setattr(ingest.video, "run_ffmpeg", real)
    service.retry(db_session, actor, asset.id, settings=env.settings, restart=False)
    asset.job.next_attempt_at = datetime.now(UTC)
    db_session.commit()
    assert _drain(env, factory) == 1
    assert _asset(db_session, asset.id).processing_status == StudioProcessingStatus.READY


def test_lost_lease_never_writes_results(db_session, actor, workspace, env, factory) -> None:
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    with factory() as session:
        job = claim_next(session, "slow")
        session.commit()
    with factory() as session:
        recover_stale(session, stale_after=timedelta(seconds=-1))
        session.commit()
    StudioIngestor(env.settings, env.registry, factory, worker_id="slow").run(job.id)
    asset = _asset(db_session, result.asset_id)
    assert asset.job.status == StudioIngestJobStatus.QUEUED and asset.content_hash is None
    assert list(env.studio.rglob("*.mp4")) == []


def test_unreadable_file_fails_with_the_reason(db_session, actor, workspace, env, factory) -> None:
    good = cut_video(env.dirs.originals / "full.mp4").read_bytes()
    (env.dirs.originals / "cut_off.mp4").write_bytes(good[: len(good) // 2])  # incomplete copy
    [result] = _enrol(db_session, actor, env, workspace, "cut_off.mp4")
    assert result.ok
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.FAILED
    assert asset.job.error_code == "timing_unreadable" and asset.processing_error


def test_file_still_copying_waits_without_using_attempts(
    db_session, actor, workspace, media_dirs, factory
) -> None:
    env = make_env(media_dirs, studio_settle_seconds=3600)
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    _drain(env, factory)
    job = _asset(db_session, result.asset_id).job
    assert (job.status, job.attempt) == (StudioIngestJobStatus.QUEUED, 0)
    assert job.next_attempt_at > datetime.now(UTC)


def test_source_replaced_during_processing_is_never_marked_ready(
    db_session, actor, workspace, env, factory
) -> None:
    source = cut_video(env.dirs.originals / "C0001.mp4")
    other = grey_video(env.dirs.originals.parent / "other.mp4", frames=45).read_bytes()
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4", slate_not_required=True)
    with factory() as session:
        job = claim_next(session, "w")
        session.commit()

    def swap(stage: StudioIngestStage) -> None:
        if stage == StudioIngestStage.SHOTS:
            source.write_bytes(other)

    StudioIngestor(env.settings, env.registry, factory, worker_id="w", after_stage=swap).run(job.id)
    asset = _asset(db_session, result.asset_id)
    assert asset.job.error_code == "source_changed"
    assert asset.processing_status == StudioProcessingStatus.QUEUED
    asset.job.next_attempt_at = datetime.now(UTC)
    db_session.commit()
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert asset.frame_count == 45  # the new file, from the beginning


def test_vfr_source_gets_a_cfr_copy_and_exact_source_frames(
    db_session, actor, workspace, env, factory
) -> None:
    source = grey_video(
        env.dirs.originals / "phone.mov", frames=60, pts_expr="(N+floor(N/5)*2)/30/TB", audio=True
    )
    [result] = _enrol(db_session, actor, env, workspace, "phone.mov", slate_not_required=True)
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
    assert asset.analysis["variable_frame_rate"]
    # What the container displays, as this ffmpeg decodes it. The ffmpeg this test was written
    # with hid the last of the 60 encoded frames behind the edit list (59); 5.1 and 6.1 show
    # all 60. What matters is that Studio counts what the decoder shows, whichever it is.
    shown = len(grey_levels(source))
    assert shown in (59, 60) and asset.analysis["source_frames"] == shown
    fmap = takes.frame_map(asset)
    working = env.registry.resolve_variant(asset.media_asset.variant(MediaVariantKind.WORKING))
    levels = grey_levels(working)
    assert levels == [fmap.source_frame(n) for n in range(asset.frame_count)]
    shot = service.create_shot(
        db_session, actor, s.ShotCreate(studio_asset_id=asset.id, in_frame=10, out_frame=31)
    )
    assert levels[10] == shot.source_in_frame and levels[30] == shot.source_out_frame - 1
    assert asset.media_asset.variant(MediaVariantKind.WORKING).audio_codec == "aac"


# ------------------------------------------------------------------------------ slates


def test_slates_make_takes_of_multi_sku_looks_in_order(
    db_session, actor, workspace, env, factory, tmp_path
) -> None:
    project, shoot, look = _shoot(db_session, actor, workspace)
    with_look, without = slate.encode(shoot.id, look.id), slate.encode(shoot.id, None)
    slated_video(
        env.dirs.originals / "C0002.mp4",
        [(with_look, 1.5), ("", 3), (without, 1.5), ("", 2)],
        tmp_path,
    )
    slated_video(env.dirs.originals / "C0001.mp4", [(with_look, 1.5), ("", 2)], tmp_path)
    results = _enrol(db_session, actor, env, workspace, "C0002.mp4", "C0001.mp4")
    assert _drain(env, factory) == 2
    second, first = (_asset(db_session, r.asset_id) for r in results)
    assert second.processing_status == StudioProcessingStatus.READY, second.review_notes
    assert second.identification == StudioIdentification.QR
    assert (second.project_id, second.shoot_id) == (project.id, shoot.id)
    a, b = takes.asset_takes(db_session, second)
    assert (a.look_id, b.look_id) == (look.id, None)
    assert 45 <= a.in_frame <= 60 and 120 <= a.out_frame <= 135  # footage only, no slate
    assert b.out_frame == second.frame_count
    # No camera clock in these clips: file names order the takes, and it is shown as such.
    [c] = takes.asset_takes(db_session, first)
    assert [(c.take_order, c.order_source), (a.take_order, a.order_source)] == [
        (1, "sequence"),
        (2, "sequence"),
    ]
    shots = takes.asset_shots(db_session, second)
    assert {x.look_id for x in shots if x.take_id == a.id} == {look.id}
    assert all(x.take_id is None for x in shots if x.is_slate)
    assert any(x.is_slate for x in shots)
    # Every footage shot of the clip lies inside a take: no sliver left beside a slate.
    assert all(x.take_id for x in shots if not x.is_slate)
    items, total = service.list_shots(
        db_session, actor, service.ShotFilters(workspace.id, look_id=look.id)
    )
    assert total == len(items) and {x.look_id for x in items} == {look.id}
    assert [i.sku_label for i in look.items] == ["SKU-A", "SKU-B"]


def test_missing_slate_is_corrected_by_hand(db_session, actor, workspace, env, factory) -> None:
    _, shoot, look = _shoot(db_session, actor, workspace)
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.NEEDS_REVIEW
    assert asset.identification == StudioIdentification.UNIDENTIFIED
    assert asset.review_notes == ["No slate was found in this clip"]

    service.identify(
        db_session,
        actor,
        asset.id,
        s.IdentifyRequest(mode="manual", shoot_id=shoot.id, look_id=look.id),
    )
    db_session.commit()
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.READY
    [take] = takes.asset_takes(db_session, asset)
    assert (take.in_frame, take.out_frame, take.look_id) == (0, 90, look.id)
    assert take.identification == StudioIdentification.MANUAL
    assert {x.take_id for x in takes.asset_shots(db_session, asset)} == {take.id}

    # Corrections survive a complete re-ingest.
    service.update_take(
        db_session, actor, take.id, s.TakeUpdate(look_id=None, take_order=7, in_frame=30)
    )
    service.retry(db_session, actor, asset.id, settings=env.settings, restart=True)
    db_session.commit()
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    [take] = takes.asset_takes(db_session, asset)
    assert (take.in_frame, take.look_id, take.take_order, take.order_source) == (
        30, None, 7, "manual",
    )  # fmt: skip
    assert asset.processing_status == StudioProcessingStatus.READY
    assert takes.asset_shots(db_session, asset)[0].take_id is None


def test_slate_of_another_workspace_or_project_is_not_believed(
    db_session, actor, workspace, env, factory, tmp_path
) -> None:
    client = service.create_workspace(
        db_session,
        actor,
        s.WorkspaceCreate(name="Client", type=WorkspaceType.CLIENT, source_prefix="client"),
    )
    _, foreign, foreign_look = _shoot(db_session, actor, client, "Client film")
    _, own, _ = _shoot(db_session, actor, workspace)
    cases = {
        "a.mp4": slate.encode(foreign.id, foreign_look.id),
        "b.mp4": slate.encode(own.id, foreign_look.id),
        "c.mp4": "AFS1:not-a-slate:-",
    }
    for name, payload in cases.items():
        slated_video(env.dirs.originals / name, [(payload, 1.5), ("", 2)], tmp_path)
    results = _enrol(db_session, actor, env, workspace, *cases)
    _drain(env, factory)
    for result in results:
        asset = _asset(db_session, result.asset_id)
        assert asset.processing_status == StudioProcessingStatus.NEEDS_REVIEW
        assert asset.shoot_id is None and takes.asset_takes(db_session, asset) == []
        assert asset.review_notes
    assert (
        db_session.scalar(
            select(func.count()).select_from(StudioTake).where(StudioTake.shoot_id == foreign.id)
        )
        == 0
    )


# ------------------------------------------------------- proxies, imports, existing scans


def _scan(session: Session, organization, env: StudioEnv) -> None:
    job = enqueue_scan(session, organization.id, env.registry, trigger=ScanTrigger.CLI)
    MediaScanner(session, env.registry, env.settings, prober=FFprobe()).run(job)
    job.status = ScanJobStatus.SUCCEEDED
    session.commit()


def test_proxy_workflow_is_untouched_and_proxies_are_verified(
    db_session, organization, actor, workspace, env, factory
) -> None:
    grey_video(env.dirs.originals / "a" / "C1.MP4", frames=30)
    grey_video(env.dirs.originals / "a" / "C2.MP4", frames=30)
    grey_video(env.dirs.originals / "a" / "C3.MP4", frames=30)
    grey_video(env.dirs.proxies / "a" / "C1.mp4", frames=30)
    grey_video(env.dirs.proxies / "a" / "C2.mp4", frames=20)  # does not match
    _scan(db_session, organization, env)
    before = {p: _digest(p) for p in env.dirs.proxies.rglob("*.mp4")}
    rows = db_session.scalars(
        select(MediaFileVariant.relative_path).where(
            MediaFileVariant.kind == MediaVariantKind.PROXY,
            MediaFileVariant.asset.has(MediaAsset.organization_id == organization.id),
        )
    ).all()
    assert sorted(rows) == ["a/C1.mp4", "a/C2.mp4"]  # the scanner still links them
    results = _enrol(db_session, actor, env, workspace, "a/C1.MP4", "a/C2.MP4", "a/C3.MP4")
    _drain(env, factory)
    states = [_asset(db_session, r.asset_id).proxy_state for r in results]
    assert states == [
        StudioProxyState.MATCHED,
        StudioProxyState.MISMATCH,
        StudioProxyState.MISSING,
    ]
    assert {p: _digest(p) for p in env.dirs.proxies.rglob("*.mp4")} == before
    _scan(db_session, organization, env)  # working copies do not confuse a rescan
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.organization_id == organization.id)
        )
        == 3
    )


def test_imported_and_ai_media_with_provenance(
    db_session, organization, actor, workspace, env, factory
) -> None:
    ai = env.dirs.originals / "ai"
    cut_video(ai / "clip.mp4")
    ffmpeg("-f", "lavfi", "-i", "color=red:s=40x60", "-frames:v", "1", str(ai / "still.png"))
    ffmpeg("-f", "lavfi", "-i", "sine=d=2", str(ai / "music.wav"))
    (ai / "notes.txt").write_text("no")
    provenance = s.Provenance(
        tool="Some tool", model="m", version="1", prompt="a red dress", parameters={"seed": 4},
        disclosure="AI generated",
    )  # fmt: skip
    results = _enrol(
        db_session, actor, env, workspace,
        "ai/clip.mp4", "ai/still.png", "ai/music.wav",
        "ai/notes.txt", "../etc/passwd", "ai/none.png",
        source_type=StudioSourceType.AI_GENERATED, provenance=provenance, slate_not_required=True,
    )  # fmt: skip
    assert [r.ok for r in results] == [True, True, True, False, False, False]
    assert all(str(env.dirs.originals) not in (r.error or "") for r in results)
    _drain(env, factory)
    clip, still, music = (_asset(db_session, r.asset_id) for r in results[:3])
    assert [x.media_type for x in (clip, still, music)] == [
        StudioMediaType.VIDEO, StudioMediaType.IMAGE, StudioMediaType.AUDIO,
    ]  # fmt: skip
    for asset in (clip, still, music):
        assert asset.processing_status == StudioProcessingStatus.READY, asset.processing_error
        assert asset.provenance["parameters"] == {"seed": 4}
        assert asset.content_hash
    assert (still.media_asset.width, still.media_asset.height) == (40, 60)
    assert music.media_asset.duration_seconds == 2.0
    # A scan neither loses the imports nor lists them as footage.
    _scan(db_session, organization, env)
    for asset in (still, music):
        assert _asset(db_session, asset.id).media_asset.main_variant().status.value == "present"
    from affilio.modules.media import service as media_service

    assert media_service.media_stats(db_session, organization.id).total == 1


def test_shot_editing(db_session, actor, workspace, env, factory) -> None:
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4", slate_not_required=True)
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    first, second, third = takes.asset_shots(db_session, asset)
    shot = service.update_shot(
        db_session,
        actor,
        first.id,
        s.ShotUpdate(version=1, in_frame=3, out_frame=28, label="Spin", meta={"angle": "wide"}),
    )
    assert (shot.in_frame, shot.source_out_frame, shot.version) == (3, 28, 2)
    assert shot.origin == StudioShotOrigin.MANUAL and shot.out_seconds == pytest.approx(28 / 30)
    with pytest.raises(service.StudioConflictError):
        service.update_shot(db_session, actor, first.id, s.ShotUpdate(version=1, label="x"))
    for bad in ((20, 20), (30, 10), (0, 91)):
        with pytest.raises(service.StudioError):
            service.update_shot(
                db_session,
                actor,
                second.id,
                s.ShotUpdate(version=1, in_frame=bad[0], out_frame=bad[1]),
            )
    left, right = service.split_shot(
        db_session, actor, second.id, s.ShotSplit(version=1, at_frame=40)
    )
    assert (left.out_frame, right.in_frame, right.out_frame) == (40, 40, 60)
    merged = service.merge_shots(
        db_session, actor, right.id, s.ShotMerge(version=1, with_id=left.id, with_version=2)
    )
    assert (merged.in_frame, merged.out_frame) == (30, 60)
    with pytest.raises(service.StudioError):
        service.merge_shots(
            db_session, actor, shot.id, s.ShotMerge(version=2, with_id=third.id, with_version=1)
        )
    items, _ = service.list_shots(
        db_session, actor, service.ShotFilters(workspace.id, q="spin", studio_asset_id=asset.id)
    )
    assert [x.id for x in items] == [shot.id]
    service.delete_shot(db_session, actor, third.id, 1)
    assert len(takes.asset_shots(db_session, asset)) == 2
    assert (env.dirs.originals / "C0001.mp4").exists()


def test_copy_with_the_wrong_number_of_frames_is_refused(
    db_session, actor, workspace, env, factory, monkeypatch
) -> None:
    """The map describes the file or the file is not used."""
    cut_video(env.dirs.originals / "C0001.mp4")
    [result] = _enrol(db_session, actor, env, workspace, "C0001.mp4")
    monkeypatch.setattr(ingest.video, "count_packets", lambda *_: 89)
    _drain(env, factory)
    asset = _asset(db_session, result.asset_id)
    assert asset.processing_status == StudioProcessingStatus.FAILED
    assert asset.job.error_code == "frame_count"
    assert [p for p in env.studio.rglob("*") if p.is_file()] == []
