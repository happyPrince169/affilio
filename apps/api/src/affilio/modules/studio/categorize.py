"""AI categorising of Reup sources (R1D).

An operator may ask AI to choose a source's product category, at import or later. The worker
takes one waiting source at a time, shows Claude the video's title, what the platform's page said
about it and one frame (the library thumbnail), and files the source under the category Claude
picks from the organization's own list. Claude never invents a category; "none" leaves the source
unfiled. The result is marked `ai`, so people can find and correct it.

The Claude call mirrors `autopilot.captions` (structured JSON, server-side refusal fallback).
It is repeated here because `studio` comes before `autopilot` in `DOMAIN_MODULES`.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

import structlog
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    CategoryAiState,
    CategoryOrigin,
    MediaVariantKind,
    MediaVariantStatus,
    ThumbnailStatus,
)
from affilio.core.errors import AppError
from affilio.modules.media.models import MediaAsset
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import reup
from affilio.modules.studio.models import StudioAsset

log = structlog.get_logger("affilio.studio.categorize")

MAX_IMAGE_BYTES = 2_000_000
CALL_TIMEOUT_SECONDS = 30.0
# A source whose thumbnail never arrives is categorised from its text after this long.
THUMBNAIL_WAIT = timedelta(minutes=5)
NONE = "none"

SYSTEM_PROMPT = """You file short videos into a shop's product categories.

You get the shop's category list (numbered), and for one video: its title, the description and \
hashtags from the platform it came from (often Chinese), the creator's name, and sometimes one \
frame of the video.

Answer with the number of the single category whose products this video would best help sell, \
judging by what is shown and talked about. Answer "none" when no category fits reasonably; do \
not force a fit. Choose only from the list."""


class CategorizerError(Exception):
    """AI could not choose. The message is safe to log."""


@dataclass(frozen=True, slots=True)
class CategoryRequest:
    categories: list[str]  # names, in the order they are numbered
    title: str
    description: str | None = None
    hashtags: list[str] = field(default_factory=list)
    creator: str | None = None
    collection: str | None = None
    image_jpeg: bytes | None = None


class Categorizer(Protocol):
    def choose(self, request: CategoryRequest) -> int | None:
        """The index of the chosen category in `request.categories`, or None for no fit."""


def user_content(request: CategoryRequest) -> list[dict]:
    facts = {
        "categories": {str(i + 1): name for i, name in enumerate(request.categories)},
        "video": {
            "title": request.title,
            "description": request.description,
            "hashtags": request.hashtags,
            "creator": request.creator,
            "collection": request.collection,
        },
    }
    content: list[dict] = []
    if request.image_jpeg:
        content.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(request.image_jpeg).decode(),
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
            "category": {"type": "string", "enum": [*(str(i + 1) for i in range(count)), NONE]}
        },
        "required": ["category"],
        "additionalProperties": False,
    }


class ClaudeCategorizer:
    def __init__(self, settings: Settings) -> None:
        import anthropic

        if settings.anthropic_api_key is None:
            raise CategorizerError("ANTHROPIC_API_KEY is not set")
        # The worker does one thing at a time, and categorising is the last thing it does. While
        # Claude is asked, an import that arrives waits: at most about a minute (30 s, one
        # retry), which also stays inside the worker's 120 s heartbeat.
        self._client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=CALL_TIMEOUT_SECONDS,
            max_retries=1,
        )
        self._model = settings.ai_caption_model

    def choose(self, request: CategoryRequest) -> int | None:
        import anthropic

        try:
            response = self._client.beta.messages.create(
                model=self._model,
                max_tokens=1_000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM_PROMPT,
                output_config={
                    "effort": "low",
                    "format": {
                        "type": "json_schema",
                        "schema": output_schema(len(request.categories)),
                    },
                },
                messages=[{"role": "user", "content": user_content(request)}],
            )
        except anthropic.APIError as exc:
            raise CategorizerError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
        if response.stop_reason == "refusal":
            raise CategorizerError("the model declined")
        text = next((b.text for b in response.content if b.type == "text"), "")
        return parse_choice(text, len(request.categories))


def parse_choice(text: str, count: int) -> int | None:
    """The model's answer as an index; anything outside the list is an error, never a guess."""
    try:
        answer = str(json.loads(text)["category"]).strip()
    except (ValueError, KeyError, TypeError) as exc:
        raise CategorizerError("unreadable answer") from exc
    if answer == NONE:
        return None
    if not answer.isdigit() or not 1 <= int(answer) <= count:
        raise CategorizerError("answer outside the category list")
    return int(answer) - 1


def _thumbnail(asset: MediaAsset, registry: MediaRootRegistry) -> bytes | None:
    variant = asset.variant(MediaVariantKind.THUMBNAIL)
    if variant is None or variant.status != MediaVariantStatus.PRESENT:
        return None
    try:
        path = registry.resolve_variant(variant)
        if path.stat().st_size > MAX_IMAGE_BYTES:
            return None
        return path.read_bytes()
    except (OSError, AppError, ValueError):
        return None


def _next(session: Session, now: datetime) -> StudioAsset | None:
    return session.scalar(
        select(StudioAsset)
        .join(MediaAsset, MediaAsset.id == StudioAsset.media_asset_id)
        .options(selectinload(StudioAsset.media_asset).selectinload(MediaAsset.variants))
        .where(
            StudioAsset.category_ai_state == CategoryAiState.PENDING,
            StudioAsset.source_platform.is_not(None),
            or_(
                MediaAsset.thumbnail_status != ThumbnailStatus.PENDING,
                StudioAsset.updated_at < now - THUMBNAIL_WAIT,
            ),
        )
        .order_by(StudioAsset.updated_at, StudioAsset.id)
        .limit(1)
    )


def _give_up(session_factory: sessionmaker[Session], reason: str) -> bool:
    with session_factory() as session:
        row = session.scalar(
            select(StudioAsset)
            .where(StudioAsset.category_ai_state == CategoryAiState.PENDING)
            .order_by(StudioAsset.updated_at, StudioAsset.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if row is None:
            return False
        row.category_ai_state = CategoryAiState.FAILED
        log.warning("reup.categorize.failed", source_id=str(row.id), reason=reason)
        session.commit()
    return True


def run_next(
    session_factory: sessionmaker[Session],
    settings: Settings,
    registry: MediaRootRegistry,
    *,
    categorizer: Categorizer | None = None,
    now: datetime | None = None,
) -> bool:
    """File one waiting source. Returns True if one was handled (whatever the outcome)."""
    now = now or datetime.now(UTC)
    if categorizer is None and not reup.ai_available(settings):
        # Asked for while AI was set up, and the key is gone since: say so instead of waiting.
        return _give_up(session_factory, "AI is not set up on this server")
    with session_factory() as session:
        row = _next(session, now)
        if row is None:
            return False
        source_id, organization_id = row.id, row.organization_id
        choices = reup.category_choices(session, organization_id)
        details = row.source_details or {}
        request = CategoryRequest(
            categories=[c.name for c in choices],
            title=row.media_asset.title or "",
            description=details.get("description"),
            hashtags=list(details.get("hashtags") or []),
            creator=row.creator_name,
            collection=(details.get("collection") or {}).get("name"),
            image_jpeg=_thumbnail(row.media_asset, registry),
        )
        choice_ids = [c.id for c in choices]
    # Nothing is held open while Claude is asked.
    chosen: uuid.UUID | None = None
    failure: str | None = None
    if not choice_ids:
        failure = "no product categories exist"
    else:
        try:
            index = (categorizer or ClaudeCategorizer(settings)).choose(request)
            if index is not None and not 0 <= index < len(choice_ids):
                raise CategorizerError("answer outside the category list")
            chosen = choice_ids[index] if index is not None else None
        except CategorizerError as exc:
            failure = str(exc)
        except Exception as exc:
            failure = f"unexpected {type(exc).__name__}"
    with session_factory() as session:
        row = session.get(StudioAsset, source_id, with_for_update=True)
        if row is None or row.category_ai_state != CategoryAiState.PENDING:
            return True  # a person chose meanwhile: their choice stands
        if failure is not None:
            row.category_ai_state = CategoryAiState.FAILED
            log.warning("reup.categorize.failed", source_id=str(source_id), reason=failure)
        else:
            row.category_ai_state = None
            if chosen is not None:
                row.category_id, row.category_origin = chosen, CategoryOrigin.AI
        record_audit(
            session,
            organization_id=organization_id,
            identity=None,
            action="reup.source_categorized",
            entity_type="studio_asset",
            entity_id=source_id,
            data={
                "by": "ai",
                "category_id": str(chosen) if chosen else None,
                "failed": failure is not None,
                "with_image": request.image_jpeg is not None,
            },
        )
        session.commit()
    return True
