"""Studio edits (S1.1): request, queue, render, checks, hand-off as a final awaiting review."""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import (
    HandoffStatus,
    IngestSource,
    LineageMethod,
    MediaAssetKind,
    MediaVariantKind,
    MembershipRole,
    StudioEditStage,
    StudioEditStatus,
)
from affilio.db.session import dispose_engine
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import exports, usage
from affilio.modules.media.models import MediaAsset, MediaFinalSource
from affilio.modules.media.probe import FFprobe
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import edits, reup, service
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import (
    StudioArtifact,
    StudioAsset,
    StudioEdit,
    StudioEditRun,
    StudioRecipe,
    StudioTrack,
)
from affilio.modules.studio.recipes import RecipeError, load_recipe, load_track
from affilio.modules.studio.video import FfmpegError
from tests.auth_helpers import sign_in
from tests.engine_helpers import engine_env
from tests.media_helpers import FFMPEG, FFPROBE, build_settings, make_video, requires_ffmpeg

pytestmark = [pytest.mark.database, requires_ffmpeg]

FONT = "DejaVu Sans"
RECIPE = {
    "schema_version": 1,
    "engine": "translate-reel@1",
    "subtitles": {"font": FONT},
}
TRACK = {
    "language": "vi",
    "cues": [
        {"start_ms": 200, "end_ms": 1800, "text": "Xin chào từ AFFILIO"},
        {"start_ms": 2000, "end_ms": 3600, "text": "Phụ đề tiếng Việt đủ dấu"},
    ],
}


def _has_font() -> bool:
    tool = shutil.which("fc-match")
    if tool is None:
        return True  # nothing can be checked, and nothing is
    out = subprocess.run([tool, "-f", "%{family}", FONT], capture_output=True, check=False)  # noqa: S603
    return FONT in out.stdout.decode()


needs_font = pytest.mark.skipif(not _has_font(), reason=f"{FONT} is not installed")


class Crash(BaseException):
    """The worker process dies: nothing is caught, nothing is recorded."""


class World:
    def __init__(self, session: Session, organization, dirs, tmp: Path) -> None:
        self.session, self.organization, self.tmp = session, organization, tmp
        self.sources = tmp / "sources"
        self.studio = tmp / "studio"
        self.scratch = tmp / "scratch"
        for folder in (self.sources, self.studio, self.scratch):
            folder.mkdir()
        self.settings = build_settings(
            dirs,
            media_sources_path=self.sources,
            media_studio_path=self.studio,
            studio_scratch_path=self.scratch,
            studio_nice=0,
            studio_heartbeat_seconds=1,
            media_ffmpeg_path=FFMPEG,
            media_ffprobe_path=FFPROBE,
        )
        self.registry = MediaRootRegistry.from_settings(self.settings)
        self.actor = Actor(organization.id, None, MembershipRole.OWNER)
        self.shop = service.create_workspace(
            session, self.actor, s.WorkspaceCreate(name="Shop", type="internal")
        )
        session.commit()
        self.factory = sessionmaker(session.get_bind(), autoflush=False, expire_on_commit=False)
        self.count = 0

    def source(self, *, seconds: float = 4.0, audio: bool = True, workspace=None) -> StudioAsset:
        workspace = workspace or self.shop
        self.count += 1
        name = f"clip{self.count}.mp4"
        make_video(
            self.sources / str(workspace.id) / name, size="640x360", seconds=seconds, audio=audio
        )
        row, created = reup.register_source(
            self.session,
            self.actor,
            workspace.id,
            s.SourceRegistration(
                relative_path=f"{workspace.id}/{name}",
                source_platform="douyin",
                source_class="third_party",
            ),
            settings=self.settings,
            registry=self.registry,
        )
        self.session.commit()
        assert created
        return row

    def request(self, source: StudioAsset, recipe=None, track=TRACK, **kw):
        made = edits.request(
            self.session,
            self.settings,
            source,
            load_recipe(recipe or RECIPE),
            load_track(track) if track is not None else None,
            **kw,
        )
        self.session.commit()
        return made

    def renderer(self, name: str = "w1", **kw) -> edits.EditRenderer:
        return edits.EditRenderer(
            self.settings, self.registry, self.factory, worker_id=f"{name}/1/x", **kw
        )

    def claim(self, name: str = "w1") -> StudioEdit | None:
        with self.factory() as session:
            edit = edits.claim_next(session, f"{name}/1/x", host=name, max_running=8)
            session.commit()
            return edit

    def run(self, name: str = "w1", **kw) -> StudioEdit:
        claimed = self.claim(name)
        assert claimed is not None
        self.renderer(name, **kw).run(claimed.id)
        return self.fresh(claimed.id)

    def fresh(self, edit_id: uuid.UUID) -> StudioEdit:
        self.session.expire_all()
        return self.session.get(StudioEdit, edit_id)

    def rendered_files(self) -> list[Path]:
        return sorted(p for p in self.studio.rglob("*") if p.is_file())


@pytest.fixture
def world(db_session, organization, media_dirs, tmp_path) -> World:
    return World(db_session, organization, media_dirs, tmp_path)


# ------------------------------------------------------------------------------ request


def test_the_same_request_is_the_same_edit(world: World) -> None:
    source = world.source()
    first, created = world.request(source)
    again, created_again = world.request(source)
    assert created and not created_again and again.id == first.id
    other, created_other = world.request(source, track=None)
    assert created_other and other.id != first.id
    named, _ = world.request(source, request_key="import-123:policy-1")
    same_name, new = world.request(source, track=None, request_key="import-123:policy-1")
    assert not new and same_name.id == named.id  # the key decides, not the content
    count = lambda model: world.session.scalar(select(func.count()).select_from(model))  # noqa: E731
    assert count(StudioRecipe) == 1 and count(StudioTrack) == 1 and count(StudioEdit) == 3
    assert first.status == StudioEditStatus.QUEUED and first.origin.value == "manual"


def test_edits_that_could_never_render_are_refused_before_they_queue(world: World) -> None:
    source = world.source()
    with pytest.raises(RecipeError) as caught:
        world.request(source, recipe={**RECIPE, "trim": {"start_ms": 3500}})
    assert caught.value.code == "trim_outside_source"
    long = {"language": "vi", "cues": [{"start_ms": 0, "end_ms": 2000, "text": "chữ " * 40}]}
    with pytest.raises(RecipeError) as caught:
        world.request(source, track=long)
    assert caught.value.code == "subtitles_do_not_fit"
    with pytest.raises(RecipeError):
        world.request(source, request_key="short")
    assert world.session.scalar(select(func.count()).select_from(StudioEdit)) == 0


# ------------------------------------------------------------------------------- render


@needs_font
def test_a_render_becomes_a_final_awaiting_review_with_its_lineage(world: World) -> None:
    source = world.source()
    edit, _ = world.request(source)
    done = world.run()
    assert done.status == StudioEditStatus.SUCCEEDED, done.error
    assert done.stage == StudioEditStage.REGISTERED and done.progress == 100
    final = world.session.get(MediaAsset, done.final_asset_id)
    assert final.asset_kind == MediaAssetKind.FINAL
    assert final.handoff_status == HandoffStatus.PENDING_REVIEW
    assert final.ingest_source == IngestSource.STUDIO
    assert (final.width, final.height, final.video_codec) == (1080, 1920, "h264")
    assert final.workspace_id is None  # a shop video, in the ordinary library
    variant = final.variant(MediaVariantKind.FINAL)
    path = world.registry.resolve_variant(variant)
    assert path.is_file() and world.rendered_files() == [path]
    assert variant.relative_path == done.stats["relative_path"]
    assert variant.content_hash == done.stats["render_sha256"]
    probe = FFprobe(FFPROBE).probe(path)
    assert (probe.width, probe.height, probe.pixel_format) == (1080, 1920, "yuv420p")
    # The publishing export has nothing to do: the render already has its profile.
    assert exports.readiness_from_db(final, world.settings) == ("final_ready", None)
    # Lineage is recorded by Studio and cannot be taken away; the gates are the usual ones.
    link = world.session.scalars(select(MediaFinalSource)).one()
    assert (link.final_asset_id, link.source_asset_id) == (final.id, source.media_asset_id)
    assert link.method == LineageMethod.RENDER
    # No longer held (owner, 2026-12-16; ADR 0018 amended): a third-party source asks nothing.
    assert usage.problem(world.session, final.id) is None
    locked = usage.lock_final(world.session, final.id)
    usage.set_sources(world.session, locked, [], user_id=None, reason="not wanted")
    world.session.commit()
    assert world.session.scalar(select(func.count()).select_from(MediaFinalSource)) == 1
    # Nothing absolute is stored, the attempt is on record, the worker's folder is gone.
    assert all(not str(arg).startswith(str(world.tmp)) for arg in done.stats["plan"]["args"])
    run = world.session.scalars(select(StudioEditRun)).one()
    assert (run.outcome, run.attempt) == ("succeeded", 1)
    assert world.session.scalars(select(StudioArtifact)).one().content_hash == variant.content_hash
    assert not edits.work_folder(world.settings, edit.id).exists()
    # Asking again changes nothing.
    again, created = world.request(source)
    assert not created and again.id == edit.id and world.claim() is None


@needs_font
def test_a_worker_that_dies_after_rendering_does_not_render_again(
    world: World, monkeypatch
) -> None:
    edit, _ = world.request(world.source())

    def die(stage: StudioEditStage) -> None:
        if stage == StudioEditStage.RENDERED:
            raise Crash

    with pytest.raises(Crash):
        world.run(after_stage=die)
    stuck = world.fresh(edit.id)
    assert stuck.status == StudioEditStatus.RUNNING and stuck.stage == StudioEditStage.RENDERED
    assert world.rendered_files() == []  # nothing is published before it is checked
    with world.factory() as session:  # the process is gone: its slot gives the edit back
        assert [e.id for e in edits.release(session, "w1/1/")] == [edit.id]
        session.commit()

    def never(*_args, **_kwargs):
        raise AssertionError("rendered a second time")

    monkeypatch.setattr(edits, "run_ffmpeg", never)
    done = world.run()
    assert done.status == StudioEditStatus.SUCCEEDED, done.error
    assert done.attempt == 2 and len(world.rendered_files()) == 1
    outcomes = world.session.scalars(select(StudioEditRun.outcome).order_by(StudioEditRun.attempt))
    assert list(outcomes) == ["retried", "succeeded"]
    assert (
        world.session.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.asset_kind == MediaAssetKind.FINAL)
        )
        == 1
    )


def test_only_one_worker_gets_an_edit_and_a_late_one_changes_nothing(world: World) -> None:
    edit, _ = world.request(world.source(), track=None)
    first = world.claim("w1")
    assert first is not None and world.claim("w2") is None
    with world.factory() as session:  # w1 went silent; the lease runs out
        assert edits.recover_stale(session, stale_after=timedelta(seconds=-1))
        session.commit()
    second = world.claim("w2")
    assert second is not None and second.attempt == 2
    world.renderer("w1").run(edit.id)  # the old worker wakes up: it is fenced out
    world.renderer("w1")._fail(
        world.session,
        edits._Fence(edit.id, "w1/1/x", 1),
        edits.EditError("x", "x", retry=False),
    )
    now = world.fresh(edit.id)
    assert (now.status, now.worker_id, now.error_code) == (
        StudioEditStatus.RUNNING,
        "w2/1/x",
        None,
    )


def test_cancel_stops_a_running_render_and_leaves_no_final(world: World, monkeypatch) -> None:
    edit, _ = world.request(world.source(), track=None)
    renderer = world.renderer()

    def slow(args, *, beat, **_kwargs):
        with world.factory() as session:
            edits.cancel(session, session.get(StudioEdit, edit.id))
            session.commit()
        renderer._last_try = 0.0
        beat(40)
        raise AssertionError("the heartbeat did not stop the render")

    monkeypatch.setattr(edits, "run_ffmpeg", slow)
    claimed = world.claim()
    renderer.run(claimed.id)
    done = world.fresh(edit.id)
    assert done.status == StudioEditStatus.CANCELLED and done.error_code == "cancelled"
    assert done.final_asset_id is None and world.rendered_files() == []
    assert not edits.work_folder(world.settings, edit.id).exists()
    assert world.session.scalars(select(StudioEditRun.outcome)).all() == ["cancelled"]
    # Cancelled is not lost: it can be queued again, and a waiting edit is cancelled at once.
    again = edits.retry(world.session, done)
    assert again.status == StudioEditStatus.QUEUED and not again.cancel_requested
    assert edits.cancel(world.session, again).status == StudioEditStatus.CANCELLED
    world.session.commit()
    assert world.claim() is None


def test_ffmpeg_is_killed_when_the_heartbeat_says_stop(world: World) -> None:
    args = [FFMPEG, "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i"]
    args += ["testsrc=size=1920x1080:rate=30:duration=600", "-f", "null", "-"]
    seen: list[int] = []

    def beat(percent: int) -> None:
        seen.append(percent)
        if len(seen) >= 3:
            raise edits.EditCancelled

    started = time.monotonic()
    with pytest.raises(edits.EditCancelled):
        edits.run_ffmpeg(args, settings=world.settings, timeout=120, duration_ms=600_000, beat=beat)
    assert time.monotonic() - started < 10
    with pytest.raises(FfmpegError) as caught:
        edits.run_ffmpeg(
            [FFMPEG, "-nostdin", "-loglevel", "error", "-i", "/nonexistent.mp4", "-f", "null", "-"],
            settings=world.settings,
            timeout=30,
            duration_ms=1000,
            beat=lambda _p: None,
        )
    assert caught.value.code == "ffmpeg_failed"


def test_failures_are_retried_within_limits_and_never_become_finals(
    world: World, monkeypatch
) -> None:
    edit, _ = world.request(world.source(), track=None)

    def broken(*_args, **_kwargs):
        raise FfmpegError("ffmpeg_failed", "boom")

    monkeypatch.setattr(edits, "run_ffmpeg", broken)
    for attempt in (1, 2, 3):
        with world.factory() as session:  # skip the backoff
            session.get(StudioEdit, edit.id).next_attempt_at = None
            session.commit()
        now = world.run()
        assert now.attempt == attempt and now.error_code == "ffmpeg_failed"
    assert now.status == StudioEditStatus.FAILED and now.finished_at is not None
    assert world.claim() is None and world.rendered_files() == []
    outcomes = world.session.scalars(select(StudioEditRun.outcome).order_by(StudioEditRun.attempt))
    assert list(outcomes) == ["retried", "retried", "failed"]
    assert edits.retry(world.session, now).status == StudioEditStatus.QUEUED


def test_a_render_that_fails_its_checks_is_not_handed_over(world: World, monkeypatch) -> None:
    world.request(world.source(), track=None)
    monkeypatch.setattr(edits, "render_problems", lambda *_a, **_k: ["duration 1s, planned 4s"])
    done = world.run()
    assert (done.status, done.error_code) == (StudioEditStatus.FAILED, "check_failed")
    assert "planned 4s" in done.error and done.attempt == 1  # not retried: it would fail again
    assert done.final_asset_id is None and world.rendered_files() == []


def test_a_missing_source_or_font_fails_without_rendering(world: World, monkeypatch) -> None:
    source = world.source()
    world.request(source, recipe={**RECIPE, "subtitles": {"font": "Noto Sans"}})
    monkeypatch.setattr(edits, "font_problem", lambda *_a: "the font 'Noto Sans' is not available")
    done = world.run()
    assert (done.status, done.error_code) == (StudioEditStatus.FAILED, "font_missing")
    other, _ = world.request(source, track=None)
    world.registry.resolve_variant(source.media_asset.variant(MediaVariantKind.ORIGINAL)).unlink()
    gone = world.run()
    assert gone.id == other.id and gone.error_code == "source_missing"
    assert gone.status == StudioEditStatus.FAILED and world.rendered_files() == []


def test_the_checks_tell_a_good_render_from_a_wrong_one(world: World, tmp_path) -> None:
    from affilio.modules.studio import render

    source = world.source(audio=False)
    path = world.registry.resolve_variant(source.media_asset.variant(MediaVariantKind.ORIGINAL))
    probe = FFprobe(FFPROBE).probe(path)
    plan = render.plan(
        load_recipe(RECIPE),
        render.SourceInfo(640, 360, 4000, True),
        settings=world.settings,
        source_path=path,
        target_path=tmp_path / "x.mp4",
    )
    problems = edits.render_problems(world.settings, plan, probe, path, timeout=60)
    text = " | ".join(problems)
    assert "not portrait" in text and "not the profile's" in text and "sound is missing" in text


# ---------------------------------------------------------------------------------- API


@pytest.fixture
def api(monkeypatch, media_dirs, organization, db_session, world) -> Iterator[TestClient]:
    engine_env(monkeypatch, media_dirs, organization)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(world.sources))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(world.studio))
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield client
    dispose_engine()
    get_settings.cache_clear()


def test_api_requests_lists_cancels_and_retries(api: TestClient, world: World) -> None:
    source = world.source()
    body = {"source_id": str(source.id), "recipe": RECIPE, "subtitles": TRACK}
    made = api.post("/api/v1/studio/edits", json=body)
    assert made.status_code == 201, made.text
    edit = made.json()
    assert edit["status"] == "queued" and edit["has_subtitles"] and len(edit["recipe_id"]) == 64
    again = api.post("/api/v1/studio/edits", json=body)
    assert again.status_code == 200 and again.json()["id"] == edit["id"]
    listed = api.get("/api/v1/studio/edits", params={"workspace_id": str(world.shop.id)})
    assert [row["id"] for row in listed.json()] == [edit["id"]]
    assert api.get(f"/api/v1/studio/edits/{edit['id']}").json()["stage"] == "queued"
    cancelled = api.post(f"/api/v1/studio/edits/{edit['id']}/cancel")
    assert cancelled.json()["status"] == "cancelled"
    assert api.post(f"/api/v1/studio/edits/{edit['id']}/retry").json()["status"] == "queued"
    # Refusals name their reasons; nothing free-form gets through.
    bad = api.post(
        "/api/v1/studio/edits",
        json={**body, "recipe": {**RECIPE, "ffmpeg_args": ["-vf", "delogo"]}},
    )
    assert bad.status_code == 422 and "ffmpeg_args" in bad.text
    assert api.post("/api/v1/studio/edits", json={**body, "extra": 1}).status_code == 422
    missing = api.post("/api/v1/studio/edits", json={**body, "source_id": str(uuid.uuid4())})
    assert missing.status_code == 404
    assert api.get(f"/api/v1/studio/edits/{uuid.uuid4()}").status_code == 404


# ------------------------------------------------------------------------------- worker


@needs_font
def test_the_studio_worker_renders_edits_when_no_footage_waits(world: World) -> None:
    from affilio.worker.studio import StudioWorker

    edit, _ = world.request(world.source())
    settings = world.settings.model_copy(
        update={
            "studio_host_name": f"test-{uuid.uuid4().hex[:8]}",
            "studio_settle_seconds": 0,
            "studio_min_free_bytes": 0,
            "studio_max_load_per_cpu": 1000.0,
            "studio_min_available_memory_mb": 0,
            "studio_yield_to_exports": False,
        }
    )
    worker = StudioWorker(settings, registry=world.registry, session_factory=world.factory)
    try:
        ran = 0
        while worker.run_once():  # the source's own ingest job first, then the edit
            ran += 1
        assert ran >= 1, worker.waiting
    finally:
        worker.close()
    # A dedicated machine's restricted account has no rights on edits: it leaves them alone.
    other, _ = world.request(world.source(seconds=5.0), track=None)
    dedicated = StudioWorker(
        settings.model_copy(update={"studio_dedicated": True, "studio_host_name": "pc-test"}),
        registry=world.registry,
        session_factory=world.factory,
    )
    assert not dedicated.renders_edits
    done = world.fresh(edit.id)
    assert done.status == StudioEditStatus.SUCCEEDED, (done.error, worker.waiting)
    assert world.fresh(other.id).status == StudioEditStatus.QUEUED
    assert done.final_asset_id is not None and done.worker_host == settings.studio_host_name


# ------------------------------------------------------- another machine (ADR 0022)

PC = Path(__file__).resolve().parents[3] / "infrastructure" / "docker" / "studio-worker"


@pytest.fixture
def restricted(schema, test_database_url):
    """The PC worker's own database account, made from the shipped SQL."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import ProgrammingError

    from affilio.core.config import Settings
    from affilio.db.session import connect_args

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
    engine = create_engine(
        schema.url.set(username=role, password="test-only"),
        connect_args=connect_args(Settings(app_env="test")),
    )
    yield engine
    engine.dispose()
    with schema.begin() as connection:
        connection.execute(text(f"DROP OWNED BY {role}"))
        connection.execute(text(f"DROP ROLE {role}"))


def _key(world: World, *scopes: str) -> str:
    from affilio.modules.identity import service as identity_service

    _, secret = identity_service.create_api_key(
        world.session,
        world.organization,
        name=f"k{uuid.uuid4().hex[:6]}",
        scopes=list(scopes),
        created_by=None,
    )
    world.session.commit()
    return secret


@needs_font
def test_another_machine_renders_and_the_server_registers(
    api: TestClient, world: World, restricted
) -> None:
    source = world.source()
    edit, _ = world.request(source)
    factory = sessionmaker(bind=restricted, autoflush=False, expire_on_commit=False)
    with TestClient(create_app(), raise_server_exceptions=False) as server:  # no cookie: the key
        registrar = edits.ApiRegistrar(
            "", _key(world, "studio:register"), server.post, world.settings.api_v1_prefix
        )
        # With its own account the machine cannot make a final, whatever its code tries.
        own = edits.EditRenderer(world.settings, world.registry, factory, worker_id="pc/1/x")
        with factory() as session:
            claimed = edits.claim_next(session, "pc/1/x", host="pc", max_running=8)
            session.commit()
        own.run(claimed.id)  # the database refuses; nothing is recorded, the lease stays
        assert world.fresh(edit.id).status == StudioEditStatus.RUNNING
        assert (
            world.session.scalar(
                select(func.count())
                .select_from(MediaAsset)
                .where(MediaAsset.asset_kind == MediaAssetKind.FINAL)
            )
            == 0
        )
        # Through the server it works; the render made before is used again.
        with world.factory() as session:
            edits.release(session, "pc/1/")
            session.commit()
        with factory() as session:
            claimed = edits.claim_next(session, "pc/1/x", host="pc", max_running=8)
            session.commit()
        edits.EditRenderer(
            world.settings, world.registry, factory, worker_id="pc/1/x", registrar=registrar
        ).run(claimed.id)
        done = world.fresh(edit.id)
        assert done.status == StudioEditStatus.SUCCEEDED, done.error
        final = world.session.get(MediaAsset, done.final_asset_id)
        assert final.handoff_status == HandoffStatus.PENDING_REVIEW
        assert final.ingest_source == IngestSource.STUDIO
        assert world.session.scalars(select(MediaFinalSource.method)).all() == [
            LineageMethod.RENDER
        ]
        # Saying it again changes nothing.
        url = f"/api/v1/studio/edits/{edit.id}/render"
        body = {
            "relative_path": done.stats["relative_path"],
            "sha256": done.stats["render_sha256"],
            "worker_id": "pc/1/x",
            "attempt": done.attempt,
        }
        headers = {"Authorization": f"Bearer {_key(world, 'studio:register')}"}
        assert server.post(url, json=body, headers=headers).status_code == 200
        assert world.session.scalar(select(func.count()).select_from(MediaFinalSource)) == 1
        # The key reaches this route and nothing else; other keys do not reach it.
        assert server.get("/api/v1/studio/edits", headers=headers).status_code == 403
        assert (
            server.post(f"/api/v1/studio/edits/{edit.id}/cancel", headers=headers).status_code
            == 403
        )
        other = {"Authorization": f"Bearer {_key(world, 'products:ingest')}"}
        assert server.post(url, json=body, headers=other).status_code == 403
        assert server.post(url, json=body).status_code == 401


def test_the_server_believes_the_file_not_the_caller(api: TestClient, world: World) -> None:
    """Every way of naming something else than this edit's checked render is refused."""
    source = world.source()
    edit, _ = world.request(source, track=None)
    seen: dict = {}

    def keep(edit_id, relative_path, digest, worker_id, attempt):
        seen.update(
            relative_path=relative_path, sha256=digest, worker_id=worker_id, attempt=attempt
        )
        raise edits.EditError("held", "held for the test", retry=False)

    claimed = world.claim()
    world.renderer(registrar=keep).run(claimed.id)
    with world.factory() as session:  # as if still rendering, checked and published
        row = session.get(StudioEdit, edit.id)
        row.status, row.finished_at = StudioEditStatus.RUNNING, None
        session.commit()
    url = f"/api/v1/studio/edits/{edit.id}/render"

    def refused(expect: str, **change) -> None:
        answer = api.post(url, json={**seen, **change})
        assert answer.status_code == 409, answer.text
        assert answer.json()["error"]["details"]["code"] == expect

    refused("not_your_edit", worker_id="someone/1/else")
    refused("not_your_edit", attempt=seen["attempt"] + 1)
    refused("path_refused", sha256="0" * 64)
    refused("path_refused", relative_path="renders/aa/../../../sources/x.mp4")
    path = world.studio / seen["relative_path"]
    original = path.read_bytes()
    path.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    refused("file_differs")
    path.unlink()
    refused("file_missing")
    assert api.post(url.replace(str(edit.id), str(uuid.uuid4())), json=seen).status_code == 404
    assert (
        world.session.scalar(
            select(func.count())
            .select_from(MediaAsset)
            .where(MediaAsset.asset_kind == MediaAssetKind.FINAL)
        )
        == 0
    )
    path.write_bytes(original)
    assert api.post(url, json=seen).status_code == 200  # the real file, the real claim
    assert world.fresh(edit.id).status == StudioEditStatus.SUCCEEDED


@needs_font
def test_a_studio_final_plays_in_the_browser_like_any_other(api: TestClient, world: World) -> None:
    """The Vietnamese tab plays the result from the ordinary stream route (S1.2 UI)."""
    world.request(world.source())
    done = world.run()
    assert done.status == StudioEditStatus.SUCCEEDED, done.error
    url = f"/api/v1/media/assets/{done.final_asset_id}/stream"
    whole = api.get(url)
    assert whole.status_code == 200 and whole.headers["content-type"].startswith("video/mp4")
    assert len(whole.content) == done.stats["render_bytes"]
    part = api.get(url, headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100
    page = api.get(f"/api/v1/media/assets/{done.final_asset_id}")
    assert page.status_code == 200 and page.json()["handoff_status"] == "pending_review"


def test_a_machine_with_sources_and_the_studio_folder_may_work(media_dirs, tmp_path) -> None:
    """The PC that only localizes and renders mounts no footage (found at its first --check)."""
    from affilio.modules.studio import storage
    from affilio.modules.studio.storage import Mount

    sources, studio = tmp_path / "sources", tmp_path / "studio"
    for folder in (sources, studio):
        folder.mkdir()
    (studio / storage.MARKER).touch()

    def problem(**change):
        values = {
            "media_originals_path": None,
            "media_proxies_path": None,
            "media_sources_path": sources,
            "media_studio_path": studio,
            **change,
        }
        settings = build_settings(media_dirs, **values)
        mounts = [
            Mount(str(sources), "cifs", read_only=True),
            Mount(str(studio), "cifs", read_only=False),
        ]
        return storage.problem(settings, MediaRootRegistry.from_settings(settings), mounts=mounts)

    assert problem() is None
    assert problem(studio_dedicated=True) is None
    assert problem(media_sources_path=None) == "roots_not_configured"  # nothing to read
    assert problem(media_studio_path=None) == "roots_not_configured"  # nowhere to write
    assert problem(media_originals_path=media_dirs.originals, media_sources_path=None) is None
    (studio / storage.MARKER).unlink()
    assert problem(studio_dedicated=True) == "studio_marker_missing"


@needs_font
def test_a_video_longer_than_a_reel_is_still_a_final(world: World) -> None:
    """Owner, 2026-12-10: a long video is localized and kept; it is the publishing checks that
    say it cannot be a Reel. A render that is too short is still refused."""
    world.settings = world.settings.model_copy(update={"reels_max_duration_seconds": 3.0})
    edit, _ = world.request(world.source())  # four seconds
    done = world.run()
    assert done.status == StudioEditStatus.SUCCEEDED, done.error
    final = world.session.get(MediaAsset, done.final_asset_id)
    assert final.handoff_status == HandoffStatus.PENDING_REVIEW and final.duration_seconds > 3.0
    state, detail = exports.readiness_from_db(final, world.settings)
    assert state == "needs_export" and "outside the accepted range" in detail  # not a Reel
    world.settings = world.settings.model_copy(
        update={"reels_max_duration_seconds": 90.0, "reels_min_duration_seconds": 10.0}
    )
    world.request(world.source(seconds=5.0), track=None)
    short = world.run()
    assert (short.status, short.error_code) == (StudioEditStatus.FAILED, "check_failed")
    assert edit.id != short.id
