"""Cut plans: a long Vietnamese version proposed as parts, confirmed, and cut (C1, ADR 0027).

One plan per localization and revision. It is asked for by a person, proposed by the writer
(the server's worker asks it, as it asks for categories), confirmed by a person or by the tick
"cut without asking", and then cut: one edit per part, rendered by the Studio worker like any
other edit. The arithmetic is in `cuts`; this module is the states, the writer and the rows.

Nothing is rendered before a plan is confirmed, and nothing is ever removed: the long version
stays, and a part is one more final awaiting review.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import structlog
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from affilio.core import llm
from affilio.core.config import Settings
from affilio.core.enums import (
    StudioCutState,
    StudioEditOrigin,
    StudioEditStatus,
    StudioLocalizationState,
    StudioProviderCallStatus,
)
from affilio.modules.ai import service as ai_service
from affilio.modules.studio import cuts, edits
from affilio.modules.studio.models import (
    StudioArtifact,
    StudioCutPlan,
    StudioEdit,
    StudioLocalization,
    StudioProviderCall,
)
from affilio.modules.studio.recipes import SubtitleTrack, load_recipe, load_track

log = structlog.get_logger("affilio.studio.cuts")

State = StudioCutState
CUTTABLE = frozenset({StudioLocalizationState.READY, StudioLocalizationState.NEEDS_ATTENTION})
LEASE = timedelta(minutes=10)  # a proposal that never came back is asked for again after this
MAX_ATTEMPTS = 3
# What one proposal costs in tokens, by the lines it reads. Not measured yet: sized from the
# script requests of ADR 0026 (a line with its time is about 30 tokens to read; the answer is
# a short list). Said as an estimate wherever it is shown.
ESTIMATE_INPUT_TOKENS = (700, 30)
ESTIMATE_OUTPUT_TOKENS = (300, 1)


class CutRefused(ValueError):  # noqa: N818
    """Why a cut cannot be asked for, changed or confirmed; `code` is what the API says."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------------------- writer


@dataclass(frozen=True, slots=True)
class CutRequest:
    lines: tuple[cuts.Line, ...]
    total_ms: int
    title: str
    reel_ms: int


@dataclass(frozen=True, slots=True)
class CutAnswer:
    starts: tuple[int, ...]  # the lines that open a part
    titles: dict[int, str]  # by opening line
    input_tokens: int = 0
    output_tokens: int = 0


class Cutter(Protocol):
    name: str
    model: str

    def cut(self, request: CutRequest) -> CutAnswer: ...


class CutterError(Exception):
    pass


CUT_PROMPT = """You divide a long video into parts that can each be watched on their own.

You get the lines spoken in the video, numbered, each with the time it starts. The video is \
often a compilation: several episodes or stories one after another.

Say at which lines a new part begins. Rules:
- A part is one episode or one story. Begin a part where an episode begins.
- An episode longer than {reel} seconds stays one part, unless it has a clear break inside \
(a new scene, a new topic, a "later that day"): then it may be two.
- Do not join two episodes, unless one of them is only a few seconds and cannot stand alone.
- Shorter than {reel} seconds is better when the story allows it. Never cut in the middle of \
a thought to get there.
- The first part begins at line 1. Parts are in order and together are the whole video.
- Give each part a short title in Vietnamese, of what happens in it, without a number.

Answer only with the list of parts."""

CUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["parts"],
    "properties": {
        "parts": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["first_line", "title"],
                "properties": {
                    "first_line": {"type": "integer"},
                    "title": {"type": "string"},
                },
            },
        }
    },
}


def _clock(ms: int) -> str:
    seconds = ms // 1000
    return f"{seconds // 60}:{seconds % 60:02d}"


def cut_content(request: CutRequest) -> str:
    listing = "\n".join(
        f"{n} [{_clock(line.start_ms)}] {line.text}" for n, line in enumerate(request.lines, 1)
    )
    return (
        f"Title of the video: {request.title}\n"
        f"Length: {_clock(request.total_ms)}\n"
        f"Lines ({len(request.lines)}):\n{listing}"
    )


def parse_answer(text: str) -> tuple[tuple[int, ...], dict[int, str]]:
    try:
        parts = json.loads(text)["parts"]
        starts = tuple(int(part["first_line"]) for part in parts)
        titles = {int(part["first_line"]): str(part.get("title") or "") for part in parts}
    except (ValueError, KeyError, TypeError) as exc:
        raise CutterError(f"not a list of parts: {exc}") from None
    return starts, titles


class ClaudeCutter:
    """The cut asked of the model chosen for the job, through `affilio.core.llm`."""

    name = "anthropic"
    CALL_TIMEOUT_SECONDS = 240.0

    def __init__(self, settings: Settings, choice: llm.Choice | None = None) -> None:
        self.choice = choice or llm.default_choice(settings, "cut")
        try:
            self._llm = llm.client_for(
                settings, self.choice, timeout=self.CALL_TIMEOUT_SECONDS, max_retries=1
            )
        except llm.LlmError as exc:
            raise CutterError(exc.message) from exc
        self.name = self.choice.provider
        self.model = self.choice.model

    def cut(self, request: CutRequest) -> CutAnswer:
        try:
            answer = self._llm.ask(
                self.model,
                llm.LlmRequest(
                    CUT_PROMPT.format(reel=request.reel_ms // 1000),
                    cut_content(request),
                    CUT_SCHEMA,
                    max_tokens=8_000,
                ),
            )
        except llm.LlmError as exc:
            raise CutterError(exc.message) from exc
        if answer.cut_short:
            raise CutterError("the answer was cut short")
        starts, titles = parse_answer(answer.text)
        return CutAnswer(
            starts=starts,
            titles=titles,
            input_tokens=answer.input_tokens,
            output_tokens=answer.output_tokens,
        )


# -------------------------------------------------------------------------------- reading


def estimate_micro_usd(
    settings: Settings, line_count: int, choice: llm.Choice | None = None
) -> int:
    """What asking for a proposal is expected to cost, at the prices of the model that
    will be asked."""
    choice = choice or llm.default_choice(settings, "cut")
    return choice.cost_micro_usd(
        ESTIMATE_INPUT_TOKENS[0] + ESTIMATE_INPUT_TOKENS[1] * line_count,
        ESTIMATE_OUTPUT_TOKENS[0] + ESTIMATE_OUTPUT_TOKENS[1] * line_count,
    )


def _material(row: StudioLocalization) -> tuple[StudioEdit, SubtitleTrack, int]:
    """The finished edit a cut is made from, its track and the source's length. Raises
    `CutRefused` when this version cannot be cut."""
    edit = row.edit
    if row.state not in CUTTABLE or edit is None or edit.status != StudioEditStatus.SUCCEEDED:
        raise CutRefused("not_finished", "Only a finished Vietnamese version can be cut")
    if edit.subtitle_track is None:
        raise CutRefused("no_lines", "This version has no lines to cut between")
    track = load_track(edit.subtitle_track.body)
    total_ms = round((edit.source.media_asset.duration_seconds or 0) * 1000)
    if len(cuts.lines_of(track)) < 2 or total_ms < 2 * cuts.MIN_PART_MS:
        raise CutRefused("too_short", "This video is too short to cut into parts")
    return edit, track, total_ms


def line_count(row: StudioLocalization) -> int | None:
    """How many lines a cut would read; None when this version cannot be cut."""
    try:
        _edit, track, _total = _material(row)
    except CutRefused:
        return None
    return len(cuts.lines_of(track))


def current(session: Session, row: StudioLocalization) -> StudioCutPlan | None:
    """The plan of this version as it is now (its revision), if one was asked for."""
    return session.scalar(
        select(StudioCutPlan)
        .where(StudioCutPlan.localization_id == row.id, StudioCutPlan.revision == row.revision)
        .order_by(StudioCutPlan.created_at.desc(), StudioCutPlan.id.desc())
        .limit(1)
    )


def get_plan(session: Session, actor, plan_id: uuid.UUID) -> StudioCutPlan:
    from affilio.modules.studio.service import _get

    return _get(session, actor, StudioCutPlan, plan_id, "Cut plan")


# -------------------------------------------------------------------------------- changes


def ask(
    session: Session,
    row: StudioLocalization,
    *,
    auto: bool = False,
    user_id: uuid.UUID | None = None,
    again: bool = False,
) -> StudioCutPlan:
    """Ask for this version to be cut. Asking gives the plan that exists, unless it failed or
    was cancelled, which starts over. With `again` a cut that is done (or failed, or was
    stopped) is made anew as a plan of its own: its parts are new videos, and the parts of the
    earlier cut stay as they are, no longer planned by Autopilot unless already posted
    (owner, 2026-12-16: "after cutting I still want to be able to cut again"). A cut still
    being proposed, looked at or rendered is not started over. Flushes."""
    edit, _track, _total = _material(row)
    plan = current(session, row)
    if again and plan is not None and plan.state in (State.DONE, State.FAILED, State.CANCELLED):
        plan = None
    if plan is not None and plan.state not in (State.FAILED, State.CANCELLED):
        return plan
    if plan is None:
        plan = StudioCutPlan(
            organization_id=row.organization_id,
            workspace_id=row.workspace_id,
            localization_id=row.id,
            revision=row.revision,
            edit_id=edit.id,
        )
        session.add(plan)
    plan.state, plan.auto, plan.asked_by_user_id = State.ASKED, auto, user_id
    plan.parts, plan.edit_ids, plan.origin, plan.note = [], [], None, None
    plan.attempt, plan.next_attempt_at, plan.error = 0, None, None
    plan.confirmed_by_user_id = plan.confirmed_at = plan.proposed_at = plan.finished_at = None
    session.flush()
    return plan


def _parts(plan: StudioCutPlan) -> list[cuts.Part]:
    return [cuts.Part.from_json(item) for item in plan.parts or []]


def change(
    session: Session, plan: StudioCutPlan, starts: list[int], titles: dict[int, str]
) -> StudioCutPlan:
    """A person's parts instead of the proposed ones: the lines that open a part, and their
    titles. Made whole and in order whatever was sent. Only before it is confirmed."""
    if plan.state != State.PROPOSED:
        raise CutRefused("not_proposed", "Parts can be changed only before they are confirmed")
    _edit, track, total_ms = _material(plan.localization)
    parts = cuts.parts_of(cuts.lines_of(track), starts, total_ms, titles)
    plan.parts, plan.origin = [part.to_json() for part in parts], "person"
    session.flush()
    return plan


def confirm(
    session: Session, settings: Settings, plan: StudioCutPlan, user_id: uuid.UUID | None
) -> StudioCutPlan:
    """Cut it: one edit for each part, of the same source and recipe, with the part's share
    of the subtitles and of the blurred places; the voice is the whole track, of which the
    render takes the part's stretch. The same part always has the same request key, so a
    plan confirmed twice, or half-confirmed by a crash, renders nothing twice."""
    if plan.state != State.PROPOSED:
        raise CutRefused("not_proposed", "Only a proposed cut can be confirmed")
    parts = _parts(plan)
    if len(parts) < 2:
        raise CutRefused("one_part", "One part is the video as it is: there is nothing to cut")
    edit, track, _total = _material(plan.localization)
    voice = session.get(StudioArtifact, edit.voice_artifact_id) if edit.voice_artifact_id else None
    made: list[str] = []
    for index, part in enumerate(parts):
        # A part after the first opens with the end of the one before it.
        start_ms = cuts.recap_start(parts, track, index, settings.studio_cut_recap_lines)
        body = cuts.part_recipe(edit.recipe.body, start_ms, part.end_ms)
        part_track = cuts.part_track(track, start_ms, part.end_ms)
        if part_track is None:
            body = {**body, "subtitles": {"enabled": False}}
        part_edit, _created = edits.request(
            session,
            settings,
            edit.source,
            load_recipe(body),
            part_track,
            origin=StudioEditOrigin.AUTO,
            request_key=f"cut-{plan.id}-{part.number:03d}",
            user_id=user_id,
            voice=voice,
        )
        session.flush()
        made.append(str(part_edit.id))
    plan.edit_ids, plan.state = made, State.CUTTING
    plan.confirmed_by_user_id, plan.confirmed_at = user_id, datetime.now(UTC)
    session.flush()
    log.info("studio.cut.confirmed", id=str(plan.id), parts=len(parts), auto=plan.auto)
    return plan


def _part_edits(session: Session, plan: StudioCutPlan) -> list[StudioEdit]:
    ids = [uuid.UUID(value) for value in plan.edit_ids or []]
    if not ids:
        return []
    found = {e.id: e for e in session.scalars(select(StudioEdit).where(StudioEdit.id.in_(ids)))}
    return [found[i] for i in ids if i in found]


def cancel(session: Session, plan: StudioCutPlan) -> StudioCutPlan:
    """Stop: before it is confirmed nothing was made; after, the parts not rendered yet are
    cancelled and the ones already made stay, for a person to keep or reject."""
    if plan.state in (State.ASKED, State.PROPOSED):
        plan.state, plan.finished_at = State.CANCELLED, datetime.now(UTC)
    elif plan.state == State.CUTTING:
        for part_edit in _part_edits(session, plan):
            edits.cancel(session, part_edit)
        plan.state, plan.finished_at = State.CANCELLED, datetime.now(UTC)
    session.flush()
    return plan


def retry(session: Session, plan: StudioCutPlan) -> StudioCutPlan:
    """Render again the parts that failed. The ones that were made are not touched."""
    if plan.state != State.FAILED or not plan.edit_ids:
        raise CutRefused("not_failed", "Only a cut whose parts failed can be tried again")
    for part_edit in _part_edits(session, plan):
        if part_edit.status in (StudioEditStatus.FAILED, StudioEditStatus.CANCELLED):
            edits.retry(session, part_edit)
    plan.state, plan.error, plan.finished_at = State.CUTTING, None, None
    session.flush()
    return plan


def settle(session: Session, plan: StudioCutPlan) -> StudioCutPlan:
    """A plan being cut is done when all its parts are rendered, failed when the renders have
    stopped and one did not succeed."""
    if plan.state != State.CUTTING:
        return plan
    statuses = [e.status for e in _part_edits(session, plan)]
    if not statuses or any(
        s in (StudioEditStatus.QUEUED, StudioEditStatus.RUNNING) for s in statuses
    ):
        return plan
    failed = sum(s != StudioEditStatus.SUCCEEDED for s in statuses)
    plan.state = State.FAILED if failed else State.DONE
    plan.error = f"{failed} of {len(statuses)} parts were not made" if failed else None
    plan.finished_at = datetime.now(UTC)
    session.flush()
    return plan


def settle_all(session: Session) -> int:
    """Settle every plan being cut. For the worker's loop."""
    plans = list(session.scalars(select(StudioCutPlan).where(StudioCutPlan.state == State.CUTTING)))
    return sum(settle(session, plan).state != State.CUTTING for plan in plans)


# ------------------------------------------------------------------------------- proposal


def run_next(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    cutter: Cutter | None = None,
    now: datetime | None = None,
) -> bool:
    """Propose one plan that was asked for. Returns True if one was handled. The writer is
    asked with nothing held open; a plan whose proposal never came back is asked for again
    after `LEASE`, three times, and then cut at equal lengths rather than left waiting."""
    now = now or datetime.now(UTC)
    with session_factory() as session:
        plan = session.scalar(
            select(StudioCutPlan)
            .where(
                StudioCutPlan.state == State.ASKED,
                (StudioCutPlan.next_attempt_at.is_(None)) | (StudioCutPlan.next_attempt_at <= now),
            )
            .order_by(StudioCutPlan.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .options(selectinload(StudioCutPlan.localization))
        )
        if plan is None:
            return False
        plan_id = plan.id
        try:
            edit, track, total_ms = _material(plan.localization)
        except CutRefused as exc:
            plan.state, plan.error, plan.finished_at = State.FAILED, str(exc), now
            session.commit()
            return True
        plan.attempt += 1
        plan.next_attempt_at = now + LEASE
        attempt = plan.attempt
        choice = ai_service.choice_for(session, settings, plan.organization_id, "cut")
        lines = cuts.lines_of(track)
        request = CutRequest(
            lines=lines,
            total_ms=total_ms,
            title=edit.source.media_asset.title or "",
            reel_ms=round(settings.reels_max_duration_seconds * 1000),
        )
        session.commit()

    answer: CutAnswer | None = None
    failure: str | None = None
    provider = model = "none"
    try:
        if cutter is None:
            cutter = ClaudeCutter(settings, choice)
        provider, model = cutter.name, cutter.model
        answer = cutter.cut(request)
    except CutterError as exc:
        failure = str(exc)
    except Exception as exc:
        failure = f"unexpected {type(exc).__name__}"

    with session_factory() as session:
        plan = session.scalar(
            select(StudioCutPlan).where(StudioCutPlan.id == plan_id).with_for_update()
        )
        if plan is None or plan.state != State.ASKED:
            return True  # cancelled meanwhile
        cost = 0
        if answer is not None:
            # At the prices of the model chosen for the job. A stand-in cutter (tests)
            # is counted at those prices too.
            cost = choice.cost_micro_usd(answer.input_tokens, answer.output_tokens)
            session.add(
                StudioProviderCall(
                    organization_id=plan.organization_id,
                    localization_id=plan.localization_id,
                    stage="cut",
                    provider=provider,
                    model=model,
                    input_key=plan.id.hex,
                    status=StudioProviderCallStatus.SUCCEEDED,
                    units={
                        "input_tokens": answer.input_tokens,
                        "output_tokens": answer.output_tokens,
                    },
                    cost_micro_usd=cost,
                    finished_at=now,
                )
            )
            session.execute(
                update(StudioLocalization)
                .where(StudioLocalization.id == plan.localization_id)
                .values(cost_micro_usd=StudioLocalization.cost_micro_usd + cost)
            )
        starts = list(answer.starts) if answer is not None else []
        parts = cuts.parts_of(lines, starts, total_ms, answer.titles if answer else None)
        origin, note = "writer", None
        if len(parts) < 2:
            if failure is not None and attempt < MAX_ATTEMPTS:
                plan.error = failure  # asked again after the lease
                session.commit()
                log.warning("studio.cut.retry", id=str(plan_id), attempt=attempt, error=failure)
                return True
            # No usable answer: about equal lengths, each cut at the longest silence near it.
            parts = cuts.parts_of(lines, cuts.equal_starts(lines, total_ms), total_ms)
            origin = "equal"
            note = (
                f"The writer gave no usable parts ({failure}); cut at about equal lengths"
                if failure
                else "The writer saw one part; cut at about equal lengths instead"
            )
        plan.parts, plan.origin, plan.note = [p.to_json() for p in parts], origin, note
        plan.state, plan.proposed_at, plan.next_attempt_at = State.PROPOSED, now, None
        plan.cost_micro_usd, plan.error = plan.cost_micro_usd + cost, None
        session.flush()
        if plan.auto and len(parts) >= 2:
            confirm(session, settings, plan, plan.asked_by_user_id)
        session.commit()
        log.info("studio.cut.proposed", id=str(plan_id), parts=len(parts), origin=origin)
    return True


# ------------------------------------------------------------------------------- response


def response(session: Session, settings: Settings, plan: StudioCutPlan) -> dict[str, Any]:
    settle(session, plan)
    reel_ms = round(settings.reels_max_duration_seconds * 1000)
    lines: tuple[cuts.Line, ...] = ()
    shown_track = None
    try:
        _edit, shown_track, _total = _material(plan.localization)
        lines = cuts.lines_of(shown_track)
    except CutRefused:
        pass  # reworked since: the parts are shown as they were proposed
    part_edits = {index: edit for index, edit in enumerate(_part_edits(session, plan), 1)}
    parts = []
    planned = _parts(plan)
    for index, part in enumerate(planned):
        made = part_edits.get(part.number)
        # As it will be rendered: with the lines it repeats from the part before.
        begins = (
            cuts.recap_start(planned, shown_track, index, settings.studio_cut_recap_lines)
            if shown_track is not None
            else part.start_ms
        )
        length = part.end_ms - begins
        inside = lines[part.first_line - 1 : part.last_line] if lines else ()
        parts.append(
            {
                **part.to_json(),
                "duration_ms": length,
                "over_reel": length > reel_ms,
                "recap_ms": part.start_ms - begins,
                "first_text": inside[0].text if inside else None,
                "last_text": inside[-1].text if inside else None,
                "lines": len(inside),
                "edit_id": made.id if made else None,
                "edit_status": made.status.value if made else None,
                "edit_progress": made.progress if made else None,
                "final_asset_id": made.final_asset_id if made else None,
            }
        )
    return {
        "id": plan.id,
        "localization_id": plan.localization_id,
        "revision": plan.revision,
        "state": plan.state.value,
        "auto": plan.auto,
        "origin": plan.origin,
        "note": plan.note,
        "error": plan.error,
        "line_count": len(lines),
        "reel_ms": reel_ms,
        # Every line with its number and time: what a person splits a part at.
        "lines": [
            {"number": number, "start_ms": line.start_ms, "text": line.text}
            for number, line in enumerate(lines, 1)
        ],
        "cost_micro_usd": plan.cost_micro_usd,
        "parts": parts,
        "created_at": plan.created_at,
        "proposed_at": plan.proposed_at,
        "confirmed_at": plan.confirmed_at,
        "finished_at": plan.finished_at,
    }


def summary(session: Session, settings: Settings, row: StudioLocalization) -> dict[str, Any] | None:
    """What a list of versions says about cutting one, cheaply: whether it can be asked for
    (finished, with lines, longer than a Reel), what that is expected to cost, and where the
    plan of this revision stands. None when there is nothing to say."""
    edit = row.edit
    seconds = row.source.media_asset.duration_seconds or 0
    available = (
        row.state in CUTTABLE
        and edit is not None
        and edit.status == StudioEditStatus.SUCCEEDED
        and edit.subtitle_track_id is not None
        and seconds > settings.reels_max_duration_seconds
    )
    if not available:
        return None
    plan = current(session, row)
    lines = int((row.stats or {}).get("lines") or (row.stats or {}).get("phrases") or 0)
    if plan is not None:
        settle(session, plan)
    return {
        "estimate_micro_usd": estimate_micro_usd(
            settings,
            lines,
            ai_service.choice_for(session, settings, row.organization_id, "cut"),
        ),
        "plan_id": plan.id if plan else None,
        "state": plan.state.value if plan else None,
        "parts": len(plan.parts or []) if plan else 0,
        "auto": plan.auto if plan else False,
    }


def part_title(session: Session, edit: StudioEdit) -> str | None:
    """What a part's final is called: its own title and its place, "… (3/15)". None for an
    edit that is not a part."""
    if not edit.request_key.startswith("cut-"):
        return None
    try:
        plan_id, number = uuid.UUID(edit.request_key[4:40]), int(edit.request_key[41:])
    except ValueError:
        return None
    plan = session.get(StudioCutPlan, plan_id)
    if plan is None:
        return None
    parts = _parts(plan)
    part = next((p for p in parts if p.number == number), None)
    if part is None:
        return None
    # With the film's Vietnamese title in front, when its script gave one: a part's own
    # title says what happens in it, not what it is a part of.
    film = str((plan.localization.stats or {}).get("title_vi") or "").strip()
    place = f"({part.number}/{len(parts)})"
    if film and film.casefold() not in part.title.casefold():
        return f"{film} {place}: {part.title}"[:255]
    return f"{part.title} {place}"[:255]
