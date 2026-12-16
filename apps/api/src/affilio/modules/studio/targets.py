"""The Page a Reup source is for, and what Autopilot needs to know about a final made from
one (R1E, ADR 0030).

A source carries the Page; every final made from it inherits that by lineage. The parts of a
cut are a series in the cut plan's order. `plans_for` is how the planner learns both: it
never reads Studio's tables itself.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from affilio.core import llm
from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    CategoryAiState,
    CategoryOrigin,
    ChannelMatchPolicy,
    MediaAssetKind,
    MediaAssetStatus,
    Platform,
    SocialAccountStatus,
    StudioEditStatus,
)
from affilio.modules.accounts import service as accounts_service
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.ai import service as ai_service
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media.models import MediaAsset, MediaFinalSource
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import categorize, reup
from affilio.modules.studio.models import StudioAsset, StudioCutPlan, StudioEdit
from affilio.modules.studio.service import StudioError

log = structlog.get_logger("affilio.studio.targets")

BULK = 500
NONE = "none"
CUT_KEY = re.compile(r"^cut-([0-9a-f-]{36})-(\d+)$")

SYSTEM_PROMPT = """You decide which of a shop's Facebook Pages a short video should be posted on.

You get the Pages (numbered), each with its name, what it is about, who follows it and the \
product categories it prefers. For one video you get its title, the description and hashtags \
from the platform it came from (often Chinese), the creator's name, the product category it \
was filed under, and sometimes one frame.

Answer with the number of the single Page whose followers this video suits best. Answer "none" \
when no Page fits reasonably; do not force a fit. Choose only from the list."""


class ChooserError(Exception):
    """AI could not choose. The message is safe to log."""


@dataclass(frozen=True, slots=True)
class PageFacts:
    name: str
    about: str | None = None
    audience: str | None = None
    prefers: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class PageRequest:
    pages: list[PageFacts]
    title: str
    description: str | None = None
    hashtags: list[str] = field(default_factory=list)
    creator: str | None = None
    category: str | None = None
    image_jpeg: bytes | None = None


class PageChooser(Protocol):
    def choose(self, request: PageRequest) -> int | None:
        """The index of the chosen Page in `request.pages`, or None for no fit."""


def user_content(request: PageRequest) -> list[dict]:
    facts = {
        "pages": {
            str(i + 1): {
                "name": page.name,
                "about": page.about,
                "audience": page.audience,
                "prefers": page.prefers,
            }
            for i, page in enumerate(request.pages)
        },
        "video": {
            "title": request.title,
            "description": request.description,
            "hashtags": request.hashtags,
            "creator": request.creator,
            "category": request.category,
        },
    }
    content: list[dict] = []
    if request.image_jpeg:
        import base64

        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.standard_b64encode(request.image_jpeg).decode(),
                },
            }
        )
    text = json.dumps(facts, ensure_ascii=False, indent=2)
    if request.image_jpeg:
        text += "\n\nThe image is one frame of the video."
    content.append({"type": "text", "text": text})
    return content


def output_schema(count: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "page": {"type": "string", "enum": [*(str(i + 1) for i in range(count)), NONE]}
        },
        "required": ["page"],
        "additionalProperties": False,
    }


def parse_choice(text: str, count: int) -> int | None:
    """The model's answer as an index; anything outside the list is an error, never a guess."""
    try:
        answer = str(json.loads(text)["page"]).strip()
    except (ValueError, KeyError, TypeError) as exc:
        raise ChooserError("unreadable answer") from exc
    if answer == NONE:
        return None
    if not answer.isdigit() or not 1 <= int(answer) <= count:
        raise ChooserError("answer outside the list of Pages")
    return int(answer) - 1


class ClaudePageChooser:
    def __init__(self, settings: Settings, choice: llm.Choice | None = None) -> None:
        self.choice = choice or llm.default_choice(settings, "page_choice")
        try:
            self._llm = llm.client_for(
                settings, self.choice, timeout=categorize.CALL_TIMEOUT_SECONDS, max_retries=1
            )
        except llm.LlmError as exc:
            raise ChooserError(exc.message) from exc

    def choose(self, request: PageRequest) -> int | None:
        try:
            answer = self._llm.ask(
                self.choice.model,
                llm.LlmRequest(
                    SYSTEM_PROMPT,
                    user_content(request),
                    output_schema(len(request.pages)),
                    max_tokens=1_000,
                ),
            )
        except llm.LlmError as exc:
            raise ChooserError(exc.message) from exc
        return parse_choice(answer.text, len(request.pages))


# ------------------------------------------------------------------------------- Pages


def page_choices(session: Session, organization_id: uuid.UUID) -> list[SocialAccount]:
    """The Pages a source may be sent to: the organization's Facebook Pages that are not
    switched off, by name."""
    return [
        account
        for account in accounts_service.list_accounts_with_routing(session, organization_id)
        if account.platform == Platform.FACEBOOK and account.status != SocialAccountStatus.DISABLED
    ]


def page_for(session: Session, organization_id: uuid.UUID, account_id: uuid.UUID) -> SocialAccount:
    for account in page_choices(session, organization_id):
        if account.id == account_id:
            return account
    raise StudioError("This Page cannot be chosen", details={"code": "target_not_available"})


def _blocks(account: SocialAccount, category_id: uuid.UUID | None) -> bool:
    if category_id is None:
        return False
    return any(
        rule.category_id == category_id and rule.match_policy == ChannelMatchPolicy.BLOCK
        for rule in account.category_rules
    )


# ------------------------------------------------------------------------------ setting


def set_many(
    session: Session,
    actor: Actor,
    ids: list[uuid.UUID],
    account_id: uuid.UUID | None,
    *,
    identity,
) -> int:
    """Send the chosen sources to a Page, or with None to no Page. All or nothing."""
    page = page_for(session, actor.organization_id, account_id) if account_id else None
    now = datetime.now(UTC)
    changed = 0
    for source_id in sorted(set(ids), key=str):
        row = reup.get_source(session, actor, source_id)
        before = row.target_account_id
        row.target_account_id = page.id if page else None
        row.target_origin = CategoryOrigin.OPERATOR if page else None
        row.target_set_at = now if page else None
        row.target_ai_state = None
        if before != row.target_account_id:
            changed += 1
            record_audit(
                session,
                organization_id=actor.organization_id,
                identity=identity,
                action="reup.source_target_set",
                entity_type="studio_asset",
                entity_id=row.id,
                data={
                    "by": "person",
                    "before": str(before) if before else None,
                    "after": str(page.id) if page else None,
                },
            )
    return changed


def ask_ai(session: Session, actor: Actor, ids: list[uuid.UUID], settings: Settings) -> int:
    """Ask AI to choose a Page for those of the chosen sources that have none. A source a
    person already sent somewhere is left alone."""
    if not reup.ai_available(settings):
        raise StudioError("AI is not set up on this server", details={"code": "ai_unavailable"})
    asked = 0
    for source_id in sorted(set(ids), key=str):
        row = reup.get_source(session, actor, source_id)
        if row.target_account_id is None and row.target_ai_state != CategoryAiState.PENDING:
            row.target_ai_state = CategoryAiState.PENDING
            asked += 1
    return asked


# ------------------------------------------------------------------------------- AI


def _facts(account: SocialAccount) -> PageFacts:
    profile = account.channel_profile
    about = None
    if profile is not None:
        about = " ".join(part for part in (profile.description, profile.concept) if part) or None
    prefers = [
        rule.category.name
        for rule in account.category_rules
        if rule.match_policy == ChannelMatchPolicy.PREFER and rule.category is not None
    ]
    if profile is not None and profile.primary_category is not None:
        prefers.insert(0, profile.primary_category.name)
    return PageFacts(
        name=account.display_name,
        about=about,
        audience=profile.target_audience if profile is not None else None,
        prefers=list(dict.fromkeys(prefers)),
    )


def run_next(
    session_factory: sessionmaker[Session],
    settings: Settings,
    registry: MediaRootRegistry,
    *,
    chooser: PageChooser | None = None,
) -> bool:
    """Choose a Page for one waiting source. Returns True if one was handled."""
    with session_factory() as session:
        row = session.scalar(
            select(StudioAsset)
            .options(
                selectinload(StudioAsset.media_asset).selectinload(MediaAsset.variants),
                selectinload(StudioAsset.category),
            )
            .where(
                StudioAsset.target_ai_state == CategoryAiState.PENDING,
                StudioAsset.source_platform.is_not(None),
            )
            .order_by(StudioAsset.updated_at, StudioAsset.id)
            .limit(1)
        )
        if row is None:
            return False
        source_id, organization_id = row.id, row.organization_id
        # A Page that blocks the source's category is never offered.
        pages = [
            page
            for page in page_choices(session, organization_id)
            if not _blocks(page, row.category_id)
        ]
        details = row.source_details or {}
        request = PageRequest(
            pages=[_facts(page) for page in pages],
            title=row.media_asset.title or "",
            description=details.get("description"),
            hashtags=list(details.get("hashtags") or []),
            creator=row.creator_name,
            category=row.category.name if row.category else None,
            image_jpeg=categorize._thumbnail(row.media_asset, registry),
        )
        page_ids = [page.id for page in pages]
        model = ai_service.choice_for(session, settings, organization_id, "page_choice")
    chosen: uuid.UUID | None = None
    failure: str | None = None
    if chooser is None and not reup.ai_available(settings):
        failure = "AI is not set up on this server"
    elif not page_ids:
        failure = "no Page can take this video"
    else:
        try:
            index = (chooser or ClaudePageChooser(settings, model)).choose(request)
            if index is not None and not 0 <= index < len(page_ids):
                raise ChooserError("answer outside the list of Pages")
            chosen = page_ids[index] if index is not None else None
        except ChooserError as exc:
            failure = str(exc)
        except Exception as exc:
            failure = f"unexpected {type(exc).__name__}"
    with session_factory() as session:
        row = session.get(StudioAsset, source_id, with_for_update=True)
        if row is None or row.target_ai_state != CategoryAiState.PENDING:
            return True  # a person chose meanwhile: their choice stands
        if failure is not None:
            row.target_ai_state = CategoryAiState.FAILED
            log.warning("reup.target.failed", source_id=str(source_id), reason=failure)
        else:
            row.target_ai_state = None
            if chosen is not None and row.target_account_id is None:
                row.target_account_id = chosen
                row.target_origin = CategoryOrigin.AI
                row.target_set_at = datetime.now(UTC)
        record_audit(
            session,
            organization_id=organization_id,
            identity=None,
            action="reup.source_target_set",
            entity_type="studio_asset",
            entity_id=source_id,
            data={
                "by": "ai",
                "after": str(chosen) if chosen else None,
                "failed": failure is not None,
            },
        )
        session.commit()
    return True


# ------------------------------------------------------------------- for the planner


@dataclass(frozen=True, slots=True)
class Part:
    """One part of a cut, in the plan's order."""

    final_asset_id: uuid.UUID | None  # None until its render is registered
    dropped: bool  # cancelled, or its final was removed: the series goes on without it


@dataclass(frozen=True, slots=True)
class Series:
    plan_id: uuid.UUID
    parts: tuple[Part, ...]
    # A newer cut of the same version exists: these parts are not planned any more.
    replaced: bool = False


@dataclass(frozen=True, slots=True)
class FinalPlan:
    """What a final made from a Reup source carries into planning."""

    target_account_id: uuid.UUID | None = None
    series: Series | None = None
    index: int = 0  # this final's place in `series.parts`


def is_reup_final(session: Session, final_asset_id: uuid.UUID) -> bool:
    """Was this final made from a video taken from elsewhere?"""
    return (
        session.scalar(
            select(MediaFinalSource.id)
            .join(StudioAsset, StudioAsset.media_asset_id == MediaFinalSource.source_asset_id)
            .where(
                MediaFinalSource.final_asset_id == final_asset_id,
                StudioAsset.source_platform.is_not(None),
            )
            .limit(1)
        )
        is not None
    )


def _source_targets(
    session: Session, organization_id: uuid.UUID, final_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID | None]:
    """For finals made from Reup sources: the Page their sources were sent to. A final made
    from several sources follows their Page only when they agree on one."""
    found: dict[uuid.UUID, set[uuid.UUID | None]] = {}
    for final_id, target in session.execute(
        select(MediaFinalSource.final_asset_id, StudioAsset.target_account_id)
        .join(StudioAsset, StudioAsset.media_asset_id == MediaFinalSource.source_asset_id)
        .where(
            MediaFinalSource.organization_id == organization_id,
            MediaFinalSource.final_asset_id.in_(final_ids),
            StudioAsset.source_platform.is_not(None),
        )
    ):
        found.setdefault(final_id, set()).add(target)
    return {
        final_id: next(iter(named)) if len(named := targets - {None}) == 1 else None
        for final_id, targets in found.items()
    }


def _own_targets(
    session: Session, organization_id: uuid.UUID, final_ids: list[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """The Page a person chose on the video itself."""
    return dict(
        session.execute(
            select(MediaAsset.id, MediaAsset.target_account_id).where(
                MediaAsset.organization_id == organization_id,
                MediaAsset.id.in_(final_ids),
                MediaAsset.target_account_id.is_not(None),
            )
        ).all()
    )


@dataclass(frozen=True, slots=True)
class ShownTarget:
    account_id: uuid.UUID
    name: str
    origin: str  # video: chosen on the video itself | source: its Reup source's Page


def shown_targets(
    session: Session, organization_id: uuid.UUID, final_ids: list[uuid.UUID]
) -> dict[uuid.UUID, ShownTarget]:
    """The Page each of these videos is for, for the video list. A video with none is absent."""
    if not final_ids:
        return {}
    own = _own_targets(session, organization_id, final_ids)
    inherited = _source_targets(session, organization_id, final_ids)
    wanted = {*own.values(), *(t for t in inherited.values() if t is not None)}
    if not wanted:
        return {}
    names = dict(
        session.execute(
            select(SocialAccount.id, SocialAccount.display_name).where(
                SocialAccount.organization_id == organization_id, SocialAccount.id.in_(wanted)
            )
        ).all()
    )
    out: dict[uuid.UUID, ShownTarget] = {}
    for final_id in final_ids:
        account_id = own.get(final_id) or inherited.get(final_id)
        if account_id is not None and account_id in names:
            origin = "video" if final_id in own else "source"
            out[final_id] = ShownTarget(account_id, names[account_id], origin)
    return out


def set_videos(
    session: Session,
    organization_id: uuid.UUID,
    ids: list[uuid.UUID],
    account_id: uuid.UUID | None,
    *,
    identity,
) -> int:
    """Send the chosen finished videos to a Page; with None they go back to following their
    source (or to no Page). All or nothing: one unknown video and nothing changes."""
    page = page_for(session, organization_id, account_id) if account_id else None
    wanted = sorted(set(ids), key=str)
    rows = list(
        session.scalars(
            select(MediaAsset)
            .where(
                MediaAsset.organization_id == organization_id,
                MediaAsset.id.in_(wanted),
                MediaAsset.asset_kind == MediaAssetKind.FINAL,
            )
            .with_for_update()
        )
    )
    if len(rows) != len(wanted):
        raise StudioError(
            "Only finished videos can be sent to a Page", details={"code": "not_a_final"}
        )
    now = datetime.now(UTC)
    changed = 0
    for row in rows:
        before = row.target_account_id
        row.target_account_id = page.id if page else None
        row.target_set_at = now if page else None
        if before != row.target_account_id:
            changed += 1
            record_audit(
                session,
                organization_id=organization_id,
                identity=identity,
                action="media.target_set",
                entity_type="media_asset",
                entity_id=row.id,
                data={
                    "before": str(before) if before else None,
                    "after": str(page.id) if page else None,
                },
            )
    return changed


def plans_for(
    session: Session, organization_id: uuid.UUID, final_ids: list[uuid.UUID]
) -> dict[uuid.UUID, FinalPlan]:
    """For each of `final_ids` that has a Page or was made from a Reup source: the Page it is
    for and its place in a series. The Page chosen on the video itself comes before its
    source's. A final not in the answer has no Page and is in no series."""
    if not final_ids:
        return {}
    own = _own_targets(session, organization_id, final_ids)
    target_of: dict[uuid.UUID, uuid.UUID | None] = {
        **_source_targets(session, organization_id, final_ids),
        **own,
    }
    if not target_of:
        return {}
    place: dict[uuid.UUID, tuple[uuid.UUID, int]] = {}
    plan_ids: set[uuid.UUID] = set()
    for final_id, key in session.execute(
        select(StudioEdit.final_asset_id, StudioEdit.request_key).where(
            StudioEdit.organization_id == organization_id,
            StudioEdit.final_asset_id.in_(list(target_of)),
            StudioEdit.request_key.like("cut-%"),
        )
    ):
        match = CUT_KEY.match(key or "")
        if match is not None:
            plan_id = uuid.UUID(match.group(1))
            plan_ids.add(plan_id)
            place[final_id] = (plan_id, int(match.group(2)))
    series: dict[uuid.UUID, Series] = {}
    if plan_ids:
        plans = list(
            session.scalars(
                select(StudioCutPlan).where(
                    StudioCutPlan.organization_id == organization_id,
                    StudioCutPlan.id.in_(plan_ids),
                )
            )
        )
        # A plan is replaced when a newer one exists for the same version and revision.
        newest: dict[tuple[uuid.UUID, int], uuid.UUID] = {}
        for plan_id, localization_id, revision in session.execute(
            select(StudioCutPlan.id, StudioCutPlan.localization_id, StudioCutPlan.revision)
            .where(StudioCutPlan.localization_id.in_({plan.localization_id for plan in plans}))
            .order_by(StudioCutPlan.created_at, StudioCutPlan.id)
        ):
            newest[(localization_id, revision)] = plan_id
        replaced = {
            plan.id
            for plan in plans
            if newest.get((plan.localization_id, plan.revision)) != plan.id
        }
        edit_ids = [uuid.UUID(str(e)) for plan in plans for e in (plan.edit_ids or [])]
        edits = (
            {
                edit_id: (final_id, status, asset_status)
                for edit_id, final_id, status, asset_status in session.execute(
                    select(
                        StudioEdit.id,
                        StudioEdit.final_asset_id,
                        StudioEdit.status,
                        MediaAsset.status,
                    )
                    .outerjoin(MediaAsset, MediaAsset.id == StudioEdit.final_asset_id)
                    .where(StudioEdit.id.in_(edit_ids))
                )
            }
            if edit_ids
            else {}
        )
        for plan in plans:
            parts = []
            for raw in plan.edit_ids or []:
                final_id, status, asset_status = edits.get(
                    uuid.UUID(str(raw)), (None, StudioEditStatus.CANCELLED, None)
                )
                dropped = status in (StudioEditStatus.CANCELLED, StudioEditStatus.FAILED) or (
                    final_id is not None and asset_status != MediaAssetStatus.ACTIVE
                )
                parts.append(Part(final_asset_id=final_id, dropped=dropped))
            series[plan.id] = Series(
                plan_id=plan.id, parts=tuple(parts), replaced=plan.id in replaced
            )
    out: dict[uuid.UUID, FinalPlan] = {}
    for final_id, target in target_of.items():
        found = None
        index = 0
        if final_id in place:
            found = series.get(place[final_id][0])
            if found is not None:
                index = next(
                    (i for i, part in enumerate(found.parts) if part.final_asset_id == final_id),
                    -1,
                )
                if index < 0:
                    found, index = None, 0
        out[final_id] = FinalPlan(target_account_id=target, series=found, index=index)
    return out
