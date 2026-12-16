"""Automatic Vietnamese localization of a Reup source (S1.2, ADR 0021).

A source whose import completed gets one request. A worker that has the providers takes it:
what was said, the Vietnamese lines, each line spoken, the lines laid on the video's timeline,
then an ordinary edit (S1.1) that renders and hands over a final awaiting review. Nothing here
approves or publishes.

Every result that costs something to make is an artifact named by what it was made from; a
stage that finds its artifact does not ask again. Each request to a provider is written down
before it is made.
"""

from __future__ import annotations

import contextlib
import dataclasses
import hashlib
import json
import re
import shutil
import subprocess
import time
import uuid
import wave
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import structlog
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, aliased, selectinload

from affilio.core.config import Settings
from affilio.core.enums import (
    CategoryFacet,
    MediaAssetKind,
    MediaVariantKind,
    StudioArtifactKind,
    StudioEditOrigin,
    StudioEditStatus,
    StudioLocalizationStage,
    StudioLocalizationState,
    StudioMediaType,
    StudioProviderCallStatus,
    WorkspaceType,
)
from affilio.core.redaction import Redactor
from affilio.modules.identity.models import Organization, Workspace
from affilio.modules.media.errors import InvalidMediaPathError, MediaRootNotConfiguredError
from affilio.modules.media.models import MediaAsset, MediaFileVariant
from affilio.modules.media.probe import FFprobe, ProbeError
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.media.service import scan_retry_backoff
from affilio.modules.studio import edits, screen_text, storage, subtitles, voice
from affilio.modules.studio import providers as p
from affilio.modules.studio.models import (
    StudioArtifact,
    StudioAsset,
    StudioEdit,
    StudioLocalization,
    StudioProviderCall,
)
from affilio.modules.studio.providers_local import extract_audio
from affilio.modules.studio.recipes import (
    MAX_BLUR_RECTS,
    PROFILES,
    OutputProfile,
    RecipeError,
    SubtitleTrack,
    load_recipe,
    load_track,
)
from affilio.modules.studio.screen_text import Region
from affilio.modules.studio.video import FfmpegError
from affilio.modules.studio.workers import db_now
from affilio.modules.taxonomy import service as taxonomy_service

log = structlog.get_logger("affilio.studio.localize")

POLICY_VERSION = 1  # what "a localization" means; a new policy makes new requests possible
STAGES = list(StudioLocalizationStage)
_CLAIM_LOCK = 0x5D12
# Reasons a finished localization still wants a person's eye before anything else.
# A video nobody speaks in is not one of them (owner, 2026-12-11): it is reframed, the
# Chinese text on it blurred, and it is a final like any other.
ATTENTION = frozenset({"voice_fallback", "script_failed", "over_budget", "speech_unclear"})
# Results without a Vietnamese voice that are complete as they are.
NOTHING_SAID = frozenset({"no_speech", "no_audio"})
FRAMES = 3
MAX_REWRITES = 3  # rounds of shorter words for lines that do not fit, then the fallback
State, Stage = StudioLocalizationState, StudioLocalizationStage
# How a Vietnamese version is made (owner, 2026-12-10; ADR 0023). `voiceover`: the Vietnamese
# voice over the source's own sound made quieter; `dub`: the Vietnamese voice alone;
# `subtitles`: the source's sound, Vietnamese subtitles only.
MODES = ("voiceover", "dub", "subtitles")
DEFAULT_MODE = "voiceover"
SPEED_BOUNDS = (0.75, 1.5)
# Under a voice-over the source's sound sits this far below the Vietnamese voice, measured
# (owner, 2026-12-11: a fixed cut left a loud source as loud as the voice).
UNDER_VOICE_DB = 10.0
ORIGINAL_UNDER_DB = -16.0  # the cut used when the loudness cannot be measured
# Vietnamese subtitles: larger, dark on a plate of one colour that hides what is under it.
SUBTITLE_STYLE = {"background": "box", "colour": "#111111", "box_colour": "#FFD60A"}
BLUR_MARGIN = 1.5  # percent of the output frame added around where text was seen
LOOK_FRAMES = (12, 300)  # frames read to find text burned into the picture: fewest, most
LOOK_PER_SECOND = 1.0  # and how many for each second of the video in between
# A Vietnamese version in one of these states may be made again.
REWORKABLE = frozenset({State.READY, State.NEEDS_ATTENTION, State.FAILED, State.CANCELLED})


class LocalizeError(Exception):
    def __init__(self, code: str, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


class LocalizeAborted(Exception):  # noqa: N818 - control flow
    """Recovered or claimed by another worker."""


class LocalizeCancelled(Exception):  # noqa: N818 - control flow
    pass


class CostApprovalNeeded(Exception):  # noqa: N818 - control flow
    """The next thing to pay for would take this video past what it may cost."""

    def __init__(self, estimate_micro_usd: int) -> None:
        super().__init__(f"estimated {estimate_micro_usd} micro-USD")
        self.estimate_micro_usd = estimate_micro_usd


UNSPOKEN_OK = "unspoken_ok"  # in a version's options: a person agreed to leave lines out
LINES_QUESTION = "lines_question"  # in its stats: the lines that are being asked about


class LinesDecisionNeeded(Exception):  # noqa: N818 - control flow
    """Some lines cannot be spoken whatever is tried: a person decides before they are left
    out. `lines` is what they are shown."""

    def __init__(self, lines: list[dict[str, Any]]) -> None:
        super().__init__(f"{len(lines)} line(s) do not fit")
        self.lines = lines


# ------------------------------------------------------------------------------ request


def is_on(settings: Settings, organization: Organization | None) -> bool:
    """The server's cap and the organization's own switch (ADR 0015, ADR 0021)."""
    return bool(
        settings.studio_auto_localization_enabled
        and organization is not None
        and organization.auto_localization_enabled
    )


def eligible(session: Session, source: StudioAsset) -> bool:
    """A Reup video of an internal workspace. A client's material is never sent anywhere."""
    media = source.media_asset
    if source.media_type != StudioMediaType.VIDEO or media.asset_kind != MediaAssetKind.SOURCE:
        return False
    if not source.source_platform:
        return False
    kind = session.scalar(select(Workspace.type).where(Workspace.id == source.workspace_id))
    return kind == WorkspaceType.INTERNAL


def clean_options(mode: str | None = None, speed: float | None = None) -> dict[str, Any]:
    """The options as they are stored. Raises `ValueError` for a mode or speed there is not."""
    mode = mode or DEFAULT_MODE
    speed = 1.0 if speed is None else round(float(speed), 2)
    if mode not in MODES:
        raise ValueError(f"mode is one of {', '.join(MODES)}")
    if not SPEED_BOUNDS[0] <= speed <= SPEED_BOUNDS[1]:
        raise ValueError(f"speed is between {SPEED_BOUNDS[0]} and {SPEED_BOUNDS[1]}")
    return {"mode": mode, "speed": speed}


def options_of(row: StudioLocalization) -> tuple[str, float]:
    """(mode, speed) of a localization; one made before there were options has the defaults."""
    stored = row.options or {}
    try:
        made = clean_options(stored.get("mode"), stored.get("speed"))
    except (TypeError, ValueError):
        made = clean_options()
    return made["mode"], made["speed"]


def request(
    session: Session,
    settings: Settings,
    source: StudioAsset,
    *,
    mode: str | None = None,
    speed: float | None = None,
    any_cost: bool = False,
    user_id: uuid.UUID | None = None,
) -> tuple[StudioLocalization, bool]:
    """Ask for this source's Vietnamese version. One per source and policy, whoever asks and
    however often: the options of an existing one are not changed here (see `rework`).
    Flushes, never commits."""
    options = clean_options(mode, speed)
    where = (
        StudioLocalization.source_asset_id == source.id,
        StudioLocalization.policy_version == POLICY_VERSION,
    )
    existing = session.scalar(select(StudioLocalization).where(*where))
    if existing is not None:
        return existing, False
    now = db_now(session)
    try:
        with session.begin_nested():
            row = StudioLocalization(
                organization_id=source.organization_id,
                workspace_id=source.workspace_id,
                source_asset_id=source.id,
                policy_version=POLICY_VERSION,
                max_attempts=settings.studio_localization_max_attempts,
                queued_at=now,
                next_attempt_at=now,
                options=options,
            )
            if any_cost:
                allow_any_cost(row, settings, user_id, now)
            session.add(row)
            session.flush()
        return row, True
    except IntegrityError:
        return session.scalars(select(StudioLocalization).where(*where)).one(), False


def any_cost_ceiling(settings: Settings) -> int:
    """The most "whatever it costs" can mean: the amount at which the server stops a
    video, or no bound when it sets none."""
    return settings.studio_localization_stop_cost_micro_usd or NO_CEILING_MICRO_USD


def allow_any_cost(
    row: StudioLocalization, settings: Settings, user_id: uuid.UUID | None, now: datetime
) -> None:
    """Whoever asks says at the start: finish it whatever it costs. It is then never
    stopped to ask; the server's stop still ends it."""
    row.cost_approved_micro_usd = any_cost_ceiling(settings)
    row.cost_approved_by_user_id, row.cost_approved_at = user_id, now


def is_any_cost(row: StudioLocalization, settings: Settings) -> bool:
    approved = row.cost_approved_micro_usd
    return approved is not None and approved >= any_cost_ceiling(settings)


def on_import(session: Session, settings: Settings, source: StudioAsset) -> bool:
    """Called in the transaction that completes an import. Costs one small query when the
    switch is off, and never fails the import."""
    organization = session.get(Organization, source.organization_id)
    if not is_on(settings, organization) or not eligible(session, source):
        return False
    # Nobody is there to tick the box: the organization's switch answers for them.
    _row, created = request(
        session, settings, source, any_cost=organization.auto_localization_any_cost
    )
    return created


def cancel(session: Session, row: StudioLocalization) -> StudioLocalization:
    row = session.scalars(
        select(StudioLocalization).where(StudioLocalization.id == row.id).with_for_update()
    ).one()
    if row.state in (State.WAITING, State.AWAITING_APPROVAL):
        row.state, row.finished_at, row.next_attempt_at = State.CANCELLED, db_now(session), None
    elif row.state == State.PROCESSING and row.edit_id is None:
        row.cancel_requested = True
    elif row.state == State.PROCESSING and row.edit is not None:
        edits.cancel(session, row.edit)
    session.flush()
    return row


def retry(session: Session, row: StudioLocalization) -> StudioLocalization:
    """Try a failed or cancelled localization again. What was already made is used again."""
    row = session.scalars(
        select(StudioLocalization).where(StudioLocalization.id == row.id).with_for_update()
    ).one()
    if row.state in (State.FAILED, State.CANCELLED):
        now = db_now(session)
        if row.edit is not None and row.edit.status in (
            StudioEditStatus.FAILED,
            StudioEditStatus.CANCELLED,
        ):
            edits.retry(session, row.edit)  # the render failed, not the localization
            row.state = State.PROCESSING
        else:
            row.state, row.stage, row.edit_id = State.WAITING, Stage.QUEUED, None
            row.attempt = 0
            row.queued_at = row.next_attempt_at = now
        row.cancel_requested = False
        row.finished_at = None
        row.error = row.error_code = None
        session.flush()
    return row


def rework(
    session: Session,
    row: StudioLocalization,
    *,
    mode: str | None = None,
    speed: float | None = None,
    any_cost: bool = False,
    settings: Settings | None = None,
    user_id: uuid.UUID | None = None,
) -> StudioLocalization:
    """Make a finished Vietnamese version again, the way now asked for. It goes back to the
    queue as a new revision: a new edit and a new final. The finals made before stay where
    they are, for a person to keep or reject. What was heard, written and spoken before is
    used again where it still applies. Raises `ValueError` when it is waiting or being made."""
    options = clean_options(mode, speed)
    row = session.scalars(
        select(StudioLocalization).where(StudioLocalization.id == row.id).with_for_update()
    ).one()
    if row.state not in REWORKABLE:
        raise ValueError("A Vietnamese version that is waiting or being made cannot be made again")
    now = db_now(session)
    row.options = options
    row.revision += 1
    row.state, row.stage, row.edit_id = State.WAITING, Stage.QUEUED, None
    row.attempt = 0
    row.queued_at = row.next_attempt_at = now
    row.cancel_requested = False
    row.finished_at = None
    row.reason, row.notes = None, []
    row.error = row.error_code = None
    # What it may cost is answered again with each rework: ticked, whatever it comes to;
    # not ticked, the limit of one video, and it asks when the costs of all its
    # revisions together would pass it.
    row.cost_approved_micro_usd = row.cost_approved_by_user_id = row.cost_approved_at = None
    if any_cost:
        if settings is None:
            raise ValueError("settings are needed to allow any cost")
        allow_any_cost(row, settings, user_id, now)
    session.flush()
    return row


# -------------------------------------------------------------------------------- queue


def claim_next(
    session: Session,
    worker_id: str,
    *,
    host: str = "",
    daily_limit: int = 0,
) -> StudioLocalization | None:
    """The request that has waited longest, one at a time per machine (the GPU is one), of an
    organization that has not used up its day."""
    session.execute(select(func.pg_advisory_xact_lock(_CLAIM_LOCK)))
    busy = session.scalar(
        select(func.count()).where(
            StudioLocalization.state == State.PROCESSING,
            StudioLocalization.worker_host == host,
            StudioLocalization.edit_id.is_(None),
        )
    )
    if busy:
        return None
    now = db_now(session)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    earlier = aliased(StudioLocalization)
    started_today = (
        select(func.count())
        .where(
            earlier.organization_id == StudioLocalization.organization_id,
            earlier.started_at >= day,
        )
        .correlate(StudioLocalization)
        .scalar_subquery()
    )
    stmt = (
        select(StudioLocalization)
        .where(
            StudioLocalization.state == State.WAITING,
            or_(
                StudioLocalization.next_attempt_at.is_(None),
                StudioLocalization.next_attempt_at <= now,
            ),
        )
        .order_by(StudioLocalization.queued_at, StudioLocalization.id)
        .limit(1)
        .with_for_update(skip_locked=True, of=StudioLocalization)
    )
    if daily_limit:
        # A request already started today may continue; a new one waits for tomorrow.
        stmt = stmt.where(or_(StudioLocalization.started_at >= day, started_today < daily_limit))
    row = session.scalar(stmt)
    if row is None:
        return None
    row.state = State.PROCESSING
    row.attempt += 1
    row.started_at = row.started_at or now
    row.heartbeat_at = now
    row.worker_id, row.worker_host = worker_id, host
    row.error = row.error_code = None
    session.flush()
    return row


def waiting_for_tomorrow(session: Session, organization_id: uuid.UUID, daily_limit: int) -> bool:
    """Is the day's limit what keeps this organization's requests waiting?"""
    if not daily_limit:
        return False
    now = db_now(session)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    started = session.scalar(
        select(func.count()).where(
            StudioLocalization.organization_id == organization_id,
            StudioLocalization.started_at >= day,
        )
    )
    return bool(started and started >= daily_limit)


def recover_stale(session: Session, *, stale_after: timedelta) -> list[StudioLocalization]:
    return _requeue(
        session,
        func.coalesce(StudioLocalization.heartbeat_at, StudioLocalization.created_at)
        < db_now(session) - stale_after,
    )


def release(session: Session, worker_prefix: str) -> list[StudioLocalization]:
    return _requeue(
        session, StudioLocalization.worker_id.startswith(worker_prefix, autoescape=True)
    )


def _requeue(session: Session, condition) -> list[StudioLocalization]:
    now = db_now(session)
    rows = list(
        session.scalars(
            select(StudioLocalization)
            .where(
                StudioLocalization.state == State.PROCESSING,
                StudioLocalization.edit_id.is_(None),  # past that, the edit's queue looks after it
                condition,
            )
            .with_for_update(skip_locked=True)
        )
    )
    for row in rows:
        lost = row.attempt >= row.max_attempts
        if row.cancel_requested:
            row.state, row.finished_at = State.CANCELLED, now
        elif lost:
            row.state, row.finished_at = State.FAILED, now
        else:
            row.state, row.next_attempt_at = State.WAITING, now
        row.error_code = "worker_lost"
        row.error = f"No heartbeat from the worker (attempt {row.attempt}/{row.max_attempts})"
    session.flush()
    return rows


def sync_edits(session: Session) -> int:
    """Carry the outcome of finished renders over to their localizations. Returns how many."""
    rows = session.scalars(
        select(StudioLocalization)
        .join(StudioEdit, StudioEdit.id == StudioLocalization.edit_id)
        .where(
            StudioLocalization.state == State.PROCESSING,
            StudioEdit.status.in_(
                [StudioEditStatus.SUCCEEDED, StudioEditStatus.FAILED, StudioEditStatus.CANCELLED]
            ),
        )
        .options(selectinload(StudioLocalization.edit))
        .with_for_update(skip_locked=True, of=StudioLocalization)
    ).all()
    now = db_now(session)
    for row in rows:
        edit = row.edit
        if edit.status == StudioEditStatus.SUCCEEDED:
            row.state = State.NEEDS_ATTENTION if row.reason in ATTENTION else State.READY
        elif edit.status == StudioEditStatus.CANCELLED:
            row.state = State.CANCELLED
        else:
            row.state = State.FAILED
            row.error_code, row.error = edit.error_code or "render_failed", edit.error
        row.finished_at = now
    session.flush()
    return len(rows)


# ---------------------------------------------------------------------------- artifacts


def key_of(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, default=str).encode()).hexdigest()


def artifact_path(source_id: uuid.UUID, kind: StudioArtifactKind, key: str, suffix: str) -> str:
    return f"localize/{source_id.hex[:2]}/{source_id}/{kind.value}-{key[:20]}{suffix}"


def content_type_names(session: Session, organization_id: uuid.UUID) -> tuple[str, ...]:
    """The organization's content types by name, for a writer to choose from. An account
    that may not read the category tree (a worker's) gets none: its server adds them."""
    try:
        with session.begin_nested():
            tree = taxonomy_service.load_tree(session, organization_id)
    except DBAPIError:
        return ()
    return tuple(sorted(c.name for c in tree.facet_values(CategoryFacet.CONTENT_TYPE)))[:40]


def edit_key(row: StudioLocalization, kind: str) -> str:
    """The request key of a localization's edit: one per kind, and per time it is made again."""
    again = f"-r{row.revision}" if row.revision else ""
    return f"loc-{row.id}-{kind}{again}"


def output_rect(
    region: Region, width: int, height: int, profile: OutputProfile, crop: str
) -> tuple[str, float, float, float, float] | None:
    """A place in the source's frame as (kind, left, top, right, bottom) in percent of the
    output frame, a little larger, cut to the frame. None when the reframing leaves it outside
    the picture. `fit` keeps the whole source inside the frame, `fill` covers the frame."""
    fw, fh = profile.width, profile.height
    scale = min(fw / width, fh / height) if crop == "fit" else max(fw / width, fh / height)
    x0, y0 = (fw - width * scale) / 2, (fh - height * scale) / 2  # the source's corner
    left = (x0 + region.left / 100 * width * scale) / fw * 100 - BLUR_MARGIN
    right = (x0 + region.right / 100 * width * scale) / fw * 100 + BLUR_MARGIN
    top = (y0 + region.top / 100 * height * scale) / fh * 100 - BLUR_MARGIN
    bottom = (y0 + region.bottom / 100 * height * scale) / fh * 100 + BLUR_MARGIN
    left, top = round(max(0.0, left), 2), round(max(0.0, top), 2)
    right, bottom = round(min(100.0, right), 2), round(min(100.0, bottom), 2)
    if right - left < 2.0 or bottom - top < 2.0:
        return None
    return region.kind, left, top, right, bottom


def loudness(settings: Settings, path: Path) -> float | None:
    """Integrated loudness of a file's sound in LUFS, as ffmpeg's loudnorm measures it. None
    when there is nothing to measure (silence, no sound, ffmpeg's refusal)."""
    done = subprocess.run(  # noqa: S603 - fixed argv
        [
            settings.media_ffmpeg_path,
            *("-nostdin", "-hide_banner", "-i", str(path), "-vn"),
            *("-af", "loudnorm=print_format=json", "-f", "null", "-"),
        ],
        capture_output=True,
        timeout=900,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    found = re.search(rb'"input_i"\s*:\s*"(-?[0-9.]+)"', done.stderr)
    if done.returncode != 0 or found is None:
        return None
    value = float(found.group(1))
    return value if -70.0 < value < 0.0 else None


def balance(original_lufs: float | None, voice_lufs: float | None) -> tuple[float, float]:
    """(gain of the original, gain of the voice) in dB that put the original at least
    `UNDER_VOICE_DB` below the voice, inside what a recipe takes. Only their difference
    matters: the render sets the loudness of the whole afterwards."""
    if original_lufs is None or voice_lufs is None:
        return ORIGINAL_UNDER_DB, 0.0
    cut = voice_lufs - UNDER_VOICE_DB - original_lufs  # what the original must change by
    original = max(-30.0, min(0.0, cut))  # never raised: quieter than asked is fine
    voice = max(0.0, min(6.0, original - cut))  # what a cut of 30 dB could not do
    return round(original, 1), round(voice, 1)


def wav_ms(path: Path) -> int:
    with wave.open(str(path), "rb") as handle:
        return round(handle.getnframes() * 1000 / handle.getframerate())


def subtitle_cues(text: str, start_ms: int, end_ms: int, style) -> list[dict[str, Any]]:
    """A spoken line as subtitle cues: one when it fits on the screen, else split at word
    boundaries with the time shared out by length. Nothing is shrunk or dropped."""

    def fits(part: str) -> bool:
        return len(subtitles.wrap(part, style.max_chars_per_line)) <= style.max_lines

    width = style.max_chars_per_line
    words = [
        # A "word" longer than a line (a link, a run of letters) is cut to the line's width:
        # one odd word must not cost the video its subtitles.
        word[i : i + width]
        for word in " ".join(subtitles.normalise_text(text).split()).split(" ")
        for i in range(0, len(word), width)
    ]
    parts = [" ".join(words)]
    count = 1
    while not all(fits(part) for part in parts) and count < len(words):
        # One more cue, the words shared out evenly: no cue is left with a single word
        # while another is full.
        count += 1
        goal = len(" ".join(words)) / count
        parts, current = [], ""
        for word in words:
            longer = f"{current} {word}".strip()
            remaining = count - len(parts) - 1
            if current and remaining and len(longer) > goal and len(current) >= goal * 0.6:
                parts.append(current)
                current = word
            else:
                current = longer
        parts.append(current)
    total = sum(len(part) for part in parts) or 1
    span = max(end_ms - start_ms, 100 * len(parts))
    cues, at = [], start_ms
    for index, part in enumerate(parts):
        share = round(span * len(part) / total)
        stop = start_ms + span if index == len(parts) - 1 else max(at + 100, at + share)
        cues.append({"start_ms": at, "end_ms": stop, "text": part})
        at = stop
    return cues


def subtitle_track(
    lines: list[str], spans: list[tuple[int, int]], style, total_ms: int
) -> SubtitleTrack:
    cues: list[dict[str, Any]] = []
    floor = 0
    for text, (start, end) in zip(lines, spans, strict=True):
        start = max(start, floor)
        end = min(max(end, start + 300), total_ms)
        if end - start < 100:
            continue
        for cue in subtitle_cues(text, start, end, style):
            cue["end_ms"] = min(cue["end_ms"], total_ms)
            if cue["end_ms"] - cue["start_ms"] >= 100:
                cues.append(cue)
                floor = cue["end_ms"]
    return load_track({"language": "vi", "cues": cues})


# ---------------------------------------------------------------------------- localizer


@dataclass(frozen=True, slots=True)
class _Fence:
    row_id: uuid.UUID
    worker_id: str
    attempt: int

    def clauses(self):
        return (
            StudioLocalization.id == self.row_id,
            StudioLocalization.state == State.PROCESSING,
            StudioLocalization.worker_id == self.worker_id,
            StudioLocalization.attempt == self.attempt,
        )


class Localizer:
    def __init__(
        self,
        settings: Settings,
        registry: MediaRootRegistry,
        session_factory: Callable[[], Session],
        providers: p.Providers,
        *,
        worker_id: str,
        after_stage: Callable[[StudioLocalizationStage], None] | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.session_factory = session_factory
        self.providers = providers
        self.worker_id = worker_id
        self.after_stage = after_stage  # test hook: interrupt between stages
        self.redactor = Redactor.from_settings(settings)
        self.prober = FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds)
        self.on_beat: Callable[[Session], None] | None = None
        self._last_try = 0.0

    # -------------------------------------------------------------- entry point
    def run(self, row_id: uuid.UUID) -> None:
        with self.session_factory() as session:
            row = session.get(StudioLocalization, row_id)
            if row is None:
                return
            fence = _Fence(row.id, self.worker_id, row.attempt)
            session.commit()
            self._last_try = time.monotonic()
            self._expected = 0  # what this video is expected to cost, once known
            folder = edits.work_folder(self.settings, row_id).with_name(
                f"studio-localize-{row_id.hex}"
            )
            try:
                try:
                    self._execute(session, fence, folder)
                except LocalizeAborted:
                    session.rollback()
                    log.warning("studio.localize.aborted", id=str(row_id))
                    return
                except LocalizeCancelled:
                    session.rollback()
                    self._end(session, fence, State.CANCELLED, "cancelled", "Cancelled")
                except CostApprovalNeeded as ask:
                    session.rollback()
                    self._ask_approval(session, fence, ask.estimate_micro_usd)
                except LinesDecisionNeeded as ask:
                    session.rollback()
                    self._ask_lines(session, fence, ask.lines)
                except LocalizeError as exc:
                    session.rollback()
                    self._fail(session, fence, exc)
                except p.ProviderError as exc:
                    session.rollback()
                    self._fail(
                        session, fence, LocalizeError(exc.code, exc.message, retry=exc.retry)
                    )
                except RecipeError as exc:
                    session.rollback()
                    self._fail(session, fence, LocalizeError(exc.code, exc.message, retry=False))
                except storage.TransferError as exc:
                    session.rollback()
                    self._fail(
                        session, fence, LocalizeError("transfer_failed", str(exc), retry=True)
                    )
                except (FfmpegError, OSError, ProbeError, subprocess.SubprocessError) as exc:
                    session.rollback()
                    code = getattr(exc, "code", None) or exc.__class__.__name__.lower()
                    self._fail(session, fence, LocalizeError(str(code)[:64], str(exc), retry=True))
                except DBAPIError:
                    raise
                except Exception as exc:  # never swallowed: recorded and retried
                    session.rollback()
                    log.exception("studio.localize.unexpected", id=str(row_id))
                    message = f"{exc.__class__.__name__}: {exc}"
                    self._fail(session, fence, LocalizeError("unexpected", message, retry=True))
            except DBAPIError as exc:
                log.warning("studio.localize.database_lost", error=exc.__class__.__name__)
                with contextlib.suppress(DBAPIError):
                    session.rollback()
                return
            shutil.rmtree(folder, ignore_errors=True)  # everything worth keeping is an artifact
            # Between videos the GPU is given back what the last one left reserved: an idle
            # worker held 15 of 16 GB and the next long video had nowhere to go (production,
            # 2026-12-15). The models stay loaded; only the unused cache goes.
            for provider in (self.providers.transcriber, self.providers.speaker):
                release = getattr(provider, "free", None)
                if callable(release):
                    with contextlib.suppress(Exception):
                        release()

    # ------------------------------------------------------------------ pipeline
    def _execute(self, session: Session, fence: _Fence, folder: Path) -> None:
        row = session.scalars(
            select(StudioLocalization)
            .options(
                selectinload(StudioLocalization.source)
                .selectinload(StudioAsset.media_asset)
                .selectinload(MediaAsset.variants)
                .selectinload(MediaFileVariant.root)
            )
            .where(StudioLocalization.id == fence.row_id)
        ).one()
        source = row.source
        media = source.media_asset
        variant = media.variant(MediaVariantKind.ORIGINAL)
        if variant is None or not variant.content_hash:
            raise LocalizeError("source_missing", "The source has no verified file", retry=False)
        try:
            path = self.registry.resolve_variant(variant)
        except (InvalidMediaPathError, MediaRootNotConfiguredError) as exc:
            raise LocalizeError("source_unavailable", str(exc), retry=True) from exc
        if not path.is_file():
            raise LocalizeError("source_missing", "The source file is not there", retry=False)
        if self.registry.studio is None:
            raise LocalizeError("studio_root_missing", "MEDIA_STUDIO_PATH is not set", retry=True)
        total_ms = int((self.prober.probe(path).duration_seconds or 0) * 1000)
        if total_ms < 1000:
            raise LocalizeError("source_unreadable", "The source has no duration", retry=False)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        stats: dict[str, Any] = dict(row.stats or {})
        stats.pop(LINES_QUESTION, None)  # asked again if it still has to be
        notes: list[str] = []
        portrait = (media.height or 0) > (media.width or 0)
        mode, speed = options_of(row)
        stats.update(mode=mode, speed=speed)
        shown = edits.source_info(media)  # as it is shown: rotation applied
        profile = PROFILES["reels-1080x1920-h264-v1"]
        base: dict[str, Any] = {
            "schema_version": 4,
            "engine": "translate-reel@4",
            "crop": {"mode": "fill" if portrait else "fit"},
            "speed": speed,
        }
        font = self.settings.studio_localization_font

        def blur() -> tuple[list[tuple[Region, tuple]], list[str]]:
            """Chinese text laid over the picture, as the rectangles to blur (written into
            `base`) and what to tell the reviewer."""
            regions = self._look(session, row, fence, path, total_ms, folder, variant.content_hash)
            rects = []
            # The places that hold text longest, if there are more than a recipe takes.
            for region in sorted(regions, key=shown_ms, reverse=True)[:MAX_BLUR_RECTS]:
                rect = output_rect(region, shown.width, shown.height, profile, base["crop"]["mode"])
                if rect is not None:
                    rects.append((region, rect))
            if not rects:
                return [], []
            names = ("left_pct", "top_pct", "right_pct", "bottom_pct")
            base["blur_rects"] = [
                {**dict(zip(names, box, strict=True)), "spans": [list(s) for s in region.spans]}
                for region, (_kind, *box) in rects
            ]
            return rects, [f"Chinese text on screen: {len(rects)} place(s) blurred"]

        def shown_ms(region: Region) -> int:
            return sum(end - start for start, end in region.spans) or total_ms

        def plain(reason: str, note: str) -> None:
            """No Vietnamese voice is made: the source reframed, its own sound kept. When
            that is because nothing is said, the Chinese text on it is blurred all the same
            and the result is complete; otherwise someone should look."""
            said = blur()[1] if reason in NOTHING_SAID else []
            recipe = load_recipe({**base, "subtitles": {"enabled": False}})
            self._request_edit(
                session, row, fence, recipe, None, None, "plain", reason, [note, *said], stats
            )

        # ---- prepared
        audio = folder / "audio.wav"
        has_sound = extract_audio(self.settings, path, audio, timeout=600)
        self._stage(session, row, fence, Stage.PREPARED, stats)
        if not has_sound:
            return plain("no_audio", "The source has no sound")

        # ---- transcribed
        speech = self.providers.transcriber
        transcript_key = key_of(
            "transcript",
            variant.content_hash,
            speech.name,
            speech.model,
            p.ADAPTER_VERSION,
            p.TRANSCRIPT_VERSION,
        )
        data = self._json(session, row, StudioArtifactKind.TRANSCRIPT, transcript_key)
        if data is None:
            started = time.monotonic()
            with self._call(row, "transcribe", speech.name, speech.model, transcript_key) as call:
                transcript = speech.transcribe(audio)
                call["units"] = {"audio_ms": total_ms}
            stats["transcribe_seconds"] = round(time.monotonic() - started, 2)
            self._put_json(
                session, row, StudioArtifactKind.TRANSCRIPT, transcript_key, transcript.to_json()
            )
        else:
            transcript = p.Transcript.from_json(data)
        stats.update(
            language=transcript.language,
            phrases=len(transcript.phrases),
            speech_ms=transcript.speech_ms,
            duration_ms=total_ms,
        )
        self._stage(session, row, fence, Stage.TRANSCRIBED, stats)
        if not transcript.phrases:
            return plain("no_speech", "Nobody speaks in this video")
        if (transcript.language or "").lower().startswith("vi"):
            return plain("already_vietnamese", "The speech is already Vietnamese")

        # ---- scripted
        phrases = transcript.phrases
        slots = [voice.Slot(ph.start_ms, ph.end_ms) for ph in phrases]
        rooms = [
            (slots[i + 1].start_ms - voice.GAP_MS if i + 1 < len(slots) else total_ms)
            - slot.start_ms
            for i, slot in enumerate(slots)
        ]
        budgets = tuple(
            p.budget_for(ph, room, voice.MAX_SPEED) for ph, room in zip(phrases, rooms, strict=True)
        )
        details = source.source_details or {}
        ask = p.ScriptRequest(
            phrases=phrases,
            budgets=budgets,
            title=media.title,
            description=details.get("description"),
            hashtags=tuple(details.get("hashtags") or ()),
            frames_jpeg=self._frames(path, total_ms, folder),
            job=(str(row.id), fence.worker_id, fence.attempt),
            # A worker elsewhere may not read the category tree: the server adds the
            # list when it writes the script for it.
            content_types=()
            if self.settings.studio_api_url
            else content_type_names(session, row.organization_id),
        )
        writer = self.providers.writer
        script_key = key_of(
            "script", transcript_key, writer.name, writer.model, p.ADAPTER_VERSION, p.SCRIPT_FORMAT
        )
        # Said before it is spent: what this video is expected to cost. Past the limit of
        # one video a person approves it first (owner, 2026-12-14).
        expected = self._cost(session, row) + p.estimate_script_micro_usd(
            len(phrases),
            self.settings.studio_script_input_micro_usd_per_token,
            self.settings.studio_script_output_micro_usd_per_token,
            look=self.providers.reader is not None,
        )
        stats["cost_estimate_micro_usd"] = expected
        self._expected = expected
        if not self._script_started(session, row, script_key, len(phrases)):
            # Nothing of this script is written yet: the whole estimate is the question.
            self._afford(session, row, expected - self._cost(session, row))
        script = self._script_whole(session, row, ask, script_key, stats)
        if script is None:
            if self._stopped(session, row):
                return plain("over_budget", self._stop_note())
            return plain("script_failed", "No usable Vietnamese script could be written")
        notes += [f"left out: {item}" for item in script.omitted]
        notes += list(script.notes)
        reel = self.settings.reels_max_duration_seconds
        if total_ms / 1000 > reel:
            notes.append(
                f"{total_ms / 1000:.0f} s long: more than a Reel ({reel:.0f} s). It can be "
                "reviewed and downloaded, not posted as a Reel by AFFILIO"
            )
        # Said first: a long script leaves many things out, and only so many notes are kept.
        if len(phrases) > p.SCRIPT_PART:
            notes.insert(
                0,
                f"A long video: {total_ms / 60000:.0f} min, {len(phrases)} phrases, its script "
                f"written in {stats['script_parts']} parts",
            )
        if len(transcript.phrases) >= p.MAX_PHRASES:
            notes.insert(
                0,
                f"Only the first {p.MAX_PHRASES} phrases are voiced: the video has more speech "
                "than one job takes",
            )
        self._stage(session, row, fence, Stage.SCRIPTED, stats)
        if self._stopped(session, row):
            return plain("over_budget", self._stop_note())
        # What kind of video it is, for choosing its Pages (P1): a name from the
        # organization's content types. The server reads it from here when it registers
        # the final and takes it only if it is one of them.
        stats["content_type"] = script.content_type
        # A Vietnamese title for the final and its captions (owner, 2026-12-16): the server
        # reads it from here when it registers the final.
        if script.title:
            stats["title_vi"] = script.title
        style: dict[str, Any] = {"font": font, **SUBTITLE_STYLE}
        # Chinese text laid over the picture is blurred while it shows, and the Vietnamese
        # subtitles go where the captions are (owner, 2026-12-10; ADR 0023).
        rects, said = blur()
        spoken = [(region, rect) for region, rect in rects if region.kind == "captions"]
        if spoken:
            _region, (_kind, _left, top, _right, bottom) = max(
                spoken, key=lambda pair: shown_ms(pair[0])
            )
            style["centre_pct"] = min(95.0, max(5.0, (top + bottom) / 2))
            said = [said[0] + ", the Vietnamese subtitles over the captions"]
        notes += said
        if speed != 1.0:
            notes.append(f"Output speed {speed:g} times the source's")
        if mode == "subtitles":
            # Asked for: the source's sound, Vietnamese subtitles, no voice at all.
            recipe = load_recipe({**base, "subtitles": style})
            track = subtitle_track(
                [line.strip() for line in script.lines],
                [(s.start_ms, s.end_ms) for s in slots],
                recipe.subtitles,
                total_ms,
            )
            return self._request_edit(
                session, row, fence, recipe, track, None, "subs", None, notes, stats
            )

        # ---- voiced
        lines = [line.strip() for line in script.lines]
        clips = [self._speak(session, row, fence, line, folder) for line in lines]
        give = {
            "max_early_ms": self.settings.studio_voice_max_early_ms,
            "max_late_ms": self.settings.studio_voice_max_late_ms,
            "wide_late_ms": self.settings.studio_voice_wide_late_ms,
            "top_speed": self.settings.studio_voice_top_speed,
        }
        # The lightest measure that is enough: in place, moved, later, faster (`voice.place`).
        placed, step = voice.place(slots, [wav_ms(c) for c in clips], total_ms, **give)
        long = voice.overruns(placed)
        rewritten: set[int] = set()
        rounds = 0
        while long and rounds < MAX_REWRITES:
            # Shorter words for the lines that ran long, as near the meaning as fits (owner,
            # 2026-12-10). The limit is measured: how fast this voice spoke this very line, and
            # how much time the line has at the top speed-up.
            rounds += 1
            limits = list(budgets)
            for n in long:
                line, clip = lines[n - 1], clips[n - 1]
                per_char = wav_ms(clip) / max(len(line), 1)
                fits = int(rooms[n - 1] * voice.MAX_SPEED / per_char * 0.92)
                limits[n - 1] = max(4, min(len(line) - 1, fits))
            if self._stopped(session, row):
                break
            shorter = self._script_whole(
                session,
                row,
                p.ScriptRequest(
                    phrases=phrases,
                    budgets=tuple(limits),
                    title=ask.title,
                    description=ask.description,
                    hashtags=ask.hashtags,
                    shorten=tuple(long),
                    previous=tuple(lines),
                    job=ask.job,
                ),
                key_of("script-shorter", script_key, rounds, long, [lines[n - 1] for n in long]),
                None,
            )
            if shorter is None:
                break
            fresh = [
                new.strip() if n in long else old
                for n, (old, new) in enumerate(zip(lines, shorter.lines, strict=True), 1)
            ]
            # A line the writer left as it was is not counted as shortened.
            rewritten.update(n for n in long if fresh[n - 1] != lines[n - 1])
            lines = fresh
            clips = [self._speak(session, row, fence, line, folder) for line in lines]
            placed, step = voice.place(slots, [wav_ms(c) for c in clips], total_ms, **give)
            long = voice.overruns(placed)
        stats["shortened"] = len(rewritten)
        stats["rewrite_rounds"] = rounds
        # Lines no measure fits (owner, 2026-12-15): a person is asked before any line loses
        # its voice, and the other lines never lose theirs because of these. Once they said
        # yes, the lines are left unspoken and keep their subtitles.
        unspoken: set[int] = set()
        if long:
            if not (row.options or {}).get(UNSPOKEN_OK):
                raise LinesDecisionNeeded(
                    [
                        {
                            "number": n,
                            "text": lines[n - 1][:300],
                            "source": phrases[n - 1].text[:300],
                            "start_ms": slots[n - 1].start_ms,
                            "end_ms": slots[n - 1].end_ms,
                        }
                        for n in sorted(long)
                    ]
                )
            unspoken, long = set(long), []
        while True:
            if not unspoken:
                break
            # What is not spoken takes no room: the lines around it are placed again.
            placed, step = voice.place(
                slots, [wav_ms(c) for c in clips], total_ms, skip=unspoken, **give
            )
            still = {n for n in voice.overruns(placed) if n not in unspoken}
            if not still:
                break
            unspoken |= still  # agreed to by the same yes: these fit nowhere either
        stats["unspoken"] = len(unspoken)
        if unspoken:
            notes.append(
                f"{len(unspoken)} line(s) left unspoken, as agreed: no words fit their time "
                f"(line {', '.join(str(n) for n in sorted(unspoken))}); their subtitles show"
            )
        stats.update(
            lines=len(lines),
            sped_up=sum(item.speed > 1.0 for item in placed),
            fastest=max((item.speed for item in placed), default=1.0),
            borrowed=sum(item.borrowed_ms > 0 for item in placed),
            voice_step=step,
            faster=sum(item.speed > voice.MAX_SPEED for item in placed),
            moved=sum(item.shift_ms != 0 for item in placed),
            latest_ms=max((item.shift_ms for item in placed), default=0),
            earliest_ms=min((item.shift_ms for item in placed), default=0),
            voice=self.settings.studio_voice,
        )
        if not long and step in ("later", "faster"):
            # Said to the reviewer: worth a listen where the heavier measures were used.
            said_faster = (
                f", and {stats['faster']} line(s) are spoken up to "
                f"{stats['fastest']:g} times faster"
                if stats["faster"]
                else ""
            )
            notes.append(
                "To keep every line spoken, the voice begins up to "
                f"{max(stats['latest_ms'], 0) / 1000:.1f} s after the picture{said_faster}"
            )
        self._stage(session, row, fence, Stage.VOICED, stats)

        # ---- mixed
        said = [n for n in range(1, len(lines) + 1) if n not in unspoken]
        said_clips = [clips[n - 1] for n in said]
        said_placed = [placed[n - 1] for n in said]
        track_key = key_of(
            "voice-track",
            [storage.sha256(c, lambda: None) for c in said_clips],
            [(i.start_ms, i.speed) for i in said_placed],
            total_ms,
        )
        voice_row = self._artifact(session, row, StudioArtifactKind.VOICE_TRACK, track_key)
        if voice_row is None:
            mixed = folder / "voice.wav"
            self._mix(said_clips, said_placed, total_ms, mixed, folder, fence)
            stats["voice_parts"] = -(-len(said_clips) // voice.MIX_PART)
            voice_row = self._put_file(
                session,
                row,
                StudioArtifactKind.VOICE_TRACK,
                track_key,
                mixed,
                ".wav",
                {"lines": len(said_clips), "duration_ms": total_ms},
            )
        self._stage(session, row, fence, Stage.MIXED, stats)

        # ---- requested
        sound: dict[str, Any] = {"original": "mute", "voice": {"mode": "track"}}
        if mode == "voiceover":
            # The source keeps its sound, quieter, and the Vietnamese voice is laid over it.
            measured = (
                loudness(self.settings, path),
                loudness(self.settings, self.registry.studio.resolve(voice_row.relative_path)),
            )
            under, over = balance(*measured)
            stats.update(original_lufs=measured[0], voice_lufs=measured[1])
            sound = {
                "original": "keep",
                "original_gain_db": under,
                "voice": {"mode": "track", "gain_db": over},
            }
        recipe = load_recipe({**base, "subtitles": style, "audio": sound})
        spans = [
            # An unspoken line's subtitle shows for as long as the source said it.
            (slot.start_ms, slot.end_ms)
            if number in unspoken
            else (item.start_ms, item.start_ms + item.length_ms)
            for number, (slot, item) in enumerate(zip(slots, placed, strict=True), 1)
        ]
        track = subtitle_track(lines, spans, recipe.subtitles, total_ms)
        kind = "over" if mode == "voiceover" else "dub"
        self._request_edit(session, row, fence, recipe, track, voice_row, kind, None, notes, stats)
        return None

    # ------------------------------------------------------------------- pieces
    def _frames(self, path: Path, total_ms: int, folder: Path) -> tuple[bytes, ...]:
        """A few small frames for the script writer to see what is on screen."""
        count, name, size = FRAMES, "frame", "scale=512:-2"
        frames = []
        for index in range(count):
            at = total_ms * (index + 1) / (count + 1) / 1000
            target = folder / f"{name}-{index}.jpg"
            done = subprocess.run(  # noqa: S603 - fixed argv
                [
                    self.settings.media_ffmpeg_path,
                    *("-nostdin", "-hide_banner", "-loglevel", "error", "-y"),
                    *("-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1"),
                    *("-vf", size, "-q:v", "6", str(target)),
                ],
                capture_output=True,
                timeout=120,
                check=False,
                stdin=subprocess.DEVNULL,
            )
            if done.returncode == 0 and target.is_file():
                frames.append(target.read_bytes())
        return tuple(frames)

    def _look(
        self,
        session: Session,
        row: StudioLocalization,
        fence: _Fence,
        path: Path,
        total_ms: int,
        folder: Path,
        content_hash: str,
    ) -> tuple[Region, ...]:
        """The places of the source's frame to blur, from their artifact or found now: the
        reader finds Chinese text in sampled frames, the writer says what each place is."""
        reader, writer = self.providers.reader, self.providers.writer
        if reader is None:
            return ()
        key = key_of(
            "look",
            content_hash,
            reader.name,
            reader.model,
            writer.name,
            writer.model,
            p.LOOK_VERSION,
        )
        # Kept with the scripts: it is the same writer's reading of the same video.
        data = self._json(session, row, StudioArtifactKind.SCRIPT, key)
        if data is not None:
            return tuple(Region.from_json(item) for item in data.get("regions", []))
        frames = self._samples(path, total_ms, folder)
        with self._call(row, "read", reader.name, reader.model, key) as call:
            found = reader.read(frames)
            call["units"] = {"frames": len(frames)}
        self._beat(fence)
        places = screen_text.places_of(found)
        regions: tuple[Region, ...] = ()
        if places:
            # A few frames in which the busiest places show, for the writer to see them.
            shown = [f for f, items in zip(frames, found, strict=True) if items] or frames
            picked = shown[:: max(1, len(shown) // p.MAX_LOOK_FRAMES)][: p.MAX_LOOK_FRAMES]
            ask = p.LookRequest(
                tuple(places),
                tuple(f.read_bytes() for f in picked),
                job=(str(row.id), fence.worker_id, fence.attempt),
            )
            look = None
            for attempt in (1, 2):
                with self._call(row, "look", writer.name, writer.model, key) as call:
                    look = writer.look(ask)
                    call["units"] = {
                        "input_tokens": look.input_tokens,
                        "output_tokens": look.output_tokens,
                    }
                    call["cost_micro_usd"] = round(
                        look.input_tokens * self.settings.studio_script_input_micro_usd_per_token
                        + look.output_tokens
                        * self.settings.studio_script_output_micro_usd_per_token
                    )
                problems = p.check_look(look, ask)
                if not problems:
                    break
                log.warning("studio.localize.look_refused", attempt=attempt, problems=problems[:5])
                look = None
            if look is None:
                raise LocalizeError(
                    "look_failed", "The text on screen could not be sorted", retry=True
                )
            regions = screen_text.regions_of(places, list(look.kinds), total_ms)
        self._put_json(
            session,
            row,
            StudioArtifactKind.SCRIPT,
            key,
            {
                "places": [place.to_json() for place in places],
                "regions": [region.to_json() for region in regions],
            },
        )
        return regions

    def _samples(self, path: Path, total_ms: int, folder: Path) -> list[Path]:
        """Frames spread over the whole video, in one pass, for the reader."""
        seconds = total_ms / 1000
        count = int(min(LOOK_FRAMES[1], max(LOOK_FRAMES[0], seconds * LOOK_PER_SECOND)))
        target = folder / "look"
        target.mkdir(exist_ok=True)
        done = subprocess.run(  # noqa: S603 - fixed argv
            [
                self.settings.media_ffmpeg_path,
                *("-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path)),
                *(
                    "-an",
                    "-vf",
                    f"fps={count}/{seconds:.3f},scale=960:960:force_original_aspect_ratio=decrease",
                ),
                *("-frames:v", str(count), "-q:v", "4", str(target / "%04d.jpg")),
            ],
            capture_output=True,
            timeout=900,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", "replace").strip()[-400:]
            raise FfmpegError("ffmpeg_failed", tail or "ffmpeg failed")
        return sorted(target.glob("*.jpg"))

    def _script(
        self, session: Session, row: StudioLocalization, ask: p.ScriptRequest, key: str
    ) -> p.Script | None:
        """The script for this request, from its artifact or the writer. A script that breaks
        the rules is asked for once more, then given up (None)."""
        data = self._json(session, row, StudioArtifactKind.SCRIPT, key)
        if data is not None:
            return p.Script.from_json(data)
        writer = self.providers.writer
        for attempt in (1, 2):
            self._afford(
                session,
                row,
                p.estimate_request_micro_usd(
                    len(ask.phrases),
                    self.settings.studio_script_input_micro_usd_per_token,
                    self.settings.studio_script_output_micro_usd_per_token,
                ),
            )
            with self._call(row, "script", writer.name, writer.model, key) as call:
                script = writer.write(ask)
                call["units"] = {
                    "input_tokens": script.input_tokens,
                    "output_tokens": script.output_tokens,
                }
                call["cost_micro_usd"] = round(
                    script.input_tokens * self.settings.studio_script_input_micro_usd_per_token
                    + script.output_tokens * self.settings.studio_script_output_micro_usd_per_token
                )
            problems = p.check_script(script, ask)
            if not problems:
                self._put_json(session, row, StudioArtifactKind.SCRIPT, key, script.to_json())
                return script
            log.warning("studio.localize.script_refused", attempt=attempt, problems=problems[:5])
        # A rewrite that made most lines shorter and left a stubborn one as it was is still
        # worth having: refusing it whole cost two videos their voice (production,
        # 2026-12-15: five of six lines shortened, all six thrown away). The lines that did
        # not get shorter keep their old words; the caller measures them again.
        if ask.shorten and problems and all(p.NOT_SHORTER in problem for problem in problems):
            kept = p.keep_unshortened(script, ask)
            self._put_json(session, row, StudioArtifactKind.SCRIPT, key, kept.to_json())
            return kept
        return None

    def _script_whole(
        self,
        session: Session,
        row: StudioLocalization,
        ask: p.ScriptRequest,
        key: str,
        stats: dict[str, Any] | None,
    ) -> p.Script | None:
        """The script of every phrase, however many: one request while they fit in one
        (the same key as ever, so what was written before is found again), else in parts of
        `SCRIPT_PART` phrases, each kept on its own so a crash loses one part at most. A part
        that has nothing to shorten in a rewrite is not asked for."""
        count = len(ask.phrases)
        if count <= p.SCRIPT_PART:
            if stats is not None:
                stats["script_parts"] = 1
            return self._script(session, row, ask, key)
        bounds = [(a, min(a + p.SCRIPT_PART, count)) for a in range(0, count, p.SCRIPT_PART)]
        if stats is not None:
            stats["script_parts"] = len(bounds)
        lines: list[str] = []
        omitted: list[str] = []
        notes: list[str] = []
        first: p.Script | None = None
        tokens = [0, 0]
        for index, (a, b) in enumerate(bounds):
            shorten = tuple(n - a for n in ask.shorten if a < n <= b)
            if ask.shorten and not shorten:
                lines += list(ask.previous[a:b])
                continue
            if self._stopped(session, row):
                return None
            part = self._script(
                session,
                row,
                dataclasses.replace(
                    ask,
                    phrases=ask.phrases[a:b],
                    budgets=ask.budgets[a:b],
                    # The frames show what kind of video it is: the first part asks.
                    frames_jpeg=ask.frames_jpeg if index == 0 else (),
                    shorten=shorten,
                    previous=ask.previous[a:b],
                ),
                key_of(key, "part", index, len(bounds), p.SCRIPT_PART),
            )
            if part is None:
                return None
            first = first or part
            lines += list(part.lines)
            omitted += [item for item in part.omitted if item not in omitted]
            notes += [note for note in part.notes if note not in notes]
            tokens[0] += part.input_tokens
            tokens[1] += part.output_tokens
        if first is None:  # a rewrite that named no line
            return None
        return dataclasses.replace(
            first,
            lines=tuple(lines),
            omitted=tuple(omitted),
            notes=tuple(notes),
            input_tokens=tokens[0],
            output_tokens=tokens[1],
        )

    def _afford(self, session: Session, row: StudioLocalization, next_micro_usd: int) -> None:
        """May the next thing be paid for? Not past the limit of one video, or past what a
        person approved for this one, without asking: then the job waits for an answer,
        with what the whole video is expected to cost."""
        spent = self._cost(session, row)
        ceiling = (
            row.cost_approved_micro_usd
            if row.cost_approved_micro_usd is not None
            else self.settings.studio_localization_max_cost_micro_usd
        )
        if spent + next_micro_usd > ceiling:
            raise CostApprovalNeeded(max(getattr(self, "_expected", 0), spent + next_micro_usd))

    def _script_started(
        self, session: Session, row: StudioLocalization, key: str, count: int
    ) -> bool:
        """Is this script, or the first part of it, already written and kept?"""
        if count > p.SCRIPT_PART:
            key = key_of(key, "part", 0, -(-count // p.SCRIPT_PART), p.SCRIPT_PART)
        return self._artifact(session, row, StudioArtifactKind.SCRIPT, key) is not None

    def _stopped(self, session: Session, row: StudioLocalization) -> bool:
        """Has this video cost so much that nothing more is paid for on it?"""
        stop = self.settings.studio_localization_stop_cost_micro_usd
        return bool(stop) and self._cost(session, row) > stop

    def _stop_note(self) -> str:
        stop = self.settings.studio_localization_stop_cost_micro_usd
        return f"Stopped at {stop / 1e6:.2f} USD: nothing more is paid for on one video"

    def _mix(
        self,
        clips: list[Path],
        placed: list[voice.Placement],
        total_ms: int,
        target: Path,
        folder: Path,
        fence: _Fence,
    ) -> None:
        """The spoken lines on one track as long as the video. More lines than one command
        mixes are mixed `MIX_PART` at a time into tracks of the same length, and those into
        one."""
        if len(clips) <= voice.MAX_LINES:
            self._run(voice.mix_args(self.settings, clips, placed, total_ms, target), fence)
            return
        parts: list[Path] = []
        for start in range(0, len(clips), voice.MIX_PART):
            part = folder / f"voice-part-{len(parts):03d}.wav"
            chunk = slice(start, start + voice.MIX_PART)
            self._run(
                voice.mix_args(self.settings, clips[chunk], placed[chunk], total_ms, part), fence
            )
            parts.append(part)
        whole = voice.Placement(start_ms=0, speed=1.0, length_ms=total_ms, fits=True, borrowed_ms=0)
        self._run(
            voice.mix_args(self.settings, parts, [whole] * len(parts), total_ms, target), fence
        )
        for part in parts:
            part.unlink(missing_ok=True)

    def _speak(
        self, session: Session, row: StudioLocalization, fence: _Fence, line: str, folder: Path
    ) -> Path:
        """One spoken line. The same words in the same voice are spoken once per workspace:
        the voice does not say a line the same way twice, so what exists is what is used."""
        speaker = self.providers.speaker
        name = self.settings.studio_voice
        key = key_of("voice-line", line, name, speaker.name, speaker.model, p.ADAPTER_VERSION)
        found = self._artifact(session, row, StudioArtifactKind.VOICE_LINE, key)
        if found is None:
            local = folder / f"line-{key[:16]}.wav"
            with self._call(row, "voice", speaker.name, speaker.model, key) as call:
                speaker.speak(line, name, local)
                call["units"] = {"characters": len(line)}
            found = self._put_file(
                session, row, StudioArtifactKind.VOICE_LINE, key, local, ".wav", {"voice": name}
            )
        self._beat(fence)
        return self.registry.studio.resolve(found.relative_path)

    def _request_edit(
        self,
        session: Session,
        row: StudioLocalization,
        fence: _Fence,
        recipe,
        track: SubtitleTrack | None,
        voice_row: StudioArtifact | None,
        kind: str,
        reason: str | None,
        notes: list[str],
        stats: dict[str, Any],
    ) -> None:
        if track is not None and not track.cues:
            track = None
        cost, limit = self._cost(session, row), self.settings.studio_localization_max_cost_micro_usd
        if cost > limit and reason != "over_budget":
            # Told, not stopped (owner, 2026-12-14). The API says the same from the amounts.
            said = f"Cost {cost / 1e6:.2f} USD: over the {limit / 1e6:.2f} USD of one video"
            notes = [said, *notes]
        if track is None and recipe.subtitles.enabled and voice_row is None and kind == "subs":
            raise LocalizeError("no_lines", "There was nothing to show or say", retry=False)
        edit, _ = edits.request(
            session,
            self.settings,
            row.source,
            recipe,
            track,
            origin=StudioEditOrigin.AUTO,
            request_key=edit_key(row, kind),
            voice=voice_row,
        )
        session.flush()
        self._fenced(
            session,
            fence,
            stage=Stage.REQUESTED,
            edit_id=edit.id,
            reason=reason,
            notes=[self.redactor.message(note, limit=300) for note in notes][:40],
            stats=dict(stats),
            heartbeat_at=func.clock_timestamp(),
        )
        session.commit()
        log.info("studio.localize.requested", id=str(row.id), kind=kind, reason=reason)

    # ---------------------------------------------------------------- artifacts
    def _artifact(
        self, session: Session, row: StudioLocalization, kind: StudioArtifactKind, key: str
    ) -> StudioArtifact | None:
        found = session.scalar(
            select(StudioArtifact).where(
                StudioArtifact.workspace_id == row.workspace_id,
                StudioArtifact.kind == kind,
                StudioArtifact.input_key == key,
            )
        )
        if found is None:
            return None
        path = self.registry.studio.resolve(found.relative_path)
        if not path.is_file() or path.stat().st_size != found.file_size:
            session.delete(found)  # its file is gone: the work is done again
            session.commit()
            return None
        return found

    def _json(self, session, row, kind: StudioArtifactKind, key: str) -> dict[str, Any] | None:
        found = self._artifact(session, row, kind, key)
        if found is None:
            return None
        return json.loads(self.registry.studio.resolve(found.relative_path).read_text("utf-8"))

    def _put_json(self, session, row, kind: StudioArtifactKind, key: str, data: dict) -> None:
        local = (
            edits.work_folder(self.settings, row.id).with_name(f"studio-localize-{row.id.hex}")
            / f"{kind.value}-{key[:16]}.json"
        )
        local.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        self._put_file(session, row, kind, key, local, ".json", {})

    def _put_file(
        self,
        session: Session,
        row: StudioLocalization,
        kind: StudioArtifactKind,
        key: str,
        local: Path,
        suffix: str,
        meta: dict[str, Any],
    ) -> StudioArtifact:
        relative = artifact_path(row.source_asset_id, kind, key, suffix)
        digest = storage.sha256(local, lambda: None)
        storage.publish(
            local,
            self.registry.studio.resolve(relative),
            digest,
            token=uuid.uuid4().hex[:12],
            still_ours=lambda: None,
            beat=lambda: None,
        )
        artifact = StudioArtifact(
            organization_id=row.organization_id,
            workspace_id=row.workspace_id,
            kind=kind,
            input_key=key,
            relative_path=relative,
            file_size=local.stat().st_size,
            content_hash=digest,
            meta={**meta, "localization_id": str(row.id)},
        )
        try:
            with session.begin_nested():
                session.add(artifact)
                session.flush()
        except IntegrityError:  # another job of this workspace made the same thing meanwhile
            artifact = session.scalars(
                select(StudioArtifact).where(
                    StudioArtifact.workspace_id == row.workspace_id,
                    StudioArtifact.kind == kind,
                    StudioArtifact.input_key == key,
                )
            ).one()
        session.commit()
        return artifact

    # ------------------------------------------------------------ provider calls
    def _call(self, row: StudioLocalization, stage: str, provider: str, model: str, key: str):
        return _Call(self, row, stage, provider, model, key)

    def _cost(self, session: Session, row: StudioLocalization) -> int:
        return int(
            session.scalar(
                select(func.coalesce(func.sum(StudioProviderCall.cost_micro_usd), 0)).where(
                    StudioProviderCall.localization_id == row.id
                )
            )
            or 0
        )

    # ------------------------------------------------------------------ progress
    def _run(self, args: list[str], fence: _Fence) -> None:
        done = subprocess.run(  # noqa: S603 - argv built by voice.mix_args
            args, capture_output=True, timeout=900, check=False, stdin=subprocess.DEVNULL
        )
        if done.returncode != 0:
            tail = done.stderr.decode("utf-8", "replace").strip()[-400:]
            raise FfmpegError("ffmpeg_failed", tail or "ffmpeg failed")
        self._beat(fence)

    def _stage(
        self, session: Session, row: StudioLocalization, fence: _Fence, stage, stats: dict
    ) -> None:
        self._fenced(
            session, fence, stage=stage, stats=dict(stats), heartbeat_at=func.clock_timestamp()
        )
        session.commit()
        cancelled = session.scalar(
            select(StudioLocalization.cancel_requested).where(StudioLocalization.id == fence.row_id)
        )
        session.commit()
        if self.after_stage is not None:
            self.after_stage(stage)
        if cancelled:
            raise LocalizeCancelled

    def _beat(self, fence: _Fence) -> None:
        now = time.monotonic()
        if now - self._last_try < self.settings.studio_heartbeat_seconds:
            return
        self._last_try = now
        with self.session_factory() as session:
            self._fenced(session, fence, heartbeat_at=func.clock_timestamp())
            if self.on_beat is not None:
                self.on_beat(session)
            session.commit()

    def _fenced(self, session: Session, fence: _Fence, **values: Any) -> None:
        done = session.execute(
            update(StudioLocalization)
            .where(*fence.clauses())
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if done.rowcount != 1:
            raise LocalizeAborted

    def _mine(self, session: Session, fence: _Fence) -> StudioLocalization | None:
        row = session.get(StudioLocalization, fence.row_id, populate_existing=True)
        if (
            row is None
            or row.worker_id != fence.worker_id
            or row.attempt != fence.attempt
            or row.state != State.PROCESSING
        ):
            return None
        return row

    def _end(self, session: Session, fence: _Fence, state, code: str, message: str) -> None:
        row = self._mine(session, fence)
        if row is None:
            return
        row.state, row.finished_at, row.next_attempt_at = state, db_now(session), None
        row.error_code, row.error = code, message
        session.commit()

    def _ask_approval(self, session: Session, fence: _Fence, estimate_micro_usd: int) -> None:
        """Stop here and wait for a person: nothing more is paid for until they approve.
        What was made so far is kept and used again when they do. Not a failed attempt."""
        row = self._mine(session, fence)
        if row is None:
            return
        row.state, row.next_attempt_at = State.AWAITING_APPROVAL, None
        row.finished_at = None
        row.error_code = row.error = None
        row.stats = {**(row.stats or {}), "cost_estimate_micro_usd": int(estimate_micro_usd)}
        session.commit()
        log.info(
            "studio.localize.awaiting_approval", id=str(row.id), estimate=int(estimate_micro_usd)
        )

    def _ask_lines(self, session: Session, fence: _Fence, lines: list[dict[str, Any]]) -> None:
        """Stop here and wait for a person: these lines cannot be spoken, and they say
        whether the video is finished without them. What was made is kept. Not a failure."""
        row = self._mine(session, fence)
        if row is None:
            return
        row.state, row.next_attempt_at = State.AWAITING_APPROVAL, None
        row.finished_at = None
        row.error_code = row.error = None
        row.stats = {**(row.stats or {}), LINES_QUESTION: lines}
        session.commit()
        log.info("studio.localize.awaiting_lines", id=str(row.id), lines=len(lines))

    def _fail(self, session: Session, fence: _Fence, exc: LocalizeError) -> None:
        row = self._mine(session, fence)
        if row is None:
            return
        message = self.redactor.message(exc.message, limit=1000)
        again = exc.retry and row.attempt < row.max_attempts
        now = db_now(session)
        row.state = State.WAITING if again else State.FAILED
        row.next_attempt_at = now + scan_retry_backoff(row.attempt) if again else None
        row.finished_at = None if again else now
        row.error_code, row.error = exc.code, message
        session.commit()
        log.warning("studio.localize.failed", id=str(row.id), code=exc.code, retry=again)


class _Call:
    """One provider request on record: `started` before it is made, settled after. A crash in
    between leaves `started`, which reads as "possibly charged"."""

    def __init__(self, owner: Localizer, row, stage: str, provider: str, model: str, key: str):
        self.owner, self.values = owner, {"units": {}, "cost_micro_usd": 0}
        with owner.session_factory() as session:
            call = StudioProviderCall(
                organization_id=row.organization_id,
                localization_id=row.id,
                stage=stage,
                provider=provider,
                model=model,
                input_key=key,
                status=StudioProviderCallStatus.STARTED,
            )
            session.add(call)
            session.commit()
            self.call_id, self.row_id = call.id, row.id

    def __enter__(self) -> dict[str, Any]:
        return self.values

    def __exit__(self, kind, exc, _tb) -> None:
        with self.owner.session_factory() as session:
            call = session.get(StudioProviderCall, self.call_id)
            call.status = (
                StudioProviderCallStatus.SUCCEEDED
                if exc is None
                else StudioProviderCallStatus.FAILED
            )
            call.units = dict(self.values.get("units") or {})
            call.cost_micro_usd = int(self.values.get("cost_micro_usd") or 0)
            call.error = None if exc is None else f"{kind.__name__}: {exc}"[:500]
            call.finished_at = db_now(session)
            if call.cost_micro_usd:
                session.execute(
                    update(StudioLocalization)
                    .where(StudioLocalization.id == self.row_id)
                    .values(cost_micro_usd=StudioLocalization.cost_micro_usd + call.cost_micro_usd)
                )
            session.commit()


# ------------------------------------------------- the script, written on the server


class ScriptRefused(Exception):  # noqa: N818 - a refusal, not a fault
    def __init__(self, code: str, message: str, *, retry: bool = False) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


def look_for(
    session: Session,
    row_id: uuid.UUID,
    organization_id: uuid.UUID,
    ask: p.LookRequest,
    writer: p.ScriptWriter,
) -> p.Look:
    """As `write_script_for`: the server looks at frames only for a localization the asking
    worker is running now."""
    row = session.scalar(
        select(StudioLocalization).where(
            StudioLocalization.id == row_id, StudioLocalization.organization_id == organization_id
        )
    )
    if row is None:
        raise ScriptRefused("localization_not_found", "Localization not found")
    worker_id, attempt = (ask.job or ("", "", 0))[1:]
    mine = (row.worker_id, row.attempt) == (worker_id, attempt)
    if row.state != State.PROCESSING or row.edit_id is not None or not mine:
        raise ScriptRefused("not_your_localization", "This localization is not yours to look at")
    if not ask.places:
        raise ScriptRefused("request_invalid", "At least one place")
    try:
        return writer.look(ask)
    except p.ProviderError as exc:
        raise ScriptRefused(exc.code, exc.message, retry=exc.retry) from exc


def write_script_for(
    session: Session,
    row_id: uuid.UUID,
    organization_id: uuid.UUID,
    ask: p.ScriptRequest,
    writer: p.ScriptWriter,
) -> p.Script:
    """A worker on another machine asks the server to write its script (ADR 0022). Only for a
    localization that worker is running now, so the server's key serves claimed work only."""
    row = session.scalar(
        select(StudioLocalization).where(
            StudioLocalization.id == row_id, StudioLocalization.organization_id == organization_id
        )
    )
    if row is None:
        raise ScriptRefused("localization_not_found", "Localization not found")
    worker_id, attempt = (ask.job or ("", "", 0))[1:]
    mine = (row.worker_id, row.attempt) == (worker_id, attempt)
    if row.state != State.PROCESSING or row.edit_id is not None or not mine:
        raise ScriptRefused("not_your_localization", "This localization is not yours to script")
    if not ask.phrases or len(ask.phrases) != len(ask.budgets):
        raise ScriptRefused("request_invalid", "One budget for each phrase, at least one")
    if not ask.shorten:
        ask = dataclasses.replace(ask, content_types=content_type_names(session, organization_id))
    try:
        return writer.write(ask)
    except p.ProviderError as exc:
        raise ScriptRefused(exc.code, exc.message, retry=exc.retry) from exc


# ---------------------------------------------------------------------------------- reads


def states_of(session: Session, source_ids: list[uuid.UUID]) -> dict[uuid.UUID, str]:
    """The state of each source's Vietnamese version under the current policy, in one query."""
    if not source_ids:
        return {}
    rows = session.execute(
        select(StudioLocalization.source_asset_id, StudioLocalization.state).where(
            StudioLocalization.source_asset_id.in_(source_ids),
            StudioLocalization.policy_version == POLICY_VERSION,
        )
    )
    return {source_id: state.value for source_id, state in rows}


def get_row(session: Session, actor, row_id: uuid.UUID) -> StudioLocalization:
    from affilio.modules.studio.service import _get

    return _get(session, actor, StudioLocalization, row_id, "Localization")


def list_rows(
    session: Session,
    actor,
    workspace_id: uuid.UUID,
    *,
    attention_only: bool = False,
    limit: int = 100,
) -> list[StudioLocalization]:
    from affilio.modules.studio.service import _scoped

    stmt = _scoped(session, actor, StudioLocalization, workspace_id).options(
        selectinload(StudioLocalization.edit),
        selectinload(StudioLocalization.source).selectinload(StudioAsset.media_asset),
    )
    if attention_only:
        stmt = stmt.where(
            StudioLocalization.state.in_(
                [State.NEEDS_ATTENTION, State.FAILED, State.AWAITING_APPROVAL]
            )
        )
    return list(session.scalars(stmt.order_by(StudioLocalization.created_at.desc()).limit(limit)))


def estimate_of(row: StudioLocalization) -> int:
    """What the worker expected this video to cost when it stopped to ask."""
    return int((row.stats or {}).get("cost_estimate_micro_usd") or 0)


class ApprovalRefused(ValueError):  # noqa: N818
    """Why an estimate cannot be approved; `code` is what the API says."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# With no stop set on the server, "whatever it costs" still needs a number to compare with.
NO_CEILING_MICRO_USD = 10**12


def approve_cost(
    session: Session,
    settings: Settings,
    row: StudioLocalization,
    user_id: uuid.UUID | None,
    *,
    any_cost: bool = False,
) -> StudioLocalization:
    """A person allows this video to cost what was estimated, with headroom because it is
    an estimate, and it goes back into the queue. With `any_cost` they allow whatever it
    comes to instead, so it is not asked about again. Either way never above the amount
    at which the server stops a video: that is changed on the server, not here."""
    row = session.scalars(
        select(StudioLocalization).where(StudioLocalization.id == row.id).with_for_update()
    ).one()
    if row.state != State.AWAITING_APPROVAL or lines_question(row):
        raise ApprovalRefused("not_awaiting_approval", "This video is not waiting for approval")
    estimate = estimate_of(row)
    if estimate <= 0:
        raise ApprovalRefused("no_estimate", "There is no estimate to approve")
    ceiling = NO_CEILING_MICRO_USD if any_cost else round(estimate * p.APPROVAL_HEADROOM)
    stop = settings.studio_localization_stop_cost_micro_usd
    if stop and estimate > stop:
        raise ApprovalRefused(
            "over_server_stop",
            f"The estimate is over the {stop / 1e6:.2f} USD at which the server stops a video",
        )
    now = db_now(session)
    row.cost_approved_micro_usd = min(ceiling, stop) if stop else ceiling
    row.cost_approved_by_user_id, row.cost_approved_at = user_id, now
    row.state, row.attempt = State.WAITING, 0
    row.queued_at = row.next_attempt_at = now
    row.cancel_requested = False
    session.flush()
    return row


def lines_question(row: StudioLocalization) -> list[dict[str, Any]]:
    """The lines a person is being asked about, or none."""
    if row.state != State.AWAITING_APPROVAL:
        return []
    asked = (row.stats or {}).get(LINES_QUESTION)
    return list(asked) if isinstance(asked, list) else []


def approve_unspoken(session: Session, row: StudioLocalization) -> StudioLocalization:
    """A person agrees that the lines asked about are left unspoken (their subtitles stay)
    and the video is finished with every other line spoken. It goes back into the queue;
    what was already made is used again."""
    row = session.scalars(
        select(StudioLocalization).where(StudioLocalization.id == row.id).with_for_update()
    ).one()
    if not lines_question(row):
        raise ApprovalRefused("not_awaiting_lines", "This video is not asking about any line")
    now = db_now(session)
    row.options = {**(row.options or {}), UNSPOKEN_OK: True}
    row.stats = {k: v for k, v in (row.stats or {}).items() if k != LINES_QUESTION}
    row.state, row.attempt = State.WAITING, 0
    row.queued_at = row.next_attempt_at = now
    row.cancel_requested = False
    session.flush()
    return row


def _cut_summary(
    session: Session, settings: Settings, row: StudioLocalization
) -> dict[str, Any] | None:
    from affilio.modules.studio import cut_plans  # a later layer of the same module

    return cut_plans.summary(session, settings, row)


def notices_of(row: StudioLocalization, settings: Settings) -> list[dict[str, Any]]:
    """What a person should be told about this version even when it turned out well: it cost
    more than one video is meant to, or it was long. Read from the amounts on the row, so
    it is also said of versions made before this existed."""
    out: list[dict[str, Any]] = []
    limit = settings.studio_localization_max_cost_micro_usd
    asked = lines_question(row)
    if asked:
        out.append({"code": "lines_approval", "lines": asked})
    elif row.state == State.AWAITING_APPROVAL:
        out.append(
            {
                "code": "cost_approval",
                "cost_micro_usd": row.cost_micro_usd,
                "estimate_micro_usd": estimate_of(row),
                "limit_micro_usd": limit,
                # The most "whatever it costs" can mean; None: the server sets no stop.
                "stop_micro_usd": settings.studio_localization_stop_cost_micro_usd or None,
            }
        )
    if row.cost_micro_usd > limit:
        out.append(
            {
                "code": "over_cost_limit",
                "cost_micro_usd": row.cost_micro_usd,
                "limit_micro_usd": limit,
            }
        )
    stats = row.stats or {}
    parts = int(stats.get("script_parts") or 1)
    if parts > 1:
        out.append(
            {
                "code": "long_video",
                "parts": parts,
                "phrases": int(stats.get("phrases") or 0),
                "duration_ms": int(stats.get("duration_ms") or 0),
            }
        )
    return out


def response(
    session: Session, settings: Settings, row: StudioLocalization, *, calls: bool = False
) -> dict[str, Any]:
    edit = row.edit
    out: dict[str, Any] = {
        "id": row.id,
        "workspace_id": row.workspace_id,
        "source_id": row.source_asset_id,
        "source_title": row.source.media_asset.title,
        "source_seconds": row.source.media_asset.duration_seconds,
        "state": row.state.value,
        "stage": row.stage.value,
        "reason": row.reason,
        "mode": options_of(row)[0],
        "speed": options_of(row)[1],
        "revision": row.revision,
        "notes": list(row.notes or []),
        "notices": notices_of(row, settings),
        "waiting_for_tomorrow": row.state == State.WAITING
        and row.started_at is None
        and waiting_for_tomorrow(
            session, row.organization_id, settings.studio_localization_daily_limit
        ),
        "attempt": row.attempt,
        "error_code": row.error_code,
        "error": row.error,
        "stats": dict(row.stats or {}),
        "cost_micro_usd": row.cost_micro_usd,
        "cost_estimate_micro_usd": estimate_of(row) or None,
        "cost_approved_micro_usd": row.cost_approved_micro_usd,
        "any_cost": is_any_cost(row, settings),
        "edit_id": row.edit_id,
        "edit_progress": edit.progress if edit is not None else None,
        "final_asset_id": edit.final_asset_id if edit is not None else None,
        "created_at": row.created_at,
        "finished_at": row.finished_at,
        "calls": [],
        "cut": _cut_summary(session, settings, row),
    }
    if calls:
        out["calls"] = [
            {
                "stage": call.stage,
                "provider": call.provider,
                "model": call.model,
                "status": call.status.value,
                "cost_micro_usd": call.cost_micro_usd,
            }
            for call in session.scalars(
                select(StudioProviderCall)
                .where(StudioProviderCall.localization_id == row.id)
                .order_by(StudioProviderCall.created_at)
            )
        ]
    return out
