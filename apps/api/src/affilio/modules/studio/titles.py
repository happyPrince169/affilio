"""A Vietnamese title for a localized video whose script gave none (owner, 2026-12-16).

New scripts name the video themselves. A version made before that, or whose script was kept
from before, still carries the source's Chinese title. The server's worker translates it
here: one small request for each such version, from the source's title, description and
hashtags. It runs on the server (the worker on the PC has no key), touches no script and
renders nothing.

The title is written where the script would have written it (`stats["title_vi"]`), and the
finals are renamed only while they still carry the name they were given: a name a person
typed is never replaced.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Protocol

import structlog
from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload, sessionmaker

from affilio.core import llm
from affilio.core.config import Settings
from affilio.core.enums import StudioLocalizationState, StudioProviderCallStatus
from affilio.modules.ai import service as ai_service
from affilio.modules.media.models import MediaAsset
from affilio.modules.studio import cut_plans, reup
from affilio.modules.studio.models import (
    StudioAsset,
    StudioCutPlan,
    StudioEdit,
    StudioLocalization,
    StudioProviderCall,
)
from affilio.modules.studio.providers import clean_title
from affilio.modules.studio.workers import db_now

log = structlog.get_logger("affilio.studio.titles")

State = StudioLocalizationState
FINISHED = (State.READY, State.NEEDS_ATTENTION)
# In a version's stats: what became of asking for a title (`done`, `failed`, `not_needed`).
ASKED = "title_ai"
CALL_TIMEOUT_SECONDS = 30.0

SYSTEM_PROMPT = """You give short videos a Vietnamese title.

You get the title, description and hashtags a video had on the platform it came from (usually \
Chinese, with hashtags and numbers mixed into the title). Write the title a Vietnamese viewer \
would be shown: the name of the film or series when there is one, translated or transliterated \
naturally, else what the video is about. At most 60 characters. No hashtags, no emoji, no \
episode counts, no account names, no Chinese characters."""

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}},
    "required": ["title"],
    "additionalProperties": False,
}


class TitlerError(Exception):
    """No title could be made. The message is safe to log."""


@dataclass(frozen=True, slots=True)
class TitleRequest:
    title: str
    description: str | None = None
    hashtags: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class TitleAnswer:
    title: str
    input_tokens: int = 0
    output_tokens: int = 0


class Titler(Protocol):
    def name(self, request: TitleRequest) -> TitleAnswer: ...


class ClaudeTitler:
    def __init__(self, settings: Settings, choice: llm.Choice) -> None:
        self.choice = choice
        try:
            self._llm = llm.client_for(
                settings, choice, timeout=CALL_TIMEOUT_SECONDS, max_retries=1
            )
        except llm.LlmError as exc:
            raise TitlerError(exc.message) from exc

    def name(self, request: TitleRequest) -> TitleAnswer:
        facts = {
            "title": request.title,
            "description": request.description,
            "hashtags": request.hashtags,
        }
        try:
            answer = self._llm.ask(
                self.choice.model,
                llm.LlmRequest(
                    SYSTEM_PROMPT, json.dumps(facts, ensure_ascii=False), SCHEMA, max_tokens=500
                ),
            )
            title = json.loads(answer.text)["title"]
        except llm.LlmError as exc:
            raise TitlerError(exc.message) from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise TitlerError("unreadable answer") from exc
        return TitleAnswer(str(title), answer.input_tokens, answer.output_tokens)


def has_chinese(text: str | None) -> bool:
    return any("一" <= ch <= "鿿" for ch in text or "")


def _next(session: Session) -> StudioLocalization | None:
    return session.scalar(
        select(StudioLocalization)
        .where(
            StudioLocalization.state.in_(FINISHED),
            StudioLocalization.edit_id.is_not(None),
            StudioLocalization.stats["title_vi"].astext.is_(None),
            StudioLocalization.stats[ASKED].astext.is_(None),
        )
        .order_by(StudioLocalization.updated_at.desc(), StudioLocalization.id)
        .limit(1)
        .options(
            selectinload(StudioLocalization.source).selectinload(StudioAsset.media_asset),
        )
    )


def _rename(session: Session, row: StudioLocalization, old_name: str) -> int:
    """Give the version's final, and the parts cut from it, their new names. Only a final
    that still carries the name it was registered with is renamed. Returns how many were."""
    renamed = 0
    edit = session.get(StudioEdit, row.edit_id) if row.edit_id else None
    title = str((row.stats or {}).get("title_vi") or "")
    if edit is not None and edit.final_asset_id is not None and title:
        final = session.get(MediaAsset, edit.final_asset_id)
        if final is not None and final.title == old_name:
            final.title = title[:255]
            renamed += 1
    plans = session.scalars(select(StudioCutPlan).where(StudioCutPlan.localization_id == row.id))
    for plan in plans:
        parts = cut_plans._parts(plan)
        for part, raw in zip(parts, plan.edit_ids or [], strict=False):
            part_edit = session.get(StudioEdit, uuid.UUID(str(raw)))
            if part_edit is None or part_edit.final_asset_id is None:
                continue
            final = session.get(MediaAsset, part_edit.final_asset_id)
            was = f"{part.title} ({part.number}/{len(parts)})"[:255]
            now = cut_plans.part_title(session, part_edit)
            if final is not None and now and final.title == was and now != was:
                final.title = now
                renamed += 1
    return renamed


def run_next(
    session_factory: sessionmaker[Session], settings: Settings, *, titler: Titler | None = None
) -> bool:
    """Name one version that has no Vietnamese title. Returns True if one was handled."""
    if titler is None and not reup.ai_available(settings):
        return False
    with session_factory() as session:
        row = _next(session)
        if row is None:
            return False
        row_id, organization_id = row.id, row.organization_id
        source_title = row.source.media_asset.title or ""
        details = row.source.source_details or {}
        request = TitleRequest(
            title=source_title,
            description=details.get("description"),
            hashtags=list(details.get("hashtags") or []),
        )
        choice = ai_service.choice_for(session, settings, organization_id, "caption")
    answer: TitleAnswer | None = None
    outcome = "done"
    if not has_chinese(source_title):
        outcome = "not_needed"  # the name it has can be read as it is
    else:
        try:
            answer = (titler or ClaudeTitler(settings, choice)).name(request)
        except TitlerError as exc:
            outcome = "failed"
            log.warning("studio.title.failed", id=str(row_id), reason=str(exc)[:200])
        except Exception as exc:
            outcome = "failed"
            log.warning("studio.title.failed", id=str(row_id), reason=type(exc).__name__)
    title = clean_title(answer.title) if answer is not None else None
    if answer is not None and title is None:
        outcome = "failed"  # empty, or still Chinese
    with session_factory() as session:
        row = session.get(StudioLocalization, row_id, with_for_update=True)
        if row is None:
            return True
        stats = {**(row.stats or {}), ASKED: outcome}
        if title and not stats.get("title_vi"):
            stats["title_vi"] = title
        row.stats = stats
        renamed = 0
        if answer is not None:
            cost = choice.cost_micro_usd(answer.input_tokens, answer.output_tokens)
            session.add(
                StudioProviderCall(
                    organization_id=row.organization_id,
                    localization_id=row.id,
                    stage="title",
                    provider=choice.provider,
                    model=choice.model,
                    input_key=row.id.hex,
                    status=StudioProviderCallStatus.SUCCEEDED,
                    units={
                        "input_tokens": answer.input_tokens,
                        "output_tokens": answer.output_tokens,
                    },
                    cost_micro_usd=cost,
                    finished_at=db_now(session),
                )
            )
            session.execute(
                update(StudioLocalization)
                .where(StudioLocalization.id == row.id)
                .values(cost_micro_usd=StudioLocalization.cost_micro_usd + cost)
            )
        if title:
            session.flush()
            renamed = _rename(session, row, source_title)
        session.commit()
        log.info("studio.title.settled", id=str(row_id), outcome=outcome, renamed=renamed)
    return True
