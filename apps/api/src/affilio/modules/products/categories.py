"""A product's place in the organization's product categories (owner, 2026-12-16).

A Page says which product categories its posts may carry. Products arrive from research
without one, so a person files them (several at once), or asks AI to: the server's worker
takes one waiting product at a time, shows the model the product's name, the free-text
category it arrived with, its seller and its first picture, and files it under the
category chosen from the
organization's own list. When nothing on the list fits, the model may name a new, broad
category (owner, 2026-12-16: "can AI add one when it sees the need?"): it is created under
the product-category root and the product is filed there. "none" leaves the product
unfiled. A category chosen by AI is marked `ai`; a person's choice is never overwritten, and
ingest never writes the field (ADR 0014).

Nobody has to ask (owner, 2026-12-16: "can AFFILIO file products by itself?"): a product
that has no category and that neither a person nor AI has looked at is taken by the worker
too, once, when AI is set up and product categories exist. "Looked at" is `category_origin`:
`ai` after AI answered (also when it found no fit), `operator` after a person chose, also
"no category". The button asks again for those AI left unfiled, e.g. after new categories.

The call mirrors `studio.categorize` (which files videos). It is repeated here because
`products` comes before `studio` in `DOMAIN_MODULES`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from affilio.core import llm
from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import CategoryAiState, CategoryFacet, CategoryOrigin
from affilio.core.errors import AppError
from affilio.modules.ai import service as ai_service
from affilio.modules.products.models import Product
from affilio.modules.taxonomy import service as taxonomy_service
from affilio.modules.taxonomy.models import ContentCategory
from affilio.modules.taxonomy.schemas import CategoryCreate

log = structlog.get_logger("affilio.products.categories")

CALL_TIMEOUT_SECONDS = 30.0
NONE = "none"
# The same kind of work as filing a video, so it follows the same choice of model.
AI_JOB = "source_category"

SYSTEM_PROMPT = """You file a shop's products into the shop's own product categories.

You get the category list (numbered) and one product: its name (often Vietnamese), the \
category text it came with, if any, its seller, and sometimes the product's picture.

Answer with the number of the single category the product belongs to. Do not force a fit. \
When no category fits reasonably, answer "none"."""

MAY_ADD_PROMPT = """

When no listed category fits and you can tell what kind of product it is, answer "new" and \
give "new_name": a category to add to the list. Make it broad, the way a shop names a \
department (for example "Thực phẩm & Đồ uống", "Nhà cửa & Đời sống", "Thú cưng"), so that many \
other products belong to it too; never the product's own name or brand. Vietnamese, two to \
five words. Prefer an existing category whenever one fits."""

NEW = "new"
NEW_NAME_MAX = 60
# Above this many categories AI stops adding: the list is then for people to tidy.
MAX_CATEGORIES_AI_ADDS_TO = 40


class ProductCategoryError(AppError):
    status_code = 422
    code = "invalid_product_category"


class CategorizerError(Exception):
    """AI could not choose. The message is safe to log."""


@dataclass(frozen=True, slots=True)
class CategoryRequest:
    categories: list[str]  # paths, in the order they are numbered
    name: str
    category_text: str | None = None
    seller: str | None = None
    # The product's first picture, by address: the provider fetches it, this server does not.
    image_url: str | None = None
    # Whether the model may name a new category when none fits.
    may_add: bool = False


class Categorizer(Protocol):
    def choose(self, request: CategoryRequest) -> int | str | None:
        """The index of the chosen category in `request.categories`; a name, for a category
        to add (only when `request.may_add`); or None for no fit."""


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


def clean_new_name(value: object) -> str | None:
    """A category name as it may be created: one line, not too long, not empty."""
    text = " ".join(str(value or "").replace("/", " ").split())[:NEW_NAME_MAX].strip()
    return text if len(text) >= 2 else None


def parse_answer(text: str, count: int, may_add: bool) -> int | str | None:
    """As `parse_choice`, and a new category's name when the model was allowed to give one."""
    try:
        data = json.loads(text)
        answer = str(data["category"]).strip()
    except (ValueError, KeyError, TypeError) as exc:
        raise CategorizerError("unreadable answer") from exc
    if answer != NEW:
        return parse_choice(text, count)
    name = clean_new_name(data.get("new_name")) if may_add else None
    if name is None:
        raise CategorizerError("a new category without a usable name")
    return name


class ClaudeCategorizer:
    def __init__(self, settings: Settings, choice: llm.Choice) -> None:
        self.choice = choice
        self.used_picture = False  # whether the last answer was given with the picture
        try:
            self._llm = llm.client_for(
                settings, choice, timeout=CALL_TIMEOUT_SECONDS, max_retries=1
            )
        except llm.LlmError as exc:
            raise CategorizerError(exc.message) from exc

    def choose(self, request: CategoryRequest) -> int | str | None:
        count = len(request.categories)
        facts = {
            "categories": {str(i + 1): name for i, name in enumerate(request.categories)},
            "product": {
                "name": request.name,
                "category_text": request.category_text,
                "seller": request.seller,
            },
        }
        schema = {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": [
                        *(str(i + 1) for i in range(count)),
                        NONE,
                        *([NEW] if request.may_add else []),
                    ],
                },
                **({"new_name": {"type": "string"}} if request.may_add else {}),
            },
            "required": ["category", *(["new_name"] if request.may_add else [])],
            "additionalProperties": False,
        }
        text = json.dumps(facts, ensure_ascii=False)
        picture = request.image_url if self.choice.images else None

        def ask(with_picture: bool) -> llm.LlmAnswer:
            content: object = text
            if with_picture:
                content = [
                    {"type": "image", "source": {"type": "url", "url": picture}},
                    {"type": "text", "text": text + "\n\nThe image is the product's picture."},
                ]
            system = SYSTEM_PROMPT + (MAY_ADD_PROMPT if request.may_add else "")
            return self._llm.ask(
                self.choice.model, llm.LlmRequest(system, content, schema, max_tokens=500)
            )

        try:
            try:
                answer = ask(bool(picture))
            except llm.LlmError as exc:
                # A picture the provider cannot fetch or read must not cost the product its
                # category: ask once more from the words alone.
                if not picture or exc.code != "failed":
                    raise
                self.used_picture = False
                answer = ask(False)
            else:
                self.used_picture = bool(picture)
        except llm.LlmError as exc:
            raise CategorizerError(exc.message) from exc
        return parse_answer(answer.text, count, request.may_add)


def first_picture(images: list[str] | None) -> str | None:
    """The first picture with an https address, or None."""
    return next((u for u in images or [] if isinstance(u, str) and u.startswith("https://")), None)


def ai_available(settings: Settings) -> bool:
    return settings.anthropic_api_key is not None


def choices(session: Session, organization_id: uuid.UUID) -> list[ContentCategory]:
    """The product categories a product can be filed under, by path."""
    tree = taxonomy_service.load_tree(session, organization_id)
    return sorted(
        tree.facet_values(CategoryFacet.PRODUCT_CATEGORY),
        key=lambda c: (tree.path(c.id).lower(), c.id),
    )


def label(tree: taxonomy_service.CategoryTree, category: ContentCategory) -> str:
    """ "Thú cưng / Đồ ăn": the category under its parents, without the root they all share."""
    above = [c.name for c in reversed(tree.ancestors(category.id))][1:]
    return " / ".join([*above, category.name])


def add(session: Session, organization_id: uuid.UUID, name: str) -> ContentCategory:
    """The product category of this name: the one that exists, else a new one directly under
    the product-category root. Flushes."""
    cleaned = clean_new_name(name)
    if cleaned is None:
        raise ProductCategoryError("Give the category a name")
    tree = taxonomy_service.load_tree(session, organization_id)
    existing = tree.find_facet_value(CategoryFacet.PRODUCT_CATEGORY, cleaned)
    if existing is not None:
        return existing
    root = tree.facet_root(CategoryFacet.PRODUCT_CATEGORY)
    if root is None:
        raise ProductCategoryError("Product categories are not set up yet (Settings → Categories)")
    return taxonomy_service.create_category(
        session, organization_id, CategoryCreate(name=cleaned, parent_id=root.id)
    )


def _may_add(settings: Settings, tree: taxonomy_service.CategoryTree, count: int) -> bool:
    return (
        settings.product_categories_ai_adds
        and tree.facet_root(CategoryFacet.PRODUCT_CATEGORY) is not None
        and count < MAX_CATEGORIES_AI_ADDS_TO
    )


def _rows(
    session: Session, organization_id: uuid.UUID, ids: list[uuid.UUID] | None
) -> list[Product]:
    stmt = select(Product).where(Product.organization_id == organization_id)
    if ids is None:
        # Every product without a category, except where a person said "no category".
        stmt = stmt.where(
            Product.category_id.is_(None),
            Product.category_origin.is_distinct_from(CategoryOrigin.OPERATOR),
        )
    else:
        stmt = stmt.where(Product.id.in_(ids))
    return list(session.scalars(stmt.order_by(Product.id).with_for_update()))


def assign(
    session: Session,
    organization_id: uuid.UUID,
    ids: list[uuid.UUID],
    category_id: uuid.UUID | None,
    *,
    identity,
) -> int:
    """A person files these products under one category (or none). Flushes; returns how many
    changed. A question to AI still waiting for one of them is dropped: the person decided."""
    if category_id is not None and category_id not in {
        c.id for c in choices(session, organization_id)
    }:
        raise ProductCategoryError("Choose one of the product categories")
    changed = 0
    for product in _rows(session, organization_id, ids):
        if (
            product.category_id == category_id
            and product.category_ai_state is None
            and product.category_origin == CategoryOrigin.OPERATOR
        ):
            continue
        product.category_id = category_id
        product.category_origin = CategoryOrigin.OPERATOR  # also for "no category"
        product.category_ai_state = None
        changed += 1
        record_audit(
            session,
            organization_id=organization_id,
            identity=identity,
            action="product.categorized",
            entity_type="product",
            entity_id=product.id,
            data={"by": "person", "category_id": str(category_id) if category_id else None},
        )
    session.flush()
    return changed


def ask_ai(session: Session, organization_id: uuid.UUID, ids: list[uuid.UUID] | None) -> int:
    """Mark these products (or every product without a category) as waiting for AI. A product
    a person filed is left alone unless it was named. Flushes; returns how many wait."""
    asked = 0
    for product in _rows(session, organization_id, ids):
        if product.category_ai_state != CategoryAiState.PENDING:
            product.category_ai_state = CategoryAiState.PENDING
            asked += 1
    session.flush()
    return asked


def _settle(
    session_factory: sessionmaker[Session],
    product_id: uuid.UUID,
    *,
    chosen: uuid.UUID | None,
    failure: str | None,
    state_seen: CategoryAiState | None,
    new_name: str | None = None,
) -> None:
    with session_factory() as session:
        row = session.get(Product, product_id, with_for_update=True)
        if (
            row is None
            or row.category_ai_state != state_seen
            or (state_seen is None and row.category_origin is not None)
        ):
            return  # a person chose meanwhile: their choice stands
        added = False
        if failure is None and new_name is not None:
            try:
                before = {c.id for c in choices(session, row.organization_id)}
                chosen = add(session, row.organization_id, new_name).id
                added = chosen not in before
            except AppError as exc:
                failure = f"could not add the category: {exc.message[:120]}"
        if failure is not None:
            row.category_ai_state = CategoryAiState.FAILED
            log.warning("product.categorize.failed", product_id=str(product_id), reason=failure)
        else:
            row.category_ai_state = None
            row.category_origin = CategoryOrigin.AI  # AI looked, also when nothing fits
            if chosen is not None:
                row.category_id = chosen
        record_audit(
            session,
            organization_id=row.organization_id,
            identity=None,
            action="product.categorized",
            entity_type="product",
            entity_id=product_id,
            data={
                "by": "ai",
                "category_id": str(chosen) if chosen else None,
                "failed": failure is not None,
                "category_added": new_name if added else None,
            },
        )
        session.commit()


def run_next(
    session_factory: sessionmaker[Session],
    settings: Settings,
    *,
    categorizer: Categorizer | None = None,
) -> bool:
    """File one waiting product. Returns True if one was handled (whatever the outcome)."""
    can_ask = categorizer is not None or ai_available(settings)
    with session_factory() as session:
        row = session.scalar(
            select(Product)
            .where(Product.category_ai_state == CategoryAiState.PENDING)
            .order_by(Product.updated_at, Product.id)
            .limit(1)
        )
        if row is None and can_ask:
            # Nobody asked: a product nobody has looked at yet, when there is a list to
            # choose from. Without AI or without categories it simply waits.
            row = session.scalar(
                select(Product)
                .where(
                    Product.category_id.is_(None),
                    Product.category_ai_state.is_(None),
                    Product.category_origin.is_(None),
                )
                .order_by(Product.created_at, Product.id)
                .limit(1)
            )
            if row is not None:
                tree = taxonomy_service.load_tree(session, row.organization_id)
                count = len(choices(session, row.organization_id))
                if count == 0 and not _may_add(settings, tree, count):
                    row = None
        if row is None:
            return False
        state_seen = row.category_ai_state
        product_id, organization_id = row.id, row.organization_id
        tree = taxonomy_service.load_tree(session, organization_id)
        options = choices(session, organization_id)
        request = CategoryRequest(
            categories=[label(tree, c) for c in options],
            name=row.name,
            category_text=row.category,
            seller=row.seller_name,
            image_url=first_picture(row.images),
            may_add=_may_add(settings, tree, len(options)),
        )
        option_ids = [c.id for c in options]
        model = ai_service.choice_for(session, settings, organization_id, AI_JOB)
    # Nothing is held open while the model is asked.
    chosen: uuid.UUID | None = None
    new_name: str | None = None
    failure: str | None = None
    if categorizer is None and not ai_available(settings):
        failure = "AI is not set up on this server"
    elif not option_ids and not request.may_add:
        failure = "no product categories exist"
    else:
        try:
            answer = (categorizer or ClaudeCategorizer(settings, model)).choose(request)
            if isinstance(answer, str):
                new_name = clean_new_name(answer) if request.may_add else None
                if new_name is None:
                    raise CategorizerError("a new category that was not asked for")
            elif answer is not None:
                if not 0 <= answer < len(option_ids):
                    raise CategorizerError("answer outside the category list")
                chosen = option_ids[answer]
        except CategorizerError as exc:
            failure = str(exc)
        except Exception as exc:
            failure = f"unexpected {type(exc).__name__}"
    _settle(
        session_factory,
        product_id,
        chosen=chosen,
        failure=failure,
        state_seen=state_seen,
        new_name=new_name,
    )
    return True
