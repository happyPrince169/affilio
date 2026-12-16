"""Reup Studio, R0A-1: external sources, their classification, and what finals are made of.

Workspace rules are Studio's (`service._get`, `workspaces.accessible_ids`). Classification and
confirmation are operator statements; there is no approval and nothing here judges rights.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    CategoryAiState,
    CategoryFacet,
    CategoryOrigin,
    CategoryStatus,
    ClassificationOrigin,
    MediaAssetKind,
    SourceClass,
    StudioIdentification,
    StudioMediaType,
    StudioProcessingStatus,
    StudioSourceType,
    ThumbnailStatus,
)
from affilio.core.errors import AppError, NotFoundError
from affilio.core.redaction import Redactor
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import ingest as media_ingest
from affilio.modules.media import usage
from affilio.modules.media.models import MediaAsset
from affilio.modules.media.probe import FFprobe
from affilio.modules.media.roots import MediaRootRegistry, normalize_relative_path
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioAsset
from affilio.modules.studio.service import StudioConflictError, StudioError, _get
from affilio.modules.taxonomy import service as taxonomy_service
from affilio.modules.taxonomy.models import ContentCategory

BULK = 500
FILE_SUFFIX = re.compile(r"\.(mp4|mov|m4v|mkv|webm|avi)$", re.IGNORECASE)


class DuplicateSourceError(StudioConflictError):
    code = "duplicate_source"


# -------------------------------------------------------------------------- sources


# ------------------------------------------------------------------- categories (R1D)


def product_category(
    session: Session, organization_id: uuid.UUID, category_id: uuid.UUID
) -> ContentCategory:
    """An active product category of this organization: what a source can be filed under."""
    category = taxonomy_service.get_category(session, organization_id, category_id)
    if (
        category.facet != CategoryFacet.PRODUCT_CATEGORY
        or category.parent_id is None
        or category.status != CategoryStatus.ACTIVE
    ):
        raise StudioError("Choose an active product category")
    return category


def category_choices(session: Session, organization_id: uuid.UUID) -> list[ContentCategory]:
    tree = taxonomy_service.load_tree(session, organization_id)
    return sorted(
        tree.facet_values(CategoryFacet.PRODUCT_CATEGORY), key=lambda c: (c.name.lower(), c.id)
    )


def ai_available(settings: Settings) -> bool:
    return settings.anthropic_api_key is not None


def register_source(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    body: s.SourceRegistration,
    *,
    settings: Settings,
    registry: MediaRootRegistry,
    identity=None,
    title: str | None = None,
    verified_sha256: str | None = None,
) -> tuple[StudioAsset, bool]:
    """Register one file that lies in the workspace's own folder of the sources root. Called by
    a trusted import (R0B); reading the same file again returns the same source."""
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    relative = normalize_relative_path(body.relative_path)
    if not relative.startswith(f"{workspace.id}/"):
        raise NotFoundError("File not found")  # another workspace's folder does not exist here
    binding = registry.get("sources")
    if binding is None:
        raise StudioError("Reup has no sources folder configured (MEDIA_SOURCES_PATH)")
    roots = registry.ensure_db_roots(session, actor.organization_id)
    # One registration at a time per workspace: duplicates are decided before rows exist.
    session.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(str(workspace.id), 0x5E01)))
    )
    if body.source_video_id is not None:
        known = session.scalar(
            select(StudioAsset)
            .options(selectinload(StudioAsset.media_asset).selectinload(MediaAsset.variants))
            .where(
                StudioAsset.workspace_id == workspace.id,
                StudioAsset.source_platform == body.source_platform,
                StudioAsset.source_video_id == body.source_video_id,
            )
        )
        if known is not None:
            main = known.media_asset.main_variant()
            if main is not None and main.relative_path == relative:
                return known, False
            raise DuplicateSourceError(
                "This video is already in the workspace",
                details={"studio_asset_id": str(known.id)},
            )
    ctx = media_ingest.IngestContext.load(
        session,
        binding=binding,
        root=roots["sources"],
        organization_id=actor.organization_id,
        now=datetime.now(UTC),
        prober=FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds),
        redactor=Redactor.from_settings(settings),
    )
    try:
        with session.begin_nested():
            return _register(
                session,
                actor,
                workspace.id,
                ctx,
                relative,
                body,
                identity,
                title=title,
                verified_sha256=verified_sha256,
            )
    except AppError:
        session.expire_all()
        raise


def _register(
    session, actor, workspace_id, ctx, relative, body, identity, *, title, verified_sha256
):
    asset, created = media_ingest.register_source(
        ctx,
        relative,
        workspace_id=workspace_id,
        source_class=body.source_class,
        title=title,
        verified_sha256=verified_sha256,
    )
    if not created:
        known = session.scalar(select(StudioAsset).where(StudioAsset.media_asset_id == asset.id))
        if known is None or asset.workspace_id != workspace_id:
            raise StudioConflictError("This file is already registered")
        return known, False
    main = asset.main_variant()
    digest = main.content_hash if main is not None else None
    if body.sha256 is not None and body.sha256 != digest:
        raise StudioError("The file does not match its declared SHA-256")
    twin = session.scalar(
        select(StudioAsset).where(
            StudioAsset.workspace_id == workspace_id,
            StudioAsset.source_platform.is_not(None),
            StudioAsset.content_hash == digest,
        )
    )
    if twin is not None:
        raise DuplicateSourceError(
            "The same file is already in the workspace",
            details={"studio_asset_id": str(twin.id)},
        )
    stated = body.source_class != SourceClass.UNKNOWN
    category = None
    if body.category_id is not None:
        # Checked when the import began; a category archived since then is simply not applied.
        try:
            category = product_category(session, actor.organization_id, body.category_id)
        except AppError:
            category = None
    # R1E. Checked when the import began; a Page gone since then is simply not applied.
    target = None
    if body.target_account_id is not None:
        target = session.scalar(
            select(SocialAccount.id).where(
                SocialAccount.organization_id == actor.organization_id,
                SocialAccount.id == body.target_account_id,
            )
        )
    row = StudioAsset(
        organization_id=actor.organization_id,
        workspace_id=workspace_id,
        media_asset_id=asset.id,
        media_asset=asset,
        source_type=StudioSourceType.IMPORTED,
        media_type=StudioMediaType.VIDEO,
        processing_status=StudioProcessingStatus.QUEUED,
        identification=StudioIdentification.NOT_REQUIRED,
        review_notes=[],
        analysis={},
        content_hash=digest,
        source_platform=body.source_platform,
        source_url=body.source_url,
        source_video_id=body.source_video_id,
        creator_id=body.creator_id,
        creator_name=body.creator_name,
        acquired_on=body.acquired_on,
        import_batch=body.import_batch,
        classified_at=datetime.now(UTC) if stated else None,
        classified_by_user_id=actor.user_id if stated else None,
        classification_origin=ClassificationOrigin.IMPORT if stated else None,
        category_id=category.id if category else None,
        category_origin=CategoryOrigin.IMPORT if category else None,
        category_ai_state=(
            CategoryAiState.PENDING if body.category_ai and category is None else None
        ),
        source_details=(
            body.details.model_dump(mode="json", exclude_none=True) if body.details else None
        ),
        target_account_id=target,
        target_origin=CategoryOrigin.IMPORT if target else None,
        target_set_at=datetime.now(UTC) if target else None,
        target_ai_state=CategoryAiState.PENDING if body.target_ai and target is None else None,
    )
    session.add(row)
    session.flush()
    record_audit(
        session,
        organization_id=actor.organization_id,
        identity=identity,
        action="reup.source_registered",
        entity_type="studio_asset",
        entity_id=row.id,
        data={
            "source_class": body.source_class.value,
            "import_batch": body.import_batch,
            "content_hash": digest,
        },
    )
    return row, True


def get_source(session: Session, actor: Actor, studio_asset_id: uuid.UUID) -> StudioAsset:
    row = _get(session, actor, StudioAsset, studio_asset_id, "Source")
    if row.media_asset.asset_kind != MediaAssetKind.SOURCE:
        raise NotFoundError("Source not found")
    return row


def classify(
    session: Session,
    actor: Actor,
    studio_asset_id: uuid.UUID,
    source_class: SourceClass,
    *,
    identity,
) -> StudioAsset:
    row = get_source(session, actor, studio_asset_id)
    asset = session.scalar(
        select(MediaAsset)
        .where(MediaAsset.id == row.media_asset_id)
        .with_for_update(of=MediaAsset)
        .execution_options(populate_existing=True)
    )
    if asset is None:
        raise NotFoundError("Source not found")
    before = asset.source_class
    asset.source_class = source_class
    row.classified_at = datetime.now(UTC)
    row.classified_by_user_id = actor.user_id
    row.classification_origin = ClassificationOrigin.OPERATOR
    session.flush()
    record_audit(
        session,
        organization_id=actor.organization_id,
        identity=identity,
        action="reup.source_classified",
        entity_type="studio_asset",
        entity_id=row.id,
        data={"before": before.value if before else None, "after": source_class.value},
    )
    return row


def classify_many(
    session: Session, actor: Actor, body: s.BulkClassify, *, identity
) -> s.ClassifyResult:
    """All or nothing: one unknown id and nothing changes."""
    remaining = 0
    if body.unclassified_in is not None:
        workspace = workspaces.get_workspace(session, actor, body.unclassified_in)
        open_sources = select(StudioAsset.id).where(
            StudioAsset.workspace_id == workspace.id,
            StudioAsset.source_platform.is_not(None),
            StudioAsset.classified_at.is_(None),
        )
        total = session.scalar(select(func.count()).select_from(open_sources.subquery())) or 0
        ids = list(session.scalars(open_sources.order_by(StudioAsset.id).limit(BULK)))
        remaining = total - len(ids)
    else:
        ids = sorted(set(body.ids), key=str)
    for studio_asset_id in ids:
        classify(session, actor, studio_asset_id, body.source_class, identity=identity)
    return s.ClassifyResult(changed=len(ids), remaining=remaining)


def update_source(
    session: Session,
    actor: Actor,
    studio_asset_id: uuid.UUID,
    body: s.SourceUpdate,
    *,
    identity,
    ai: bool = False,
) -> StudioAsset:
    row = get_source(session, actor, studio_asset_id)
    changed = body.model_dump(
        exclude_unset=True, exclude={"source_class", "title", "category_id", "category_ai"}
    )
    filed: list[str] = []
    if "category_id" in body.model_fields_set:
        if body.category_id is None:
            row.category_id, row.category_origin = None, None
        else:
            category = product_category(session, actor.organization_id, body.category_id)
            row.category_id, row.category_origin = category.id, CategoryOrigin.OPERATOR
        row.category_ai_state = None
        filed.append("category_id")
    elif body.category_ai:
        if not ai:
            raise StudioError("AI categorising is not set up on this server")
        row.category_ai_state = CategoryAiState.PENDING
        filed.append("category_ai")
    if changed.get("source_platform", "x") is None:
        raise StudioError("A source needs a platform")
    for name, value in changed.items():
        setattr(row, name, value)
    if body.title:
        row.media_asset.title = body.title
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError:
        session.expire_all()
        raise DuplicateSourceError("Another source in this workspace has this video ID") from None
    if changed or body.title or filed:
        record_audit(
            session,
            organization_id=actor.organization_id,
            identity=identity,
            action="reup.source_updated",
            entity_type="studio_asset",
            entity_id=row.id,
            data={"fields": sorted([*changed, *filed, *(["title"] if body.title else [])])},
        )
    if body.source_class is not None:
        classify(session, actor, row.id, body.source_class, identity=identity)
    return row


@dataclass(frozen=True, slots=True)
class SourceFilters:
    workspace_id: uuid.UUID
    q: str | None = None
    platform: str | None = None
    source_class: SourceClass | None = None
    status: StudioProcessingStatus | None = None
    unclassified: bool = False
    batch: str | None = None
    category_id: uuid.UUID | None = None
    uncategorized: bool = False
    target_account_id: uuid.UUID | None = None
    untargeted: bool = False
    date_from: date | None = None
    date_to: date | None = None
    page: int = 1
    page_size: int = 48


def list_sources(session: Session, actor: Actor, f: SourceFilters) -> tuple[list[StudioAsset], int]:
    workspace = workspaces.get_workspace(session, actor, f.workspace_id)
    stmt = (
        select(StudioAsset)
        .join(MediaAsset, MediaAsset.id == StudioAsset.media_asset_id)
        .where(
            StudioAsset.workspace_id == workspace.id,
            StudioAsset.source_platform.is_not(None),
        )
    )
    if f.q:
        # Titles are tidied file names; a pasted file name finds its video too.
        tidy = media_ingest.title_from_name(FILE_SUFFIX.sub("", f.q) + ".file")
        stmt = stmt.where(
            or_(
                MediaAsset.title.icontains(f.q, autoescape=True),
                MediaAsset.title.icontains(tidy, autoescape=True),
                StudioAsset.creator_name.icontains(f.q, autoescape=True),
                StudioAsset.source_video_id.icontains(f.q, autoescape=True),
                StudioAsset.source_url.icontains(f.q, autoescape=True),
            )
        )
    if f.platform:
        stmt = stmt.where(StudioAsset.source_platform == f.platform)
    if f.source_class:
        stmt = stmt.where(MediaAsset.source_class == f.source_class)
    if f.status:
        stmt = stmt.where(StudioAsset.processing_status == f.status)
    if f.unclassified:
        stmt = stmt.where(StudioAsset.classified_at.is_(None))
    if f.batch:
        stmt = stmt.where(StudioAsset.import_batch == f.batch)
    if f.category_id:
        stmt = stmt.where(StudioAsset.category_id == f.category_id)
    if f.uncategorized:
        stmt = stmt.where(StudioAsset.category_id.is_(None))
    if f.target_account_id:
        stmt = stmt.where(StudioAsset.target_account_id == f.target_account_id)
    if f.untargeted:
        stmt = stmt.where(StudioAsset.target_account_id.is_(None))
    if f.date_from:
        stmt = stmt.where(StudioAsset.acquired_on >= f.date_from)
    if f.date_to:
        stmt = stmt.where(StudioAsset.acquired_on <= f.date_to)
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.options(
            selectinload(StudioAsset.media_asset).selectinload(MediaAsset.variants),
            selectinload(StudioAsset.category),
            selectinload(StudioAsset.target_account),
        )
        .order_by(StudioAsset.created_at.desc(), StudioAsset.id)
        .offset((f.page - 1) * f.page_size)
        .limit(f.page_size)
    )
    return list(rows), total


def platforms(session: Session, actor: Actor, workspace_id: uuid.UUID) -> list[str]:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    return list(
        session.scalars(
            select(StudioAsset.source_platform)
            .where(
                StudioAsset.workspace_id == workspace.id,
                StudioAsset.source_platform.is_not(None),
            )
            .distinct()
            .order_by(StudioAsset.source_platform)
            .limit(50)
        )
    )


def source_response(row: StudioAsset, *, prefix: str = "/api/v1/studio") -> s.SourceResponse:
    media = row.media_asset
    failed = row.processing_status == StudioProcessingStatus.FAILED
    return s.SourceResponse(
        id=row.id,
        media_asset_id=row.media_asset_id,
        workspace_id=row.workspace_id,
        title=media.title,
        source_class=media.source_class or SourceClass.UNKNOWN,
        classification_origin=row.classification_origin,
        classified_at=row.classified_at,
        source_platform=row.source_platform or "",
        source_url=row.source_url,
        source_video_id=row.source_video_id,
        creator_id=row.creator_id,
        creator_name=row.creator_name,
        acquired_on=row.acquired_on,
        import_batch=row.import_batch,
        content_hash=row.content_hash,
        processing_status=row.processing_status,
        problem="The preview could not be prepared" if failed else None,
        duration_seconds=media.duration_seconds,
        width=media.width,
        height=media.height,
        created_at=row.created_at,
        thumbnail_url=(
            f"{prefix}/assets/{row.id}/thumbnail"
            if media.thumbnail_status == ThumbnailStatus.READY
            else None
        ),
        preview_url=f"{prefix}/assets/{row.id}/preview",
        category=(
            s.CategoryChoice(id=row.category.id, name=row.category.name) if row.category else None
        ),
        category_origin=row.category_origin,
        category_ai_state=row.category_ai_state,
        target=(
            s.PageChoice(id=row.target_account.id, name=row.target_account.display_name)
            if row.target_account
            else None
        ),
        target_origin=row.target_origin,
        target_ai_state=row.target_ai_state,
        details=_details(row.source_details),
    )


def _details(stored: dict | None) -> s.SourceDetails | None:
    if not stored:
        return None
    try:
        return s.SourceDetails.model_validate(stored)
    except ValueError:
        return None  # written by a newer version than this one: not shown rather than wrong


# --------------------------------------------------------------------------- finals


def _final(session: Session, actor: Actor, final_id: uuid.UUID) -> MediaAsset:
    """A final the actor may see, locked for the rest of the transaction."""
    visible = session.scalar(
        select(MediaAsset.id).where(
            MediaAsset.id == final_id,
            MediaAsset.organization_id == actor.organization_id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
            or_(
                MediaAsset.workspace_id.is_(None),
                MediaAsset.workspace_id.in_(workspaces.accessible_ids(actor)),
            ),
        )
    )
    if visible is None:
        raise NotFoundError("Final video not found")
    return usage.lock_final(session, final_id)


def _allowed(session: Session, actor: Actor) -> set[uuid.UUID]:
    return set(session.scalars(workspaces.accessible_ids(actor)))


def _assert_sees_lineage(session: Session, actor: Actor, final: MediaAsset) -> None:
    """Nobody edits or confirms a lineage that contains sources they may not see."""
    allowed = _allowed(session, actor)
    if any(ref.workspace_id not in allowed for ref in usage.lineage(session, final.id)):
        raise usage.UsageBlockedError(usage.RESTRICTED.message, code=usage.RESTRICTED.code)


def set_sources(
    session: Session, actor: Actor, final_id: uuid.UUID, body: s.LineageUpdate, *, identity
) -> MediaAsset:
    final = _final(session, actor, final_id)
    _assert_sees_lineage(session, actor, final)
    chain = usage.lineage(session, final.id)
    if usage.fingerprint(final.id, chain) != body.expected_fingerprint:
        raise usage.LineageChangedError(
            "The sources changed since the page loaded; check them again"
        )
    allowed = _allowed(session, actor)
    for source in usage.check_sources(session, actor.organization_id, body.source_asset_ids):
        if source.workspace_id not in allowed:
            raise NotFoundError("Source not found")
    usage.set_sources(
        session,
        final,
        body.source_asset_ids,
        user_id=actor.user_id,
        identity=identity,
        reason=body.reason,
    )
    return final


def confirm(
    session: Session, actor: Actor, final_id: uuid.UUID, body: s.ConfirmationCreate, *, identity
) -> MediaAsset:
    if actor.user_id is None:
        raise usage.UsageBlockedError("Only a signed-in person can confirm usage")
    final = _final(session, actor, final_id)
    _assert_sees_lineage(session, actor, final)
    usage.confirm(
        session,
        final,
        expected_fingerprint=body.expected_fingerprint,
        usage_context=body.usage_context,
        note=body.note,
        user_id=actor.user_id,
        identity=identity,
    )
    return final


def final_usage(session: Session, actor: Actor, final_id: uuid.UUID) -> s.FinalUsageResponse:
    final = _final(session, actor, final_id)
    chain = usage.lineage(session, final.id)
    allowed = _allowed(session, actor)
    visible = [ref for ref in chain if ref.workspace_id in allowed]
    titles = {
        row[0]: row[1]
        for row in session.execute(
            select(MediaAsset.id, MediaAsset.title).where(
                MediaAsset.id.in_([ref.asset_id for ref in visible])
            )
        )
    }
    current = usage.fingerprint(final.id, chain)
    found = usage.problem(session, final.id)
    confirmation = usage.latest_confirmation(session, final.id, current)
    return s.FinalUsageResponse(
        media_asset_id=final.id,
        lineage_fingerprint=current,
        sources=[
            s.LineageSource(
                media_asset_id=ref.asset_id,
                title=titles[ref.asset_id],
                source_class=ref.source_class,
                method=ref.method,
            )
            for ref in visible
        ],
        confirmation_required=False,  # no longer asked for (ADR 0018, amended 2026-12-16)
        confirmation=(
            s.ConfirmationResponse.model_validate(confirmation) if confirmation else None
        ),
        blocked_code=found.code if found else None,
        blocked_reason=found.message if found else None,
        statement=usage.STATEMENT,
    )
