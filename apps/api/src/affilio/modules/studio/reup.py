"""Reup Studio, R0A-1: external sources, their classification, and what finals are made of.

Workspace rules are Studio's (`service._get`, `workspaces.accessible_ids`). Classification and
confirmation are operator statements; there is no approval and nothing here judges rights.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    ClassificationOrigin,
    MediaAssetKind,
    SourceClass,
    StudioIdentification,
    StudioMediaType,
    StudioProcessingStatus,
    StudioSourceType,
)
from affilio.core.errors import AppError, NotFoundError
from affilio.core.redaction import Redactor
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


class DuplicateSourceError(StudioConflictError):
    code = "duplicate_source"


# -------------------------------------------------------------------------- sources


def register_source(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    body: s.SourceRegistration,
    *,
    settings: Settings,
    registry: MediaRootRegistry,
    identity=None,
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
            return _register(session, actor, workspace.id, ctx, relative, body, identity)
    except AppError:
        session.expire_all()
        raise


def _register(session, actor, workspace_id, ctx, relative, body, identity):
    asset, created = media_ingest.register_source(
        ctx, relative, workspace_id=workspace_id, source_class=body.source_class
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


def source_response(row: StudioAsset) -> s.SourceResponse:
    return s.SourceResponse(
        id=row.id,
        media_asset_id=row.media_asset_id,
        workspace_id=row.workspace_id,
        title=row.media_asset.title,
        source_class=row.media_asset.source_class or SourceClass.UNKNOWN,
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
    )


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
        session, final, body.source_asset_ids, user_id=actor.user_id, identity=identity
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
        confirmation_required=usage.needs_confirmation(chain),
        confirmation=(
            s.ConfirmationResponse.model_validate(confirmation) if confirmation else None
        ),
        blocked_code=found.code if found else None,
        blocked_reason=found.message if found else None,
        statement=usage.STATEMENT,
    )
