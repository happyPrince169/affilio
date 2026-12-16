"""Edits: a source, a recipe and its words, rendered once and handed over (S1.1, ADR 0020).

`studio_edits` is the record and the queue. A worker claims an edit, renders it on its own
disk, checks the result, publishes it to the Studio root under a name made of its content, and
registers it as a final awaiting review in the same commit that ends the job. Every write to
the job is fenced: a worker that lost its lease changes nothing.

Stages resume: a render that survived a crash on the worker's disk is used again.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, selectinload

from affilio.core.config import Settings
from affilio.core.enums import (
    CategoryFacet,
    MediaAssetKind,
    MediaVariantKind,
    StudioArtifactKind,
    StudioEditOrigin,
    StudioEditStage,
    StudioEditStatus,
    StudioMediaType,
    StudioTrackKind,
)
from affilio.core.redaction import Redactor
from affilio.modules.media import classification, usage
from affilio.modules.media import ingest as media_ingest
from affilio.modules.media.errors import InvalidMediaPathError, MediaRootNotConfiguredError
from affilio.modules.media.export_profile import has_audio, profile_problems
from affilio.modules.media.models import MediaAsset, MediaFileVariant
from affilio.modules.media.probe import FFprobe, ProbeError, ProbeResult
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.media.service import scan_retry_backoff
from affilio.modules.studio import render, storage, subtitles
from affilio.modules.studio.models import (
    StudioArtifact,
    StudioAsset,
    StudioEdit,
    StudioEditRun,
    StudioLocalization,
    StudioRecipe,
    StudioTrack,
)
from affilio.modules.studio.recipes import (
    Recipe,
    RecipeError,
    SubtitleTrack,
    canonical_json,
    load_recipe,
    load_track,
    recipe_id,
)
from affilio.modules.studio.video import FfmpegError
from affilio.modules.studio.workers import db_now
from affilio.modules.taxonomy import service as taxonomy_service

log = structlog.get_logger("affilio.studio.edits")

STAGES = list(StudioEditStage)
ACTIVE = (StudioEditStatus.QUEUED, StudioEditStatus.RUNNING)
_CLAIM_LOCK = 0x5D11  # serializes claims of edits; ingest has its own (0x5D10)
_OUT_TIME = re.compile(rb"out_time_(?:us|ms)=(\d+)")
_BLACK = re.compile(rb"black_duration:([0-9.]+)")
DURATION_TOLERANCE_SECONDS = 0.5
Beat = Callable[[], None]


class EditError(Exception):
    def __init__(self, code: str, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


class EditAborted(Exception):  # noqa: N818 - control flow
    """The edit was recovered or claimed by another worker."""


class EditCancelled(Exception):  # noqa: N818 - control flow
    """Someone asked for this edit to stop."""


# ------------------------------------------------------------------------------ request


def track_hash(track: SubtitleTrack) -> str:
    return hashlib.sha256(canonical_json(track).encode("utf-8")).hexdigest()


def default_request_key(
    source: StudioAsset,
    recipe: Recipe,
    track: SubtitleTrack | None,
    voice: StudioArtifact | None = None,
) -> str:
    """The same source, recipe, words and voice are the same edit."""
    parts = f"{source.id}:{recipe_id(recipe)}:{track_hash(track) if track else '-'}"
    if voice is not None:
        parts += f":{voice.content_hash}"
    return hashlib.sha256(parts.encode()).hexdigest()


def wants_voice(recipe: Recipe) -> bool:
    voice = getattr(recipe.audio, "voice", None)
    return voice is not None and voice.mode == "track"


def source_info(asset: MediaAsset) -> render.SourceInfo:
    """What the registry already knows about the source: enough to refuse an edit that could
    never render, before it is queued. The worker probes the file itself again."""
    probe = ProbeResult(
        duration_seconds=asset.duration_seconds,
        width=asset.width,
        height=asset.height,
        rotation=asset.rotation,
    )
    info = render.SourceInfo.from_probe(probe)
    return render.SourceInfo(info.width, info.height, info.duration_ms, bool(asset.audio_codec))


def validate(
    settings: Settings,
    source: StudioAsset,
    recipe: Recipe,
    track: SubtitleTrack | None,
    voice: StudioArtifact | None = None,
) -> None:
    """Raise `RecipeError` for an edit that cannot be rendered. Nothing is read from disk."""
    media = source.media_asset
    if source.media_type != StudioMediaType.VIDEO or media.asset_kind != MediaAssetKind.SOURCE:
        raise RecipeError("source_refused", "Edits are made from Reup source videos")
    if track is not None and recipe.subtitles.enabled:
        subtitles.build_ass(track, recipe.subtitles, recipe.profile)
    render.plan(
        recipe,
        source_info(media),
        settings=settings,
        source_path=Path("/source.mp4"),
        target_path=Path("/target.mp4"),
        subtitles_path=Path("/subtitles.ass") if track is not None else None,
        track=track,
        voice_path=Path("/voice.wav") if voice is not None else None,
    )
    if (voice is not None) != wants_voice(recipe):
        raise RecipeError("voice_mismatch", "A voice track goes with a recipe that asks for one")
    if voice is not None and (
        voice.kind != StudioArtifactKind.VOICE_TRACK or voice.workspace_id != source.workspace_id
    ):
        raise RecipeError("voice_refused", "That is not a voice track of this workspace")


def _get_or_create(session: Session, model, where: tuple, make: Callable[[], Any]):
    """One row per unique key, also when two requests arrive together."""
    row = session.scalar(select(model).where(*where))
    if row is not None:
        return row, False
    try:
        with session.begin_nested():
            row = make()
            session.add(row)
            session.flush()
        return row, True
    except IntegrityError:
        return session.scalars(select(model).where(*where)).one(), False


def request(
    session: Session,
    settings: Settings,
    source: StudioAsset,
    recipe: Recipe,
    track: SubtitleTrack | None = None,
    *,
    origin: StudioEditOrigin = StudioEditOrigin.MANUAL,
    request_key: str | None = None,
    user_id: uuid.UUID | None = None,
    voice: StudioArtifact | None = None,
) -> tuple[StudioEdit, bool]:
    """Ask for a render. Returns (edit, created). The same `request_key` returns the edit that
    exists, whatever its state: asking again never renders again. Needs no signed-in user, so a
    worker can call it (S1.2). Flushes, never commits."""
    validate(settings, source, recipe, track, voice)
    key = request_key or default_request_key(source, recipe, track, voice)
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise RecipeError("request_key_invalid", "The request key is 8-128 plain characters")
    organization_id = source.organization_id
    existing = session.scalar(
        select(StudioEdit).where(
            StudioEdit.organization_id == organization_id, StudioEdit.request_key == key
        )
    )
    if existing is not None:
        return existing, False
    rid = recipe_id(recipe)
    recipe_row, _ = _get_or_create(
        session,
        StudioRecipe,
        (StudioRecipe.organization_id == organization_id, StudioRecipe.recipe_id == rid),
        lambda: StudioRecipe(
            organization_id=organization_id,
            recipe_id=rid,
            schema_version=recipe.schema_version,
            engine=recipe.engine,
            body=recipe.model_dump(mode="json"),
        ),
    )
    track_row = None
    if track is not None:
        digest = track_hash(track)
        track_row, _ = _get_or_create(
            session,
            StudioTrack,
            (
                StudioTrack.workspace_id == source.workspace_id,
                StudioTrack.kind == StudioTrackKind.SUBTITLE,
                StudioTrack.content_hash == digest,
            ),
            lambda: StudioTrack(
                organization_id=organization_id,
                workspace_id=source.workspace_id,
                kind=StudioTrackKind.SUBTITLE,
                language=track.language,
                content_hash=digest,
                body=track.model_dump(mode="json"),
            ),
        )
    now = db_now(session)
    return _get_or_create(
        session,
        StudioEdit,
        (StudioEdit.organization_id == organization_id, StudioEdit.request_key == key),
        lambda: StudioEdit(
            organization_id=organization_id,
            workspace_id=source.workspace_id,
            source_asset_id=source.id,
            recipe_row_id=recipe_row.id,
            subtitle_track_id=track_row.id if track_row is not None else None,
            voice_artifact_id=voice.id if voice is not None else None,
            origin=origin,
            request_key=key,
            requested_by_user_id=user_id,
            max_attempts=settings.studio_edit_max_attempts,
            queued_at=now,
            next_attempt_at=now,
        ),
    )


def cancel(session: Session, edit: StudioEdit) -> StudioEdit:
    """Stop an edit. Waiting: at once. Running: the worker stops ffmpeg at its next heartbeat.
    Finished edits are left as they are."""
    row = session.scalars(
        select(StudioEdit).where(StudioEdit.id == edit.id).with_for_update()
    ).one()
    if row.status == StudioEditStatus.QUEUED:
        row.status = StudioEditStatus.CANCELLED
        row.finished_at = db_now(session)
        row.next_attempt_at = None
    elif row.status == StudioEditStatus.RUNNING:
        row.cancel_requested = True
    session.flush()
    return row


def retry(session: Session, edit: StudioEdit) -> StudioEdit:
    """Queue a failed or cancelled edit again. It continues after its last finished stage."""
    row = session.scalars(
        select(StudioEdit).where(StudioEdit.id == edit.id).with_for_update()
    ).one()
    if row.status in (StudioEditStatus.FAILED, StudioEditStatus.CANCELLED):
        now = db_now(session)
        row.status = StudioEditStatus.QUEUED
        row.attempt = 0
        row.cancel_requested = False
        row.queued_at = row.next_attempt_at = now
        row.finished_at = None
        row.error = row.error_code = None
        session.flush()
    return row


# -------------------------------------------------------------------------------- queue


def claim_next(
    session: Session,
    worker_id: str,
    *,
    host: str = "",
    max_running: int = 1,
    max_running_per_host: int = 1,
) -> StudioEdit | None:
    """Claim the edit that has waited longest, within the limits."""
    session.execute(select(func.pg_advisory_xact_lock(_CLAIM_LOCK)))
    running = session.execute(
        select(func.count(), func.count().filter(StudioEdit.worker_host == host)).where(
            StudioEdit.status == StudioEditStatus.RUNNING
        )
    ).one()
    if running[0] >= max_running or running[1] >= max_running_per_host:
        return None
    now = db_now(session)
    edit = session.scalar(
        select(StudioEdit)
        .where(
            StudioEdit.status == StudioEditStatus.QUEUED,
            or_(StudioEdit.next_attempt_at.is_(None), StudioEdit.next_attempt_at <= now),
        )
        .order_by(StudioEdit.queued_at, StudioEdit.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if edit is None:
        return None
    edit.status = StudioEditStatus.RUNNING
    edit.attempt += 1
    edit.started_at = edit.heartbeat_at = now
    edit.worker_id, edit.worker_host = worker_id, host
    edit.error = edit.error_code = None
    session.flush()
    return edit


def record_run(session: Session, edit: StudioEdit, outcome: str, error_code: str | None) -> None:
    now = db_now(session)
    started = edit.started_at or now
    session.add(
        StudioEditRun(
            organization_id=edit.organization_id,
            edit_id=edit.id,
            attempt=edit.attempt,
            worker_host=edit.worker_host,
            started_at=started,
            finished_at=now,
            outcome=outcome,
            error_code=error_code,
            run_seconds=max(0.0, (now - started).total_seconds()),
            stats=dict(edit.stats or {}),
        )
    )


def recover_stale(session: Session, *, stale_after: timedelta) -> list[StudioEdit]:
    """Re-queue edits whose lease ran out; they resume after their last finished stage."""
    return _requeue(
        session,
        func.coalesce(StudioEdit.heartbeat_at, StudioEdit.created_at)
        < db_now(session) - stale_after,
    )


def release(session: Session, worker_prefix: str) -> list[StudioEdit]:
    """Re-queue at once what processes with this id prefix left behind (see ingest.release)."""
    return _requeue(session, StudioEdit.worker_id.startswith(worker_prefix, autoescape=True))


def _requeue(session: Session, condition) -> list[StudioEdit]:
    now = db_now(session)
    edits = list(
        session.scalars(
            select(StudioEdit)
            .where(StudioEdit.status == StudioEditStatus.RUNNING, condition)
            .with_for_update(skip_locked=True)
        )
    )
    for edit in edits:
        lost = edit.attempt >= edit.max_attempts
        record_run(session, edit, "failed" if lost else "retried", "worker_lost")
        if edit.cancel_requested:
            edit.status = StudioEditStatus.CANCELLED
            edit.finished_at = now
        elif lost:
            edit.status = StudioEditStatus.FAILED
            edit.finished_at = now
        else:
            edit.status = StudioEditStatus.QUEUED
            edit.next_attempt_at = now
        edit.error_code = "worker_lost"
        edit.error = f"No heartbeat from the worker (attempt {edit.attempt}/{edit.max_attempts})"
    session.flush()
    return edits


def work_folder(settings: Settings, edit_id: uuid.UUID) -> Path:
    base = settings.studio_scratch_path or Path(tempfile.gettempdir()) / "affilio-studio-edits"
    return base / f"studio-edit-{edit_id.hex}"


def render_relative_path(edit_id: uuid.UUID, profile_key: str, digest: str) -> str:
    """Named after its content: a late worker can never replace another's file."""
    return f"renders/{edit_id.hex[:2]}/{edit_id}/{profile_key}-{digest[:16]}.mp4"


# -------------------------------------------------------------------------- ffmpeg, checks


def run_ffmpeg(
    args: list[str],
    *,
    settings: Settings,
    timeout: float,
    duration_ms: int,
    beat: Callable[[int], None],
) -> None:
    """Run the planned command to its end. `beat(percent)` is called while waiting and may
    raise to stop it: ffmpeg is then killed before the exception leaves."""
    command = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    nice = settings.studio_nice
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(  # noqa: S603 - argv built by render.plan, no shell
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            preexec_fn=(lambda: os.nice(nice)) if nice and os.name == "posix" else None,
        )
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    process.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    size = os.fstat(out.fileno()).st_size
                    out.seek(max(0, size - 2048))
                    found = _OUT_TIME.findall(out.read())
                    done_ms = int(found[-1]) // 1000 if found else 0
                    beat(max(0, min(99, done_ms * 100 // max(duration_ms, 1))))
                    if time.monotonic() > deadline:
                        raise FfmpegError(
                            "timeout", f"ffmpeg ran longer than {timeout:.0f}s"
                        ) from None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        err.seek(0)
        output = err.read()
    if process.returncode != 0:
        raise FfmpegError(
            "ffmpeg_failed", output.decode("utf-8", "replace").strip()[-500:] or "ffmpeg failed"
        )


def black_seconds(settings: Settings, path: Path, timeout: float) -> float:
    done = subprocess.run(  # noqa: S603 - fixed argv
        [
            settings.media_ffmpeg_path,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "info",
            "-i",
            str(path),
            "-an",
            "-vf",
            "blackdetect=d=0.5:pix_th=0.10",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        timeout=timeout,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return sum(float(value) for value in _BLACK.findall(done.stderr))


def final_problems(settings: Settings, probe: ProbeResult, file_size: int) -> list[str]:
    """The publishing profile's objections to a render, except one: a video longer than a Reel
    is still a final (owner, 2026-12-10). It cannot be posted as a Reel, and the publishing
    checks say so when someone tries; that is not a reason to throw the work away."""
    problems = profile_problems(probe, file_size=file_size, settings=settings)
    duration = probe.duration_seconds
    if duration is not None and duration > settings.reels_max_duration_seconds:
        problems = [p for p in problems if "outside the accepted range" not in p]
    return problems


def render_problems(
    settings: Settings, plan: render.RenderPlan, probe: ProbeResult, path: Path, *, timeout: float
) -> list[str]:
    """Why a rendered file may not become a final. Empty = it may."""
    problems = final_problems(settings, probe, path.stat().st_size)
    profile = plan.profile
    if (probe.width, probe.height) != (profile.width, profile.height):
        problems.append(f"picture is {probe.width}x{probe.height}, not the profile's")
    wanted = plan.duration_ms / 1000
    if probe.duration_seconds is None or abs(probe.duration_seconds - wanted) > (
        DURATION_TOLERANCE_SECONDS
    ):
        problems.append(f"duration {probe.duration_seconds}s, planned {wanted:.2f}s")
    if has_audio(probe) != plan.audio:
        problems.append("sound is missing" if plan.audio else "sound where none was planned")
    if not problems and black_seconds(settings, path, timeout) >= 0.98 * wanted:
        problems.append("the picture is black throughout")
    return problems


def font_problem(settings: Settings, family: str) -> str | None:
    """libass replaces a missing family without a word: find out before ffmpeg runs. Without
    fontconfig's tools nothing can be said, and nothing is."""
    folder = settings.studio_fonts_path
    if folder is not None:
        tool = shutil.which("fc-scan")
        if not folder.is_dir():
            return f"the fonts folder is not there ({folder.name})"
        if tool is None:
            return None
        command = [tool, "-f", "%{family}\n", str(folder)]
    else:
        tool = shutil.which("fc-match")
        if tool is None:
            return None
        command = [tool, "-f", "%{family}\n", family]
    done = subprocess.run(command, capture_output=True, timeout=30, check=False)  # noqa: S603
    families = {
        name.strip()
        for line in done.stdout.decode("utf-8", "replace").splitlines()
        for name in line.split(",")
    }
    return None if family in families else f"the font {family!r} is not available"


# -------------------------------------------------------------------------- registration

Registrar = Callable[[uuid.UUID, str, str, str, int], None]


class RegistrationRefused(Exception):  # noqa: N818 - a refusal, not a fault
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _final_title(session: Session, edit: StudioEdit) -> str | None:
    """A part of a cut is named for the film and the part; a Vietnamese version by the
    Vietnamese title its script writer gave it; anything else for its source."""
    from affilio.modules.studio import cut_plans  # it imports this module

    part = cut_plans.part_title(session, edit)
    if part is not None:
        return part
    said = session.scalar(
        select(StudioLocalization.stats["title_vi"].astext).where(
            StudioLocalization.edit_id == edit.id
        )
    )
    return said[:255] if said else None


def register_render(
    session: Session,
    settings: Settings,
    registry: MediaRootRegistry,
    edit_id: uuid.UUID,
    *,
    organization_id: uuid.UUID | None = None,
    relative_path: str,
    digest: str,
    worker_id: str,
    attempt: int,
) -> StudioEdit:
    """Make a published render the final of its edit. Runs where the registry is trusted: on
    the server. Nothing the caller says is believed: the path must be the one this edit's
    content gives, and the file is read, hashed, probed and checked here. The same call again
    returns the finished edit. Flushes, never commits."""
    stmt = select(StudioEdit).where(StudioEdit.id == edit_id).with_for_update()
    if organization_id is not None:
        stmt = stmt.where(StudioEdit.organization_id == organization_id)
    edit = session.scalars(
        stmt.options(
            selectinload(StudioEdit.source).selectinload(StudioAsset.media_asset),
            selectinload(StudioEdit.recipe),
        )
    ).one_or_none()
    if edit is None:
        raise RegistrationRefused("edit_not_found", "Edit not found")
    stats: dict[str, Any] = dict(edit.stats or {})
    if edit.status == StudioEditStatus.SUCCEEDED and stats.get("relative_path") == relative_path:
        return edit
    mine = (edit.worker_id, edit.attempt) == (worker_id, attempt)
    if edit.status != StudioEditStatus.RUNNING or not mine:
        raise RegistrationRefused("not_your_edit", "This edit is not being rendered by you")
    if edit.stage != StudioEditStage.CHECKED:
        raise RegistrationRefused("not_checked", "The render was not checked yet")
    profile = load_recipe(edit.recipe.body).profile
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or relative_path != render_relative_path(
        edit.id, profile.key, digest
    ):
        raise RegistrationRefused("path_refused", "That is not this edit's file")
    binding = registry.studio
    if binding is None:
        raise RegistrationRefused("studio_root_missing", "MEDIA_STUDIO_PATH is not set")
    target = binding.resolve(relative_path)
    if not target.is_file() or target.is_symlink():
        raise RegistrationRefused("file_missing", "The rendered file is not in the Studio folder")
    if storage.sha256(target, lambda: None) != digest:
        raise RegistrationRefused("file_differs", "The file does not have the content it names")
    try:
        probe = FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds).probe(
            target
        )
    except ProbeError as exc:
        raise RegistrationRefused("file_unreadable", exc.message) from exc
    planned = stats.get("plan") or {}
    problems = final_problems(settings, probe, target.stat().st_size)
    if (probe.width, probe.height) != (profile.width, profile.height):
        problems.append("the picture is not the profile's")
    if has_audio(probe) != bool(planned.get("audio")):
        problems.append("sound differs from the plan")
    wanted = (planned.get("duration_ms") or 0) / 1000
    if probe.duration_seconds is None or abs(probe.duration_seconds - wanted) > (
        DURATION_TOLERANCE_SECONDS
    ):
        problems.append("duration differs from the plan")
    if problems:
        raise RegistrationRefused("check_failed", "; ".join(problems))
    roots = registry.ensure_db_roots(session, edit.organization_id)
    now = db_now(session)
    source = edit.source.media_asset
    final, _ = media_ingest.register_render(
        session,
        roots["studio"],
        organization_id=edit.organization_id,
        relative_path=relative_path,
        path=target,
        content_hash=digest,
        probe=probe,
        title=_final_title(session, edit) or source.title,
        recipe_key=profile.key,
        now=now,
    )
    usage.record_render(session, final, source)
    # For choosing its Pages (P1): the source's category, and the content type the script
    # writer named, when it is one of the organization's. Both give way to a person's choice.
    classification.inherit_category(session, final, edit.source.category_id)
    said = session.scalar(
        select(StudioLocalization.stats["content_type"].astext).where(
            StudioLocalization.edit_id == edit.id
        )
    )
    if said:
        tree = taxonomy_service.load_tree(session, edit.organization_id)
        named = tree.find_facet_value(CategoryFacet.CONTENT_TYPE, said)
        if named is not None:
            classification.suggest_facet(session, final, CategoryFacet.CONTENT_TYPE, named.id)
    if not session.scalar(
        select(StudioArtifact.id).where(
            StudioArtifact.workspace_id == edit.workspace_id,
            StudioArtifact.kind == StudioArtifactKind.RENDER,
            StudioArtifact.input_key == edit.request_key[:64],
        )
    ):
        session.add(
            StudioArtifact(
                organization_id=edit.organization_id,
                workspace_id=edit.workspace_id,
                kind=StudioArtifactKind.RENDER,
                input_key=edit.request_key[:64],
                relative_path=relative_path,
                file_size=target.stat().st_size,
                content_hash=digest,
                meta={"edit_id": str(edit.id), "recipe_id": edit.recipe.recipe_id},
            )
        )
    stats["relative_path"] = relative_path
    edit.stats = stats
    edit.stage = StudioEditStage.REGISTERED
    edit.status = StudioEditStatus.SUCCEEDED
    edit.progress = 100
    edit.final_asset_id = final.id
    edit.finished_at = now
    edit.next_attempt_at = None
    record_run(session, edit, "succeeded", None)
    session.flush()
    return edit


class LocalRegistrar:
    """Registration by the process that rendered: the server's own worker."""

    def __init__(
        self,
        settings: Settings,
        registry: MediaRootRegistry,
        session_factory: Callable[[], Session],
    ) -> None:
        self.settings, self.registry, self.session_factory = settings, registry, session_factory

    def __call__(
        self, edit_id: uuid.UUID, relative_path: str, digest: str, worker_id: str, attempt: int
    ) -> None:
        with self.session_factory() as session:
            try:
                register_render(
                    session,
                    self.settings,
                    self.registry,
                    edit_id,
                    relative_path=relative_path,
                    digest=digest,
                    worker_id=worker_id,
                    attempt=attempt,
                )
            except RegistrationRefused as exc:
                session.rollback()
                if exc.code == "not_your_edit":
                    raise EditAborted from None
                raise EditError(exc.code, exc.message, retry=False) from exc
            session.commit()


class ApiRegistrar:
    """Registration asked of the server by another machine (ADR 0022). `post` is
    `httpx.Client.post` or anything with its shape."""

    def __init__(self, base_url: str, key: str, post: Callable[..., Any], prefix: str) -> None:
        self.url = base_url.rstrip("/") + prefix + "/studio/edits/{}/render"
        self.key, self.post = key, post

    def __call__(
        self, edit_id: uuid.UUID, relative_path: str, digest: str, worker_id: str, attempt: int
    ) -> None:
        body = {
            "relative_path": relative_path,
            "sha256": digest,
            "worker_id": worker_id,
            "attempt": attempt,
        }
        try:
            answer = self.post(
                self.url.format(edit_id),
                json=body,
                headers={"Authorization": f"Bearer {self.key}"},
            )
        except Exception as exc:  # the network, whatever the client calls it
            message = f"AFFILIO did not answer ({exc.__class__.__name__})"
            raise EditError("registration_unavailable", message, retry=True) from None
        if answer.status_code == 200:
            return
        try:
            error = answer.json().get("error") or {}
        except ValueError:
            error = {}
        code = str((error.get("details") or {}).get("code") or error.get("code") or "refused")
        message = str(error.get("message") or f"AFFILIO answered {answer.status_code}")
        if code == "not_your_edit":
            raise EditAborted
        if answer.status_code >= 500 or answer.status_code in (408, 429):
            raise EditError("registration_unavailable", message, retry=True)
        raise EditError(code[:64], message, retry=False)


# ------------------------------------------------------------------------------ renderer


@dataclass(frozen=True, slots=True)
class _Fence:
    edit_id: uuid.UUID
    worker_id: str
    attempt: int

    def clauses(self):
        return (
            StudioEdit.id == self.edit_id,
            StudioEdit.status == StudioEditStatus.RUNNING,
            StudioEdit.worker_id == self.worker_id,
            StudioEdit.attempt == self.attempt,
        )


class EditRenderer:
    def __init__(
        self,
        settings: Settings,
        registry: MediaRootRegistry,
        session_factory: Callable[[], Session],
        *,
        worker_id: str,
        after_stage: Callable[[StudioEditStage], None] | None = None,
        registrar: Registrar | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.session_factory = session_factory
        self.worker_id = worker_id
        self.registrar: Registrar = registrar or LocalRegistrar(settings, registry, session_factory)
        self.after_stage = after_stage  # test hook: interrupt between stages
        self.redactor = Redactor.from_settings(settings)
        self.prober = FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds)
        self.on_beat: Callable[[Session], None] | None = None  # the worker's own heartbeat
        self._last_beat = self._last_try = 0.0

    # -------------------------------------------------------------- entry point
    def run(self, edit_id: uuid.UUID) -> None:
        """Run one claimed edit to its end. Commits."""
        with self.session_factory() as session:
            edit = session.get(StudioEdit, edit_id)
            if edit is None:
                return
            fence = _Fence(edit.id, self.worker_id, edit.attempt)
            session.commit()
            self._last_beat = self._last_try = time.monotonic()
            folder = work_folder(self.settings, edit_id)
            try:
                try:
                    self._execute(session, edit, fence, folder)
                except EditAborted:
                    session.rollback()
                    log.warning("studio.edit.aborted", edit_id=str(edit_id))
                    return  # another worker may be using what this one left
                except EditCancelled:
                    session.rollback()
                    self._cancelled(session, fence)
                except EditError as exc:
                    session.rollback()
                    self._fail(session, fence, exc)
                except RecipeError as exc:
                    session.rollback()
                    self._fail(session, fence, EditError(exc.code, exc.message, retry=False))
                except storage.TransferError as exc:
                    session.rollback()
                    self._fail(session, fence, EditError("transfer_failed", str(exc), retry=True))
                except (FfmpegError, OSError, ProbeError, subprocess.TimeoutExpired) as exc:
                    session.rollback()
                    code = getattr(exc, "code", None) or exc.__class__.__name__.lower()
                    self._fail(session, fence, EditError(str(code)[:64], str(exc), retry=True))
                except DBAPIError:
                    raise
                except Exception as exc:  # never swallowed: recorded and retried
                    session.rollback()
                    log.exception("studio.edit.unexpected", edit_id=str(edit_id))
                    message = f"{exc.__class__.__name__}: {exc}"
                    self._fail(session, fence, EditError("unexpected", message, retry=True))
            except DBAPIError as exc:
                # The database is away: the edit stays leased and is taken up again later.
                log.warning("studio.edit.database_lost", error=exc.__class__.__name__)
                with contextlib.suppress(DBAPIError):
                    session.rollback()
                return
            if self._is_over(session, fence):
                shutil.rmtree(folder, ignore_errors=True)

    def _is_over(self, session: Session, fence: _Fence) -> bool:
        try:
            edit = session.get(StudioEdit, fence.edit_id, populate_existing=True)
            session.commit()
        except DBAPIError:
            return False
        return edit is None or edit.status not in ACTIVE

    # ------------------------------------------------------------------ pipeline
    def _execute(self, session: Session, edit: StudioEdit, fence: _Fence, folder: Path) -> None:
        edit = session.scalars(
            select(StudioEdit)
            .options(
                selectinload(StudioEdit.source)
                .selectinload(StudioAsset.media_asset)
                .selectinload(MediaAsset.variants)
                .selectinload(MediaFileVariant.root),
                selectinload(StudioEdit.recipe),
                selectinload(StudioEdit.subtitle_track),
            )
            .where(StudioEdit.id == fence.edit_id)
        ).one()
        recipe = load_recipe(edit.recipe.body)
        track = load_track(edit.subtitle_track.body) if edit.subtitle_track is not None else None
        source_path = self._source(edit.source)
        stats: dict[str, Any] = dict(edit.stats or {})
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        beat = self._beat(fence)

        # Planned: cheap and repeatable, so it is done on every run; the stage only records it.
        info = render.SourceInfo.from_probe(self.prober.probe(source_path))
        ass_path = None
        if track is not None and recipe.subtitles.enabled:
            missing = font_problem(self.settings, recipe.subtitles.font)
            if missing is not None:
                raise EditError("font_missing", missing, retry=False)
            ass_path = folder / "subtitles.ass"
            ass_path.write_text(
                subtitles.build_ass(track, recipe.subtitles, recipe.profile), encoding="utf-8"
            )
        local = folder / "render.mp4"
        part = folder / "render.part.mp4"
        plan = render.plan(
            recipe,
            info,
            settings=self.settings,
            source_path=source_path,
            target_path=part,
            subtitles_path=ass_path,
            track=track,
            fonts_dir=self.settings.studio_fonts_path if ass_path is not None else None,
            voice_path=self._voice(session, edit),
        )
        timeout = max(
            float(self.settings.studio_edit_timeout_min_seconds),
            self.settings.studio_edit_timeout_factor * plan.duration_ms / 1000,
        )
        if self._before(edit, StudioEditStage.PLANNED):
            names = {
                str(source_path): "<source>",
                str(part): "<target>",
                str(ass_path): "<subtitles>",
                str(self.settings.studio_fonts_path): "<fonts>",
                str(self._voice(session, edit)): "<voice>",
            }
            described = plan.describe()
            described["args"] = [_replace_all(arg, names) for arg in described["args"]]
            stats["plan"] = described
            self._finish_stage(session, edit, fence, StudioEditStage.PLANNED, stats)

        if self._before(edit, StudioEditStage.RENDERED) or not self._kept(local, stats):
            started = time.monotonic()
            part.unlink(missing_ok=True)
            run_ffmpeg(
                list(plan.args),
                settings=self.settings,
                timeout=timeout,
                duration_ms=plan.duration_ms,
                beat=lambda percent: self._beat(fence, progress=percent)(),
            )
            os.replace(part, local)
            stats["render_seconds"] = round(time.monotonic() - started, 2)
            stats["render_sha256"] = storage.sha256(local, beat)
            stats["render_bytes"] = local.stat().st_size
            edit.stage = StudioEditStage.PLANNED  # a render made again is checked again
            self._finish_stage(session, edit, fence, StudioEditStage.RENDERED, stats)

        probe = self.prober.probe(local)
        if self._before(edit, StudioEditStage.CHECKED):
            problems = render_problems(self.settings, plan, probe, local, timeout=timeout)
            if problems:
                local.unlink(missing_ok=True)
                raise EditError("check_failed", "; ".join(problems), retry=False)
            self._finish_stage(session, edit, fence, StudioEditStage.CHECKED, stats)

        self._register(session, edit, fence, plan, local, stats)

    def _source(self, source: StudioAsset) -> Path:
        variant = source.media_asset.variant(MediaVariantKind.ORIGINAL)
        if variant is None:
            raise EditError("source_missing", "The source has no file", retry=False)
        try:
            path = self.registry.resolve_variant(variant)
        except (InvalidMediaPathError, MediaRootNotConfiguredError) as exc:
            raise EditError("source_unavailable", str(exc), retry=True) from exc
        if not path.is_file():
            away = storage.problem(self.settings, self.registry)
            if away is not None:
                raise EditError("storage_unavailable", f"Storage is away ({away})", retry=True)
            raise EditError("source_missing", "The source file is not there", retry=False)
        if path.stat().st_size != variant.file_size:
            raise EditError("source_changed", "The source file changed", retry=False)
        return path

    def _voice(self, session: Session, edit: StudioEdit) -> Path | None:
        """The voice track of a version 2 recipe, read where it lies in the Studio folder."""
        if edit.voice_artifact_id is None:
            return None
        artifact = session.get(StudioArtifact, edit.voice_artifact_id)
        binding = self.registry.studio
        if artifact is None or binding is None:
            raise EditError("voice_missing", "The voice track's record is gone", retry=False)
        path = binding.resolve(artifact.relative_path)
        if not path.is_file() or path.stat().st_size != artifact.file_size:
            raise EditError("voice_missing", "The voice track file is not there", retry=True)
        return path

    @staticmethod
    def _kept(local: Path, stats: dict[str, Any]) -> bool:
        """Is the render of an earlier attempt still on this disk, whole?"""
        return local.is_file() and local.stat().st_size == stats.get("render_bytes")

    def _register(
        self,
        session: Session,
        edit: StudioEdit,
        fence: _Fence,
        plan: render.RenderPlan,
        local: Path,
        stats: dict[str, Any],
    ) -> None:
        """Put the checked file into the Studio root, then have it registered: by this process
        on the server, by the server itself when this is another machine (ADR 0022)."""
        binding = self.registry.studio
        if binding is None:
            raise EditError("studio_root_missing", "MEDIA_STUDIO_PATH is not set", retry=True)
        beat = self._beat(fence)
        digest = storage.sha256(local, beat)
        if digest != stats.get("render_sha256"):
            raise EditError("render_damaged", "The rendered file changed on disk", retry=True)
        relative = render_relative_path(edit.id, plan.profile.key, digest)
        storage.publish(
            local,
            binding.resolve(relative),
            digest,
            token=uuid.uuid4().hex[:12],
            still_ours=self._beat(fence, force=True),
            beat=beat,
        )
        session.commit()  # nothing of ours is open while someone else finishes the edit
        self.registrar(fence.edit_id, relative, digest, fence.worker_id, fence.attempt)
        log.info("studio.edit.registered", edit_id=str(fence.edit_id))

    # ------------------------------------------------------------------ progress
    @staticmethod
    def _before(edit: StudioEdit, stage: StudioEditStage) -> bool:
        return STAGES.index(edit.stage) < STAGES.index(stage)

    def _finish_stage(
        self,
        session: Session,
        edit: StudioEdit,
        fence: _Fence,
        stage: StudioEditStage,
        stats: dict[str, Any],
    ) -> None:
        self._fenced(
            session, fence, stage=stage, stats=dict(stats), heartbeat_at=func.clock_timestamp()
        )
        session.commit()
        session.refresh(edit)
        session.commit()  # no open transaction while ffmpeg runs
        if self.after_stage is not None:
            self.after_stage(stage)

    def _cancelled(self, session: Session, fence: _Fence) -> None:
        edit = self._mine(session, fence)
        if edit is None:
            return
        record_run(session, edit, "cancelled", "cancelled")
        edit.status = StudioEditStatus.CANCELLED
        edit.finished_at = db_now(session)
        edit.next_attempt_at = None
        edit.error_code, edit.error = "cancelled", "Cancelled while rendering"
        session.commit()
        log.info("studio.edit.cancelled", edit_id=str(edit.id))

    def _fail(self, session: Session, fence: _Fence, exc: EditError) -> None:
        edit = self._mine(session, fence)
        if edit is None:
            return
        message = self.redactor.message(exc.message, limit=1000)
        again = exc.retry and edit.attempt < edit.max_attempts
        now = db_now(session)
        record_run(session, edit, "retried" if again else "failed", exc.code)
        edit.status = StudioEditStatus.QUEUED if again else StudioEditStatus.FAILED
        edit.next_attempt_at = now + scan_retry_backoff(edit.attempt) if again else None
        edit.finished_at = None if again else now
        edit.error_code, edit.error = exc.code, message
        session.commit()
        log.warning(
            "studio.edit.failed", edit_id=str(edit.id), code=exc.code, retry=again, error=message
        )

    def _mine(self, session: Session, fence: _Fence) -> StudioEdit | None:
        edit = session.get(StudioEdit, fence.edit_id, populate_existing=True)
        if (
            edit is None
            or edit.worker_id != fence.worker_id
            or edit.attempt != fence.attempt
            or edit.status != StudioEditStatus.RUNNING
        ):
            return None
        return edit

    def _fenced(self, session: Session, fence: _Fence, **values: Any) -> None:
        done = session.execute(
            update(StudioEdit)
            .where(*fence.clauses())
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if done.rowcount != 1:
            raise EditAborted

    def _beat(
        self, fence: _Fence, *, force: bool = False, progress: int | None = None
    ) -> Callable[[], None]:
        def beat() -> None:
            now = time.monotonic()
            if not force and now - self._last_try < self.settings.studio_heartbeat_seconds:
                return
            self._last_try = now
            values: dict[str, Any] = {"heartbeat_at": func.clock_timestamp()}
            if progress is not None:
                values["progress"] = progress
            try:
                # A session of its own: the pipeline's pending changes stay uncommitted.
                with self.session_factory() as session:
                    self._fenced(session, fence, **values)
                    stop = session.scalar(
                        select(StudioEdit.cancel_requested).where(StudioEdit.id == fence.edit_id)
                    )
                    if self.on_beat is not None:
                        self.on_beat(session)
                    session.commit()
            except DBAPIError:
                # Before publishing (`force`) only a confirmed lease counts.
                if force or now - self._last_beat > self.settings.studio_stale_after_seconds / 2:
                    raise EditAborted from None
                log.warning("studio.edit.heartbeat_missed", edit_id=str(fence.edit_id))
                return
            self._last_beat = now
            if stop:
                raise EditCancelled

        return beat


def _replace_all(text: str, names: dict[str, str]) -> str:
    for value, name in names.items():
        if value and value != "None":
            text = text.replace(value, name)
    return text


# ---------------------------------------------------------------------------------- reads


def get_edit(session: Session, actor, edit_id: uuid.UUID) -> StudioEdit:
    """An edit of a workspace the actor may enter; anything else does not exist."""
    from affilio.modules.studio.service import _get

    return _get(session, actor, StudioEdit, edit_id, "Edit")


def list_edits(
    session: Session,
    actor,
    workspace_id: uuid.UUID,
    *,
    source_id: uuid.UUID | None = None,
    limit: int = 50,
) -> list[StudioEdit]:
    from affilio.modules.studio.service import _scoped

    stmt = _scoped(session, actor, StudioEdit, workspace_id)
    if source_id is not None:
        stmt = stmt.where(StudioEdit.source_asset_id == source_id)
    stmt = stmt.options(selectinload(StudioEdit.recipe))
    return list(session.scalars(stmt.order_by(StudioEdit.created_at.desc()).limit(limit)))


def response(edit: StudioEdit) -> dict[str, Any]:
    return {
        "id": edit.id,
        "workspace_id": edit.workspace_id,
        "source_id": edit.source_asset_id,
        "recipe_id": edit.recipe.recipe_id,
        "has_subtitles": edit.subtitle_track_id is not None,
        "origin": edit.origin.value,
        "request_key": edit.request_key,
        "status": edit.status.value,
        "stage": edit.stage.value,
        "progress": edit.progress,
        "cancel_requested": edit.cancel_requested,
        "attempt": edit.attempt,
        "max_attempts": edit.max_attempts,
        "error_code": edit.error_code,
        "error": edit.error,
        "final_asset_id": edit.final_asset_id,
        "created_at": edit.created_at,
        "started_at": edit.started_at,
        "finished_at": edit.finished_at,
    }
