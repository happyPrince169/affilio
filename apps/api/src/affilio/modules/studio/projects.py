"""Reup projects (R0C): a working list of sources, and the finals uploaded from it.

A Reup project is a Studio project of kind `reup`. Its sources are a convenience: what a final
was made of is the final's lineage, declared by the editor when it is uploaded (the project's
sources by default, corrected by the editor) and recorded by the ordinary upload engine.
Changing a project's sources never changes an uploaded final.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from affilio.api.deps import Identity
from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import (
    HandoffStatus,
    StudioProcessingStatus,
    StudioProductionMode,
    StudioProjectKind,
    StudioProjectStatus,
    UploadPurpose,
    UploadStatus,
)
from affilio.core.errors import NotFoundError
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import uploads, usage
from affilio.modules.media.models import MediaAsset, MediaFinalSource, MediaUpload
from affilio.modules.media.schemas import UploadCreate
from affilio.modules.media.upload_storage import StagingStore
from affilio.modules.studio import imports, reup
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import (
    StudioAsset,
    StudioProject,
    StudioProjectSource,
    StudioProjectUpload,
)
from affilio.modules.studio.service import StudioConflictError, StudioError, _get

BULK = 500
ATTENTION = {usage.REQUIRED.code: "needs_confirmation", usage.INCONSISTENT.code: "needs_correction"}
RECENT = timedelta(days=7)


class NoSourcesError(StudioError):
    code = "project_sources_required"


class ProjectClosedError(StudioError):
    status_code = 409
    code = "project_archived"


# ----------------------------------------------------------------------------- helpers


def get_project(session: Session, actor: Actor, project_id: uuid.UUID) -> StudioProject:
    project = _get(session, actor, StudioProject, project_id, "Project")
    if project.kind != StudioProjectKind.REUP:
        raise NotFoundError("Project not found")
    return project


def _open(project: StudioProject) -> None:
    if project.status == StudioProjectStatus.ARCHIVED:
        raise ProjectClosedError("This project is archived; reopen it first")


def _sources(session: Session, workspace_id: uuid.UUID, ids: list[uuid.UUID]) -> list[StudioAsset]:
    """Sources of this workspace, by their library ids. One unknown id refuses them all."""
    wanted = list(dict.fromkeys(ids))
    rows = list(
        session.scalars(
            select(StudioAsset).where(
                StudioAsset.id.in_(wanted),
                StudioAsset.workspace_id == workspace_id,
                StudioAsset.source_platform.is_not(None),
            )
        )
    )
    if len(rows) != len(wanted):
        raise NotFoundError("Source not found")
    return rows


def _free_name(session: Session, workspace_id: uuid.UUID, wanted: str | None) -> str:
    base = wanted or f"Project {datetime.now(UTC):%Y-%m-%d}"
    taken = set(
        session.scalars(
            select(StudioProject.name).where(
                StudioProject.workspace_id == workspace_id,
                StudioProject.name.startswith(base, autoescape=True),
            )
        )
    )
    if wanted is not None and wanted in taken:
        raise StudioConflictError("A project with this name already exists in the workspace")
    name, number = base, 1
    while name in taken:
        number += 1
        name = f"{base} ({number})"
    return name


# ---------------------------------------------------------------------------- changes


def create(session: Session, actor: Actor, body: s.ReupProjectCreate, *, identity) -> StudioProject:
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    rows = _sources(session, workspace.id, body.source_ids)
    project = StudioProject(
        organization_id=actor.organization_id,
        workspace_id=workspace.id,
        name=_free_name(session, workspace.id, body.name),
        production_mode=StudioProductionMode.MONTAGE,
        kind=StudioProjectKind.REUP,
        status=StudioProjectStatus.ACTIVE,
    )
    session.add(project)
    session.flush()
    _add(session, actor, project, rows)
    _audit(session, identity, project, "reup.project_created", sources=len(rows))
    return project


def update(
    session: Session, actor: Actor, project_id: uuid.UUID, body: s.ReupProjectUpdate, *, identity
) -> StudioProject:
    project = get_project(session, actor, project_id)
    before = {"name": project.name, "status": project.status.value}
    if body.name is not None and body.name != project.name:
        project.name = _free_name(session, project.workspace_id, body.name)
    if body.status is not None:
        project.status = body.status
    session.flush()
    after = {"name": project.name, "status": project.status.value}
    if before != after:
        _audit(session, identity, project, "reup.project_updated", before=before, after=after)
    return project


def change_sources(
    session: Session,
    actor: Actor,
    project_id: uuid.UUID,
    body: s.ProjectSourcesChange,
    *,
    identity,
) -> StudioProject:
    project = get_project(session, actor, project_id)
    _open(project)
    rows = _sources(session, project.workspace_id, [*body.add, *body.remove])
    by_id = {row.id: row for row in rows}
    added = _add(session, actor, project, [by_id[i] for i in dict.fromkeys(body.add)])
    removed = 0
    gone = [by_id[i].media_asset_id for i in body.remove if i not in set(body.add)]
    if gone:
        removed = session.execute(
            StudioProjectSource.__table__.delete().where(
                StudioProjectSource.project_id == project.id,
                StudioProjectSource.media_asset_id.in_(gone),
            )
        ).rowcount
    if added or removed:
        _audit(session, identity, project, "reup.project_sources", added=added, removed=removed)
    return project


def _add(session: Session, actor: Actor, project: StudioProject, rows: list[StudioAsset]) -> int:
    """Idempotent: a source added twice, even at the same moment, is listed once."""
    if not rows:
        return 0
    result = session.execute(
        insert(StudioProjectSource)
        .values(
            [
                {
                    "organization_id": project.organization_id,
                    "workspace_id": project.workspace_id,
                    "project_id": project.id,
                    "media_asset_id": row.media_asset_id,
                    "added_by_user_id": actor.user_id,
                }
                for row in rows
            ]
        )
        .on_conflict_do_nothing(index_elements=["project_id", "media_asset_id"])
    )
    return result.rowcount or 0


def _audit(session: Session, identity, project: StudioProject, action: str, **data) -> None:
    record_audit(
        session,
        organization_id=project.organization_id,
        identity=identity,
        action=action,
        entity_type="studio_project",
        entity_id=project.id,
        data={"workspace_id": str(project.workspace_id), **data},
    )


def create_final_upload(
    session: Session,
    identity: Identity,
    project_id: uuid.UUID,
    body: s.ProjectFinalCreate,
    *,
    settings: Settings,
) -> MediaUpload:
    """An ordinary editor upload whose sources come from the project, as the editor left them.
    They are fixed when the upload starts: later changes to the project do not reach it."""
    actor = Actor(identity.organization.id, identity.user_id, identity.role)
    project = get_project(session, actor, project_id)
    _open(project)
    if body.source_ids is None:
        media_ids = list(
            session.scalars(
                select(StudioProjectSource.media_asset_id)
                .where(StudioProjectSource.project_id == project.id)
                .order_by(StudioProjectSource.created_at, StudioProjectSource.id)
            )
        )
    else:
        media_ids = [
            row.media_asset_id for row in _sources(session, project.workspace_id, body.source_ids)
        ]
    if not media_ids:
        raise NoSourcesError("Choose the sources this video was made from")
    staging = StagingStore.for_root(settings.media_uploads_path)
    if staging is not None and not staging.available():
        staging.ensure()
    upload = uploads.create_upload(
        session,
        identity,
        data=UploadCreate(
            filename=body.filename,
            size=body.size,
            production_owner_category_id=body.production_owner_category_id,
            product_category_id=body.product_category_id,
            content_type_id=body.content_type_id,
            batch_id=body.batch_id,
            client_sha256=body.client_sha256,
            source_asset_ids=media_ids,
        ),
        staging=staging,
        limits=uploads.UploadLimits.from_settings(settings),
        allowed_extensions=set(settings.media_video_extensions),
    )
    session.add(
        StudioProjectUpload(
            organization_id=project.organization_id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            upload_id=upload.id,
        )
    )
    session.flush()
    record_audit(
        session,
        organization_id=project.organization_id,
        identity=identity,
        action="upload.created",
        entity_type="media_upload",
        entity_id=upload.id,
        data={
            "filename": upload.safe_filename,
            "size": upload.expected_size,
            "project_id": str(project.id),
            "source_asset_ids": [str(i) for i in media_ids],
        },
    )
    return upload


# ------------------------------------------------------------------------------ reads


def _final_state(upload: MediaUpload, asset: MediaAsset | None, found: usage.Problem | None):
    if upload.status in imports.ACTIVE:
        return "uploading", None
    if upload.status in imports.WORKING:
        return "processing", None
    if upload.status == UploadStatus.DUPLICATE:
        return "duplicate", "This file was uploaded before"
    if upload.status != UploadStatus.COMPLETED or asset is None:
        if upload.failure_code == "lineage_invalid":
            return "failed", "Its sources could not be recorded; upload it again"
        return "failed", "The upload did not finish; upload it again"
    if found is not None:
        return ATTENTION.get(found.code, "restricted"), found.message
    if asset.published_count:
        return "published", None
    if asset.handoff_status == HandoffStatus.APPROVED:
        return "ready", None
    if asset.handoff_status == HandoffStatus.REJECTED:
        return "rejected", "Rejected in review"
    return "in_review", None


def _finals(
    session: Session, project_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[s.ProjectFinal]]:
    rows = session.execute(
        select(StudioProjectUpload.project_id, MediaUpload, MediaAsset)
        .join(MediaUpload, MediaUpload.id == StudioProjectUpload.upload_id)
        .outerjoin(MediaAsset, MediaAsset.id == MediaUpload.media_asset_id)
        .where(
            StudioProjectUpload.project_id.in_(project_ids),
            MediaUpload.status != UploadStatus.ABORTED,
        )
        .order_by(MediaUpload.created_at.desc(), MediaUpload.id)
    ).all()
    found = usage.problems(session, [asset.id for _, _, asset in rows if asset is not None])
    result: dict[uuid.UUID, list[s.ProjectFinal]] = {}
    for project_id, upload, asset in rows:
        state, message = _final_state(upload, asset, found.get(asset.id) if asset else None)
        result.setdefault(project_id, []).append(
            s.ProjectFinal(
                final_id=asset.id if asset is not None else None,
                title=asset.title if asset is not None else upload.original_filename,
                state=state,
                message=message,
                created_at=upload.created_at,
            )
        )
    return result


def _summary(project: StudioProject, sources: int, finals: list[s.ProjectFinal]) -> s.ReupProject:
    counts: dict[str, int] = {}
    for final in finals:
        counts[final.state] = counts.get(final.state, 0) + 1
    return s.ReupProject(
        id=project.id,
        workspace_id=project.workspace_id,
        name=project.name,
        status=project.status,
        created_at=project.created_at,
        sources=sources,
        finals=len(finals),
        attention=sum(
            counts.get(state, 0) for state in ("needs_confirmation", "needs_correction", "failed")
        ),
        ready=counts.get("ready", 0) + counts.get("published", 0),
    )


def _source_counts(session: Session, project_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    return dict(
        session.execute(
            select(StudioProjectSource.project_id, func.count())
            .where(StudioProjectSource.project_id.in_(project_ids))
            .group_by(StudioProjectSource.project_id)
        ).all()
    )


def list_projects(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    *,
    archived: bool = False,
    limit: int = 100,
) -> list[s.ReupProject]:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    stmt = select(StudioProject).where(
        StudioProject.workspace_id == workspace.id,
        StudioProject.kind == StudioProjectKind.REUP,
    )
    stmt = stmt.where(
        StudioProject.status == StudioProjectStatus.ARCHIVED
        if archived
        else StudioProject.status != StudioProjectStatus.ARCHIVED
    )
    projects = list(session.scalars(stmt.order_by(StudioProject.created_at.desc()).limit(limit)))
    ids = [p.id for p in projects]
    counts = _source_counts(session, ids)
    finals = _finals(session, ids)
    return [_summary(p, counts.get(p.id, 0), finals.get(p.id, [])) for p in projects]


def detail(
    session: Session, actor: Actor, project_id: uuid.UUID, *, prefix: str
) -> s.ReupProjectDetail:
    project = get_project(session, actor, project_id)
    rows = list(
        session.scalars(
            select(StudioAsset)
            .join(
                StudioProjectSource,
                StudioProjectSource.media_asset_id == StudioAsset.media_asset_id,
            )
            .where(StudioProjectSource.project_id == project.id)
            .order_by(StudioProjectSource.created_at, StudioProjectSource.id)
        )
    )
    finals = _finals(session, [project.id]).get(project.id, [])
    return s.ReupProjectDetail(
        **_summary(project, len(rows), finals).model_dump(),
        source_items=[reup.source_response(row, prefix=prefix) for row in rows],
        final_items=finals,
    )


def dashboard(session: Session, actor: Actor, workspace_id: uuid.UUID) -> s.ReupDashboard:
    """What needs someone, nothing else."""
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    sources = select(StudioAsset).where(
        StudioAsset.workspace_id == workspace.id, StudioAsset.source_platform.is_not(None)
    )

    def count(*conditions) -> int:
        return (
            session.scalar(select(func.count()).select_from(sources.where(*conditions).subquery()))
            or 0
        )

    ready = count(StudioAsset.processing_status == StudioProcessingStatus.READY)
    failed_sources = count(StudioAsset.processing_status == StudioProcessingStatus.FAILED)
    unclassified = count(StudioAsset.classified_at.is_(None))
    projects = list_projects(session, actor, workspace.id, limit=10)
    projects = [p for p in projects if p.status == StudioProjectStatus.ACTIVE]
    # Finals made of this workspace's sources, newest first: those someone must act on.
    recent = list(
        session.scalars(
            select(MediaFinalSource.final_asset_id)
            .join(MediaAsset, MediaAsset.id == MediaFinalSource.source_asset_id)
            .where(MediaAsset.workspace_id == workspace.id)
            .group_by(MediaFinalSource.final_asset_id)
            .order_by(func.max(MediaFinalSource.created_at).desc())
            .limit(200)
        )
    )
    found = usage.problems(session, recent)
    attention_ids = [i for i in recent if found.get(i) and found[i].code in ATTENTION]
    titles = dict(
        session.execute(
            select(MediaAsset.id, MediaAsset.title).where(MediaAsset.id.in_(attention_ids))
        ).all()
    )
    attention = [
        s.AttentionFinal(
            final_id=i,
            title=titles.get(i, ""),
            state=ATTENTION[found[i].code],  # type: ignore[union-attr]
            message=found[i].message,  # type: ignore[union-attr]
        )
        for i in attention_ids[:20]
    ]
    failed_imports = (
        session.scalar(
            select(func.count()).where(
                MediaUpload.purpose == UploadPurpose.SOURCE,
                MediaUpload.workspace_id == workspace.id,
                MediaUpload.status.in_(imports.LOST),
                MediaUpload.created_at > func.now() - imports.FAILED_SHOWN,
            )
        )
        or 0
    )
    retryable_imports = (
        session.scalar(
            select(func.count()).where(
                MediaUpload.purpose == UploadPurpose.SOURCE,
                MediaUpload.workspace_id == workspace.id,
                MediaUpload.status == UploadStatus.FAILED,
                MediaUpload.failure_code.in_(imports.RETRYABLE),
                MediaUpload.created_at > func.now() - imports.FAILED_SHOWN,
            )
        )
        or 0
    )
    failed_uploads = (
        session.scalar(
            select(func.count())
            .select_from(StudioProjectUpload)
            .join(MediaUpload, MediaUpload.id == StudioProjectUpload.upload_id)
            .where(
                StudioProjectUpload.workspace_id == workspace.id,
                MediaUpload.status.in_(imports.LOST),
                MediaUpload.created_at > func.now() - RECENT,
            )
        )
        or 0
    )
    return s.ReupDashboard(
        sources_ready=ready,
        sources_unclassified=unclassified,
        projects=projects,
        attention=attention,
        attention_total=len(attention_ids),
        failed_imports=failed_imports,
        retryable_imports=retryable_imports,
        failed_sources=failed_sources,
        failed_uploads=failed_uploads,
    )
