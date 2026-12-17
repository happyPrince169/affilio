"""AI captions for planned posts (R1.11).

The planner creates each post with the Page's template caption and `caption_source =
pending_ai`. The publisher worker then asks Claude for a caption in the Page's voice, a few posts
per tick, and replaces the placeholder while the post still waits for review. A caption a person
edited (`human`) is never overwritten. After `ai_caption_max_attempts` failures the template
caption stays. Fully automatic Pages are approved once their caption is settled.

Claude only writes text from facts AFFILIO gives it (product name, price, category, video title);
it never invents product claims, and Facebook's affiliate disclosure is always kept.
"""

from __future__ import annotations

import base64
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.core import llm
from affilio.core.config import Settings
from affilio.core.enums import (
    CaptionSource,
    MediaVariantKind,
    MediaVariantStatus,
    PlannedBy,
    ProductsChosenBy,
)
from affilio.core.errors import AppError
from affilio.modules.ai import service as ai_service
from affilio.modules.autopilot import planner, today
from affilio.modules.autopilot.schemas import ApproveItem
from affilio.modules.identity.models import Organization
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.publishing import service as publishing_service
from affilio.modules.publishing.models import PublicationJob

log = structlog.get_logger("affilio.autopilot.captions")

DISCLOSURE_COMMENT = "Link sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)"
MAX_CAPTION_CHARS = 1_200
MAX_HASHTAGS = 10

SYSTEM_PROMPT = """You write Facebook Reels captions in Vietnamese for a shop's Page.

The Page's own settings are the only instruction on how a caption is written (owner,
2026-12-17). Nothing below adds to them.
- "page_voice" is what the operator wrote for this Page. Write exactly what it asks for and
  nothing it does not ask for: no extra line, no hook, no question, no call to action, no
  product talk, no extra emoji or hashtags. If it asks for the title and hashtags only, the
  caption is the video's title, as given, and nothing else.
- "page_template", when given, is the shape the operator wants: {title} the video's title,
  {product_name} {price} {category} the first product's, {hashtags} where the tags go. Keep
  its order of lines and its fixed wording and fill it with this post's facts; a line whose
  facts are missing is left out. Where "page_voice" and "page_template" disagree,
  "page_voice" wins.
- Only when the Page gave neither: natural, lively Vietnamese, a strong first line, 2-3
  short lines, a few fitting emoji, and wording that differs from the Page's recent captions.

What is not style and always holds:
- Facts: use ONLY what is given (product names, prices, category, video title). Never invent
  materials, sizes, discounts, results or claims, and never a price you were not given.
- "links_line": when true, end the caption with this exact line:
  "Link sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)"
  When false, do not write that line and do not mention links, comments or buying.
- Hashtags go in "hashtags" only, never in the caption text (they are added after it when
  the post goes out), without the '#', no spaces inside a tag, at most 10. When the Page
  names its hashtags (in its voice or template), use exactly those, in its order, and add
  others only if its instructions ask for more. When it names none, 2-6 tags that fit.
- "products_only_linked": when true, the post's products were added beside the video and are
  not what the video shows. Unless the Page's settings say otherwise, write about the video
  only and do not name a product, its price or its category.
- "operator_instruction": when given, a person read "current_caption" and asks for that
  change to this one post. It comes before the Page's settings; keep what they did not ask
  to change. It never lifts the rule on facts, and the links line follows "links_line".
- Answer with the JSON object only."""

OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["caption", "hashtags"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class CaptionRequest:
    page_name: str
    page_voice: str | None
    video_title: str
    products: list[dict]  # name, price, category
    has_links: bool
    recent_captions: list[str]
    # A frame from the video (the library thumbnail, JPEG), so the caption can match what is
    # on screen. Optional: without it the caption uses the facts alone.
    image_jpeg: bytes | None = None
    # Whether the caption ends with the links line. A post with links has it, unless the Page
    # has caption settings of its own and none of them speaks of the link (owner, 2026-12-17:
    # "only the title and hashtags").
    links_line: bool | None = None
    # The Page's own caption template for this kind of post (with or without the video's
    # product), as the operator wrote it: the shape the caption should have.
    page_template: str | None = None
    # The products were added by Autopilot beside the video: the caption is about the video.
    products_only_linked: bool = False
    # What a person asked to change, and the caption they read when they asked.
    instruction: str | None = None
    current_caption: str | None = None


@dataclass(frozen=True, slots=True)
class CaptionResult:
    caption: str
    hashtags: list[str]


class CaptionWriterError(Exception):
    pass


class CaptionWriter(Protocol):
    def write(self, request: CaptionRequest) -> CaptionResult: ...


@dataclass(frozen=True, slots=True)
class StyleRequest:
    page_name: str
    current_voice: str | None
    product_samples: list[str]
    video_samples: list[str]


@dataclass(frozen=True, slots=True)
class StyleSuggestion:
    voice: str
    caption_template: str
    no_link_template: str


STYLE_SYSTEM_PROMPT = """You set up the caption style of a Vietnamese shop's Facebook Page.

From the Page name and samples of what it posts, write in Vietnamese:
- voice: 2-4 sentences: who the Page talks to, tone, emoji use, typical hashtags.
- caption_template: a lively caption template used when AI is unavailable. Only these
  placeholders are allowed: {product_name} {price} {category} {hashtags}. 2-4 short lines, a
  hook first. It MUST contain the exact line
  "Link sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)".
- no_link_template: a short template for videos without an affiliate link. Only the placeholder
  {title} is allowed; no prices, no buying, no links. 1-3 lines that invite people to follow.
No other placeholders, no curly braces except the placeholders. Answer with the JSON object only."""

STYLE_SCHEMA = {
    "type": "object",
    "properties": {
        "voice": {"type": "string"},
        "caption_template": {"type": "string"},
        "no_link_template": {"type": "string"},
    },
    "required": ["voice", "caption_template", "no_link_template"],
    "additionalProperties": False,
}


def user_content(request: CaptionRequest) -> list[dict]:
    """The user turn: the video frame (when there is one) before the facts."""
    blocks: list[dict] = []
    if request.image_jpeg:
        blocks.append(
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/jpeg",
                    "data": base64.b64encode(request.image_jpeg).decode(),
                },
            }
        )
    text = user_prompt(request)
    if request.image_jpeg:
        text = (
            "The image is one frame of the video. Use what is clearly visible (people, setting, "
            "colours, mood) to make the caption fit; do not guess details you cannot see.\n\n"
            + text
        )
    blocks.append({"type": "text", "text": text})
    return blocks


def user_prompt(request: CaptionRequest) -> str:
    facts = {
        "page": request.page_name,
        "page_voice": request.page_voice or "Friendly, short, practical; for Vietnamese shoppers.",
        "video_title": request.video_title,
        "products": request.products,
        "has_affiliate_links": request.has_links,
        "links_line": wants_links_line(request),
        "recent_captions_of_this_page": request.recent_captions,
    }
    if request.page_template:
        facts["page_template"] = request.page_template
    if request.products_only_linked:
        facts["products_only_linked"] = True
    if request.instruction:
        facts["operator_instruction"] = request.instruction
        facts["current_caption"] = request.current_caption
    return "Write the caption for this post.\n\n" + json.dumps(facts, ensure_ascii=False, indent=2)


def wants_links_line(request: CaptionRequest) -> bool:
    return request.has_links if request.links_line is None else request.links_line


def page_keeps_links_line(voice: str | None, template: str | None) -> bool:
    """A Page that set nothing keeps the links line. A Page with instructions or a template
    of its own keeps it only when one of them speaks of the link."""
    given = [text for text in (voice, template) if (text or "").strip()]
    return not given or any("link" in text.lower() for text in given)


def clean(result: CaptionResult, *, has_links: bool) -> CaptionResult:
    """Keep the links line when it is wanted (`has_links`), take it out when it is not, bound
    the length, tidy hashtags."""
    text = result.caption.strip()[:MAX_CAPTION_CHARS].strip()
    if not has_links:
        text = text.replace(DISCLOSURE_COMMENT, "").strip()
    if not text:
        raise CaptionWriterError("empty caption")
    if has_links and DISCLOSURE_COMMENT not in text:
        text = f"{text}\n{DISCLOSURE_COMMENT}"
    tags: list[str] = []
    for tag in result.hashtags:
        tag = tag.strip().lstrip("#").replace(" ", "")
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag[:50])
    return CaptionResult(caption=text, hashtags=tags[:MAX_HASHTAGS])


class ClaudeCaptionWriter:
    """The caption asked of the model chosen for the job (`affilio.core.llm`): structured
    JSON output, and the provider's own fallback when a model declines."""

    def __init__(self, settings: Settings, choice: llm.Choice | None = None) -> None:
        self.choice = choice or llm.default_choice(settings, "caption")
        try:
            self._llm = llm.client_for(settings, self.choice, timeout=120.0, max_retries=2)
        except llm.LlmError as exc:
            raise CaptionWriterError(exc.message) from exc
        self._model = self.choice.model

    @property
    def _client(self):
        return self._llm.client

    @_client.setter
    def _client(self, client) -> None:
        self._llm.client = client

    def _ask(self, system: str, content, schema: dict) -> dict:
        try:
            answer = self._llm.ask(
                self._model, llm.LlmRequest(system, content, schema, max_tokens=4_000)
            )
        except llm.LlmError as exc:
            raise CaptionWriterError(exc.message) from exc
        try:
            data = json.loads(answer.text)
        except ValueError as exc:
            raise CaptionWriterError("unreadable answer") from exc
        if not isinstance(data, dict):
            raise CaptionWriterError("unreadable answer")
        return data

    def write(self, request: CaptionRequest) -> CaptionResult:
        data = self._ask(SYSTEM_PROMPT, user_content(request), OUTPUT_SCHEMA)
        try:
            return CaptionResult(caption=str(data["caption"]), hashtags=list(data["hashtags"]))
        except (KeyError, TypeError) as exc:
            raise CaptionWriterError("unreadable answer") from exc

    def suggest_style(self, request: StyleRequest) -> StyleSuggestion:
        facts = {
            "page": request.page_name,
            "current_voice": request.current_voice,
            "products_it_sells": request.product_samples,
            "videos_it_posts": request.video_samples,
        }
        data = self._ask(
            STYLE_SYSTEM_PROMPT,
            "Set up this Page.\n\n" + json.dumps(facts, ensure_ascii=False, indent=2),
            STYLE_SCHEMA,
        )
        try:
            return StyleSuggestion(
                voice=str(data["voice"]).strip(),
                caption_template=str(data["caption_template"]).strip(),
                no_link_template=str(data["no_link_template"]).strip(),
            )
        except (KeyError, TypeError) as exc:
            raise CaptionWriterError("unreadable answer") from exc


def _writer(settings: Settings) -> CaptionWriter | None:
    if settings.anthropic_api_key is None:
        return None
    return ClaudeCaptionWriter(settings)


def _writer_for(
    settings: Settings, session: Session, organization_id: uuid.UUID
) -> CaptionWriter | None:
    """The writer of this organization's captions: the model it chose for the job."""
    writer = _writer(settings)
    if isinstance(writer, ClaudeCaptionWriter):
        choice = ai_service.choice_for(session, settings, organization_id, "caption")
        if choice.key != writer.choice.key:
            writer = ClaudeCaptionWriter(settings, choice)
    return writer


def _request_for(session: Session, job: PublicationJob, settings: Settings) -> CaptionRequest:
    links = sorted(job.links, key=lambda pl: pl.position)
    products = []
    for pl in links:
        product = pl.affiliate_link.product if pl.affiliate_link is not None else None
        if product is not None:
            products.append(
                {
                    "name": product.name,
                    "price_vnd": planner.format_price(product.observed_price) or None,
                    "category": product.category,
                }
            )
    recent = publishing_service.recent_captions(
        session, job.organization_id, job.social_account_id, exclude_id=job.id, limit=5
    )
    account = job.social_account
    # The same choice the planner makes: the product template when the video has a product
    # of its own, otherwise the one for videos without a link.
    own_product = bool(links) and job.products_chosen_by != ProductsChosenBy.AUTOPILOT
    template = account.caption_template if own_product else account.no_link_caption_template
    return CaptionRequest(
        page_name=account.display_name,
        page_voice=account.caption_voice,
        page_template=(template or "").strip() or None,
        links_line=bool(links) and page_keeps_links_line(account.caption_voice, template),
        video_title=job.media_asset.title if job.media_asset is not None else (job.title or ""),
        products=products,
        has_links=bool(links),
        recent_captions=recent,
        image_jpeg=_thumbnail_bytes(job, settings),
        products_only_linked=bool(links) and job.products_chosen_by == ProductsChosenBy.AUTOPILOT,
        instruction=job.caption_instruction,
        current_caption=job.caption if job.caption_instruction else None,
    )


MAX_IMAGE_BYTES = 2_000_000


def _thumbnail_bytes(job: PublicationJob, settings: Settings) -> bytes | None:
    """The video's library thumbnail, read through the thumbnails root (read-only here)."""
    asset = job.media_asset
    variant = asset.variant(MediaVariantKind.THUMBNAIL) if asset is not None else None
    if variant is None or variant.status != MediaVariantStatus.PRESENT:
        return None
    try:
        path = MediaRootRegistry.from_settings(settings).resolve_variant(variant)
        if path.stat().st_size > MAX_IMAGE_BYTES:
            return None
        return path.read_bytes()
    except (OSError, AppError, ValueError):
        return None


def fill_pending(
    session_factory, settings: Settings, *, writer: CaptionWriter | None = None
) -> int:
    """Write captions for up to `ai_captions_per_run` posts. Returns how many were settled."""
    with session_factory() as session:
        ids = list(
            session.scalars(
                select(PublicationJob.id)
                .where(
                    PublicationJob.caption_source == CaptionSource.PENDING_AI,
                    PublicationJob.planned_by == PlannedBy.AUTOPILOT,
                )
                .order_by(PublicationJob.scheduled_at)
                .limit(settings.ai_captions_per_run)
            )
        )
    if not ids:
        return 0
    given, writers = writer, {}  # a writer per organization: each chose its model
    settled = 0
    for job_id in ids:
        with session_factory() as session:
            job = session.scalar(
                select(PublicationJob)
                .where(PublicationJob.id == job_id)
                .with_for_update(skip_locked=True)
            )
            if job is None or job.caption_source != CaptionSource.PENDING_AI:
                continue
            if job.status not in today.PENDING:
                job.caption_source = CaptionSource.TEMPLATE  # moved on; keep what it has
                session.commit()
                continue
            writer = given
            if writer is None:
                if job.organization_id not in writers:
                    writers[job.organization_id] = _writer_for(
                        settings, session, job.organization_id
                    )
                writer = writers[job.organization_id]
            result: CaptionResult | None = None
            if writer is not None:
                try:
                    request = _request_for(session, job, settings)
                    result = clean(writer.write(request), has_links=wants_links_line(request))
                except CaptionWriterError as exc:
                    job.caption_attempts += 1
                    log.warning(
                        "autopilot.caption_failed", job_id=str(job.id), error=str(exc)[:200]
                    )
            if result is not None:
                publishing_service.set_generated_caption(
                    session, job, caption=result.caption, hashtags=result.hashtags
                )
                job.caption_source = CaptionSource.AI
                job.caption_settings_key = planner.caption_settings_key(job.social_account)
            elif writer is None or job.caption_attempts >= settings.ai_caption_max_attempts:
                job.caption_source = CaptionSource.TEMPLATE  # give up: the template stays
                # Not asked again at every plan: only when the Page's settings change next.
                job.caption_settings_key = planner.caption_settings_key(job.social_account)
            else:
                session.commit()
                continue
            session.commit()
            settled += 1
            _auto_approve(session, settings, job)
    return settled


def _auto_approve(session: Session, settings: Settings, job: PublicationJob) -> None:
    """Fully automatic Pages: approve and schedule once the caption is settled."""
    if not job.social_account.auto_approve or job.status not in today.PENDING:
        return
    if job.products_chosen_by == ProductsChosenBy.AUTOPILOT:
        return  # a person looks at the products Autopilot chose before the post goes out
    organization = session.get(Organization, job.organization_id)
    if organization is None:
        return
    try:
        [result] = today.approve_all(
            session,
            settings,
            organization,
            [ApproveItem(id=job.id, version=job.version)],
            identity=planner.system_identity(organization),
            now=datetime.now(UTC),
        )
        session.commit()
        if not result.ok:
            log.warning("autopilot.auto_approve_failed", job_id=str(job.id), error=result.error)
    except AppError as exc:
        session.rollback()
        log.warning("autopilot.auto_approve_failed", job_id=str(job.id), error=exc.message)


__all__ = [
    "CaptionRequest",
    "CaptionResult",
    "CaptionWriter",
    "CaptionWriterError",
    "ClaudeCaptionWriter",
    "clean",
    "fill_pending",
]


# ============================================================================ Page style


def suggest_style(
    session: Session,
    settings: Settings,
    organization_id,
    account,
    *,
    writer=None,
) -> StyleSuggestion:
    """Ask Claude for a Page voice and both caption templates. Nothing is saved: the person
    reviews the suggestion in the Page's autopilot settings and saves it."""
    from affilio.modules.accounts import autopilot as page_rules

    writer = writer or _writer_for(settings, session, organization_id)
    if writer is None:
        raise CaptionWriterError("AI is not set up on the server (ANTHROPIC_API_KEY)")
    products, videos = publishing_service.page_samples(
        session, organization_id, account.id, limit=12
    )
    suggestion = writer.suggest_style(
        StyleRequest(
            page_name=account.display_name,
            current_voice=account.caption_voice,
            product_samples=products,
            video_samples=videos,
        )
    )
    template = suggestion.caption_template
    if DISCLOSURE_COMMENT not in template:
        template = f"{template}\n{DISCLOSURE_COMMENT}"
    try:
        page_rules.validate_caption_template(template)
        page_rules.validate_no_link_template(suggestion.no_link_template)
    except ValueError as exc:
        raise CaptionWriterError(f"the suggested template is not valid: {exc}") from exc
    return StyleSuggestion(
        voice=suggestion.voice[:2_000],
        caption_template=template[: page_rules.MAX_CAPTION_TEMPLATE_CHARS],
        no_link_template=suggestion.no_link_template[: page_rules.MAX_CAPTION_TEMPLATE_CHARS],
    )


def request_rewrite(
    session: Session, organization_id, job_ids: list, instruction: str | None = None
) -> int:
    """Mark posts waiting for review for a new AI caption (a person asked, so a caption they
    edited is rewritten too). `instruction` is what they want changed; without one the
    caption is written afresh. Returns how many were marked."""
    instruction = " ".join((instruction or "").split()) or None
    marked = 0
    for job_id in dict.fromkeys(job_ids):
        job = session.get(PublicationJob, job_id)
        if (
            job is None
            or job.organization_id != organization_id
            or job.planned_by != PlannedBy.AUTOPILOT
            or job.status not in today.PENDING
        ):
            continue
        job.caption_source = CaptionSource.PENDING_AI
        job.caption_attempts = 0
        job.caption_instruction = instruction
        marked += 1
    session.flush()
    return marked
