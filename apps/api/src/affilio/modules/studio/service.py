"""Studio use-cases (F0).

Isolation rule: every row is reached through `_get` / `_scoped`, which only see workspaces the
actor may enter; anything else is "not found". Every id a request names is loaded that way, and
must belong to the same workspace as the thing it is attached to. The one way across workspaces
is `create_reuse`, which needs valid rights and is checked again on every read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Text, and_, cast, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from affilio.core.config import Settings
from affilio.core.enums import (
    MediaAssetKind,
    MediaAssetStatus,
    MediaVariantKind,
    MediaVariantStatus,
    StudioIdentification,
    StudioMediaType,
    StudioProcessingStatus,
    StudioProjectKind,
    StudioRightsSubject,
    StudioShotOrigin,
    ThumbnailStatus,
    WorkspaceType,
)
from affilio.core.errors import AppError, ConflictError, NotFoundError, PermissionDeniedError
from affilio.core.redaction import Redactor
from affilio.modules.identity import workspaces
from affilio.modules.identity.models import Workspace
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import ingest as media_ingest
from affilio.modules.media import service as media_service
from affilio.modules.media.models import MediaAsset, MediaFileVariant
from affilio.modules.media.probe import FFprobe
from affilio.modules.media.roots import MediaRootRegistry, normalize_relative_path
from affilio.modules.production import service as production_service
from affilio.modules.products import service as products_service
from affilio.modules.studio import ingest, slate, takes
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import (
    StudioAsset,
    StudioAssetReuse,
    StudioAssetRights,
    StudioBaseline,
    StudioLook,
    StudioLookProduct,
    StudioProject,
    StudioShoot,
    StudioShot,
    StudioTake,
)
from affilio.modules.studio.timing import FrameMap

MAX_PAGE_SIZE = 100
FOLDER_BATCH = 200


class StudioError(AppError):
    status_code = 422
    code = "studio_invalid"


class StudioConflictError(ConflictError):
    code = "studio_conflict"


class ReuseDeniedError(PermissionDeniedError):
    code = "studio_reuse_denied"


# -------------------------------------------------------------------------- scoping


def _get(session: Session, actor: Actor, model: type, row_id: uuid.UUID, label: str) -> Any:
    row = session.scalar(
        select(model).where(
            model.id == row_id,
            model.organization_id == actor.organization_id,
            model.workspace_id.in_(workspaces.accessible_ids(actor)),
        )
    )
    if row is None:
        raise NotFoundError(f"{label} not found")
    return row


def _scoped(session: Session, actor: Actor, model: type, workspace_id: uuid.UUID):
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    return select(model).where(model.workspace_id == workspace.id)


def _page(stmt, page: int, page_size: int):
    return stmt.offset((page - 1) * page_size).limit(page_size)


def _same(workspace_id: uuid.UUID, *rows: Any) -> None:
    for row in rows:
        if row is not None and row.workspace_id != workspace_id:
            raise StudioError("These items belong to different workspaces")


def _set(row: Any, body: Any, *names: str) -> None:
    for name in names:
        if name in body.model_fields_set:
            setattr(row, name, getattr(body, name))


def _required(body: Any, *names: str) -> None:
    for name in names:
        if name in body.model_fields_set and getattr(body, name) is None:
            raise StudioError(f"{name} cannot be empty")


# ----------------------------------------------------------------------- workspaces


def create_workspace(session: Session, actor: Actor, body: s.WorkspaceCreate) -> Workspace:
    workspace = workspaces.create_workspace(
        session,
        actor.organization_id,
        name=body.name,
        type=body.type,
        source_prefix=body.source_prefix,
        brand_kit=body.brand_kit.model_dump(mode="json"),
    )
    if workspace.source_prefix:
        under = media_service.assets_under(actor.organization_id, workspace.source_prefix)
        if session.scalar(under.where(MediaAsset.workspace_id.is_not(None)).limit(1)) is not None:
            raise StudioConflictError("Some footage in this folder belongs to another workspace")
        if workspace.type == WorkspaceType.CLIENT:
            _refuse_linked(session, under)
        media_service.set_workspace(session, under, workspace.id)
    return workspace


def update_workspace(
    session: Session, actor: Actor, workspace_id: uuid.UUID, body: s.WorkspaceUpdate
) -> Workspace:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    if body.name is not None and body.name != workspace.name:
        if any(w.name == body.name for w in workspaces.list_workspaces(session, actor)):
            raise StudioConflictError("A workspace with this name already exists")
        workspace.name = body.name
    if body.brand_kit is not None:
        workspace.brand_kit = body.brand_kit.model_dump(mode="json")
    session.flush()
    return workspace


def _refuse_linked(session: Session, asset_ids: Any) -> None:
    """Footage already used by the shop must not silently become a client's."""
    linked = products_service.linked_media_ids(
        session, asset_ids
    ) | production_service.linked_media_ids(session, asset_ids)
    if linked:
        raise StudioConflictError(
            f"{len(linked)} file(s) are linked to products or production jobs; unlink them first"
        )


# --------------------------------------------------------- projects, shoots, looks


def create_project(session: Session, actor: Actor, body: s.ProjectCreate) -> StudioProject:
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    _unique_project(session, workspace.id, body.name)
    project = StudioProject(
        organization_id=actor.organization_id,
        workspace_id=workspace.id,
        name=body.name,
        production_mode=body.production_mode,
        notes=body.notes,
    )
    session.add(project)
    session.flush()
    return project


def _unique_project(session: Session, workspace_id: uuid.UUID, name: str) -> None:
    if session.scalar(
        select(StudioProject.id).where(
            StudioProject.workspace_id == workspace_id, StudioProject.name == name
        )
    ):
        raise StudioConflictError("A project with this name already exists in the workspace")


def list_projects(
    session: Session, actor: Actor, workspace_id: uuid.UUID, *, page: int = 1, page_size: int = 100
) -> list[StudioProject]:
    # Reup projects have their own page.
    stmt = (
        _scoped(session, actor, StudioProject, workspace_id)
        .where(StudioProject.kind == StudioProjectKind.STUDIO)
        .order_by(StudioProject.created_at.desc(), StudioProject.id)
    )
    return list(session.scalars(_page(stmt, page, page_size)))


def update_project(
    session: Session, actor: Actor, project_id: uuid.UUID, body: s.ProjectUpdate
) -> StudioProject:
    project = _get(session, actor, StudioProject, project_id, "Project")
    _required(body, "name", "production_mode", "status")
    if body.name is not None and body.name != project.name:
        _unique_project(session, project.workspace_id, body.name)
    _set(project, body, "name", "production_mode", "status", "notes")
    session.flush()
    return project


def create_shoot(session: Session, actor: Actor, body: s.ShootCreate) -> StudioShoot:
    project = _get(session, actor, StudioProject, body.project_id, "Project")
    shoot = StudioShoot(
        organization_id=actor.organization_id,
        workspace_id=project.workspace_id,
        project_id=project.id,
        name=body.name,
        shoot_date=body.shoot_date,
        notes=body.notes,
        meta=body.meta,
    )
    session.add(shoot)
    session.flush()
    return shoot


def list_shoots(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    *,
    page: int = 1,
    page_size: int = 100,
) -> list[StudioShoot]:
    stmt = _scoped(session, actor, StudioShoot, workspace_id).options(
        selectinload(StudioShoot.looks)
        .selectinload(StudioLook.items)
        .selectinload(StudioLookProduct.product)
    )
    if project_id is not None:
        stmt = stmt.where(StudioShoot.project_id == project_id)
    stmt = stmt.order_by(StudioShoot.created_at.desc(), StudioShoot.id)
    return list(session.scalars(_page(stmt, page, page_size)))


def update_shoot(
    session: Session, actor: Actor, shoot_id: uuid.UUID, body: s.ShootUpdate
) -> StudioShoot:
    shoot = _get(session, actor, StudioShoot, shoot_id, "Shoot")
    _required(body, "name", "meta")
    _set(shoot, body, "name", "shoot_date", "notes", "meta")
    session.flush()
    return shoot


def _set_items(session: Session, actor: Actor, look: StudioLook, items: list[s.LookItem]) -> None:
    for item in items:
        if item.product_id is not None:
            products_service.get_product(session, actor.organization_id, item.product_id)
    look.items.clear()
    session.flush()
    look.items.extend(
        StudioLookProduct(product_id=i.product_id, sku_label=i.sku_label, position=n)
        for n, i in enumerate(items)
    )
    session.flush()


def create_look(session: Session, actor: Actor, body: s.LookCreate) -> StudioLook:
    shoot = _get(session, actor, StudioShoot, body.shoot_id, "Shoot")
    look = StudioLook(
        organization_id=actor.organization_id,
        workspace_id=shoot.workspace_id,
        shoot_id=shoot.id,
        name=body.name,
        notes=body.notes,
        items=[],
    )
    session.add(look)
    session.flush()
    _set_items(session, actor, look, body.items)
    return look


def update_look(
    session: Session, actor: Actor, look_id: uuid.UUID, body: s.LookUpdate
) -> StudioLook:
    look = _get(session, actor, StudioLook, look_id, "Look")
    _required(body, "name", "items")
    _set(look, body, "name", "notes")
    if body.items is not None:
        _set_items(session, actor, look, body.items)
    session.flush()
    return look


def slate_for(
    session: Session, actor: Actor, shoot_id: uuid.UUID, look_id: uuid.UUID | None
) -> tuple[str, str]:
    """(payload, SVG) of a slate."""
    shoot = _get(session, actor, StudioShoot, shoot_id, "Shoot")
    look = _look_of(session, actor, shoot, look_id)
    payload = slate.encode(shoot.id, look.id if look else None)
    return payload, slate.svg(payload)


def _look_of(
    session: Session, actor: Actor, shoot: StudioShoot, look_id: uuid.UUID | None
) -> StudioLook | None:
    if look_id is None:
        return None
    look = _get(session, actor, StudioLook, look_id, "Look")
    if look.shoot_id != shoot.id:
        raise StudioError("The look belongs to another shoot")
    return look


# ------------------------------------------------------------------------ enrolment


def _unenrolled(actor: Actor, workspace: Workspace):
    """Footage that may be added to the workspace: its own, plus (where the actor may claim it)
    footage nobody owns yet."""
    owners = [MediaAsset.workspace_id == workspace.id]
    if workspace.type == WorkspaceType.INTERNAL or actor.is_admin:
        owners.append(MediaAsset.workspace_id.is_(None))
    return (
        select(MediaAsset, MediaFileVariant)
        .join(
            MediaFileVariant,
            and_(
                MediaFileVariant.asset_id == MediaAsset.id,
                MediaFileVariant.kind == MediaVariantKind.ORIGINAL,
                MediaFileVariant.status == MediaVariantStatus.PRESENT,
            ),
        )
        .where(
            MediaAsset.organization_id == actor.organization_id,
            MediaAsset.asset_kind == MediaAssetKind.FOOTAGE,
            MediaAsset.status == MediaAssetStatus.ACTIVE,
            or_(*owners),
            ~exists().where(StudioAsset.media_asset_id == MediaAsset.id),
        )
    )


def unenrolled_footage(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    q: str | None,
    *,
    page: int = 1,
    page_size: int = 100,
) -> list[s.FootageItem]:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    stmt = _unenrolled(actor, workspace).order_by(
        MediaFileVariant.modified_at.desc(), MediaAsset.id
    )
    if q:
        stmt = stmt.where(MediaFileVariant.relative_path.icontains(q, autoescape=True))
    return [
        s.FootageItem(
            media_asset_id=asset.id,
            title=asset.title,
            relative_path=variant.relative_path,
            duration_seconds=asset.duration_seconds,
            file_size=variant.file_size,
        )
        for asset, variant in session.execute(_page(stmt, page, page_size))
    ]


def enrol_folder(
    session: Session,
    actor: Actor,
    body: s.EnrolFolderRequest,
    *,
    settings: Settings,
    registry: MediaRootRegistry,
) -> s.EnrolFolderResult:
    """Add a batch of a folder's indexed footage (database work only; the files are read by the
    workers). Call again while `remaining` is true: finished files are not touched twice."""
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    prefix = workspaces.normalize_prefix(body.folder)
    if prefix is None:
        raise StudioError("Choose a folder")
    stmt = (
        _unenrolled(actor, workspace)
        .where(MediaFileVariant.relative_path.startswith(f"{prefix}/", autoescape=True))
        .order_by(MediaFileVariant.relative_path)
        .limit(FOLDER_BATCH + 1)
    )
    ids = [asset.id for asset, _ in session.execute(stmt)]
    if not ids:
        return s.EnrolFolderResult(added=0, refused=[], remaining=False)
    request = s.EnrolRequest(
        **body.model_dump(exclude={"folder"}), asset_ids=ids[:FOLDER_BATCH], relative_paths=[]
    )
    results = enrol(session, actor, request, settings=settings, registry=registry)
    refused = [r for r in results if not r.ok]
    # A batch that added nothing would come back unchanged: do not ask for it again.
    return s.EnrolFolderResult(
        added=len(results) - len(refused),
        refused=refused,
        remaining=len(ids) > FOLDER_BATCH and len(refused) < len(results),
    )


@dataclass(slots=True)
class _Enrolment:
    workspace: Workspace
    project: StudioProject | None
    shoot: StudioShoot | None


def enrol(
    session: Session,
    actor: Actor,
    body: s.EnrolRequest,
    *,
    settings: Settings,
    registry: MediaRootRegistry,
) -> list[s.EnrolResult]:
    if not body.asset_ids and not body.relative_paths:
        raise StudioError("Choose at least one file")
    if registry.studio is None:
        raise StudioError("Studio has no working folder configured (MEDIA_STUDIO_PATH)")
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    registry.ensure_db_roots(session, actor.organization_id)  # workers only read root rows
    shoot = _get(session, actor, StudioShoot, body.shoot_id, "Shoot") if body.shoot_id else None
    project_id = body.project_id or (shoot.project_id if shoot else None)
    project = _get(session, actor, StudioProject, project_id, "Project") if project_id else None
    _same(workspace.id, project, shoot)
    if shoot is not None and project is not None and shoot.project_id != project.id:
        raise StudioError("The shoot belongs to another project")
    target = _Enrolment(workspace, project, shoot)
    results: list[s.EnrolResult] = []
    for reference in dict.fromkeys([*body.asset_ids, *body.relative_paths]):
        try:
            with session.begin_nested():
                if isinstance(reference, uuid.UUID):
                    asset = session.scalar(
                        select(MediaAsset)
                        .options(selectinload(MediaAsset.variants))
                        .where(
                            MediaAsset.id == reference,
                            MediaAsset.organization_id == actor.organization_id,
                        )
                        .with_for_update(of=MediaAsset)
                    )
                    if asset is None:
                        raise NotFoundError("Media asset not found")
                else:
                    asset = _register_path(session, actor, target, reference, settings, registry)
                studio_asset, queued = _enrol_one(session, actor, target, asset, body, settings)
            results.append(
                s.EnrolResult(
                    reference=str(reference), ok=True, asset_id=studio_asset.id, queued=queued
                )
            )
        except AppError as exc:
            results.append(s.EnrolResult(reference=str(reference), ok=False, error=exc.message))
        except ingest.IngestError as exc:
            message = Redactor.from_settings(settings).message(exc.message)
            results.append(s.EnrolResult(reference=str(reference), ok=False, error=message))
    return results


def _register_path(
    session: Session,
    actor: Actor,
    target: _Enrolment,
    value: str,
    settings: Settings,
    registry: MediaRootRegistry,
) -> MediaAsset:
    relative = normalize_relative_path(value)
    owner = workspaces.workspace_for_path(session, actor.organization_id, relative)
    if owner is not None and owner.id != target.workspace.id:
        # Same answer as for a file that does not exist: the folder is not theirs to see.
        raise NotFoundError("File not found")
    binding = registry.originals
    if binding is None:
        raise StudioError("The originals folder is not configured")
    roots = registry.ensure_db_roots(session, actor.organization_id)
    ctx = media_ingest.IngestContext.load(
        session,
        binding=binding,
        root=roots["originals"],
        organization_id=actor.organization_id,
        now=datetime.now(UTC),
        prober=FFprobe(settings.media_ffprobe_path, settings.media_probe_timeout_seconds),
        redactor=Redactor.from_settings(settings),
    )
    if Path(relative).suffix.lower() in settings.media_video_extensions:
        return media_ingest.register_file(ctx, relative).asset
    if ingest.media_type_for(relative) is None:
        raise StudioError("Only video, image and audio files can be added")
    entry = media_ingest.stat_entry(binding, relative)
    return media_ingest.register_import(
        ctx, relative, probe=ingest.probe_import(settings, entry.path)
    )


def _not_a_source(asset: MediaAsset) -> None:
    """Reup sources never enter real production: no shoots, takes, projects or lending."""
    if asset.asset_kind == MediaAssetKind.SOURCE:
        raise StudioError("External sources are handled in Reup Studio")


def _enrol_one(
    session: Session,
    actor: Actor,
    target: _Enrolment,
    asset: MediaAsset,
    body: s.EnrolRequest,
    settings: Settings,
) -> tuple[StudioAsset, bool]:
    workspace = target.workspace
    if asset.workspace_id is None:
        if workspace.type == WorkspaceType.CLIENT:
            if not actor.is_admin:
                raise PermissionDeniedError("Only admins can move footage into a client workspace")
            _refuse_linked(session, [asset.id])
        asset.workspace_id = workspace.id
    elif asset.workspace_id != workspace.id:
        try:
            workspaces.get_workspace(session, actor, asset.workspace_id)
        except NotFoundError:
            raise NotFoundError("Media asset not found") from None
        raise StudioConflictError(
            "This file belongs to another workspace. Reuse it with rights instead."
        )
    if asset.asset_kind == MediaAssetKind.FINAL:
        raise StudioError("Finished videos are not source footage")
    _not_a_source(asset)
    main = asset.main_variant()
    media_type = StudioMediaType.VIDEO
    if asset.asset_kind == MediaAssetKind.IMPORT:
        media_type = ingest.media_type_for(main.relative_path if main else "") or media_type
    existing = session.scalar(select(StudioAsset).where(StudioAsset.media_asset_id == asset.id))
    if existing is None:
        existing = StudioAsset(
            organization_id=actor.organization_id,
            workspace_id=workspace.id,
            media_asset_id=asset.id,
            media_asset=asset,
            project_id=target.project.id if target.project else None,
            shoot_id=target.shoot.id if target.shoot else None,
            source_type=body.source_type,
            media_type=media_type,
            provenance=body.provenance.model_dump(mode="json") if body.provenance else None,
            retention_date=body.retention_date,
            identification=(
                StudioIdentification.NOT_REQUIRED
                if body.slate_not_required or media_type != StudioMediaType.VIDEO
                else StudioIdentification.UNIDENTIFIED
            ),
            review_notes=[],
            analysis={},
        )
        session.add(existing)
        session.flush()
    _, queued = ingest.enqueue(session, existing, max_attempts=settings.studio_job_max_attempts)
    return existing, queued


# --------------------------------------------------------------------- rights, reuse


def _rights_problem(
    rights: StudioAssetRights, borrower: uuid.UUID, usage: str, now: datetime
) -> str | None:
    if rights.revoked_at is not None:
        return "The rights were revoked"
    if rights.starts_at is not None and rights.starts_at > now:
        return "The rights have not started yet"
    if rights.expires_at is not None and rights.expires_at <= now:
        return "The rights have expired"
    if str(borrower) not in rights.allowed_workspace_ids:
        return "The rights do not name this workspace"
    if usage not in rights.usage_scope and "any" not in rights.usage_scope:
        return f"The rights do not cover the use '{usage}'"
    return None


def _valid_reuses(workspace_ids: Any):
    """Subquery of the assets lent to these workspaces by rights that hold now (the same rules
    as `_rights_problem`, evaluated by the database)."""
    now = func.now()
    rights = StudioAssetRights
    return (
        select(StudioAssetReuse.media_asset_id)
        .join(rights, rights.id == StudioAssetReuse.rights_id)
        .where(
            StudioAssetReuse.workspace_id.in_(workspace_ids),
            rights.revoked_at.is_(None),
            or_(rights.starts_at.is_(None), rights.starts_at <= now),
            or_(rights.expires_at.is_(None), rights.expires_at > now),
            rights.allowed_workspace_ids.has_key(cast(StudioAssetReuse.workspace_id, Text)),
            or_(
                rights.usage_scope.has_key(StudioAssetReuse.usage),
                rights.usage_scope.has_key("any"),
            ),
        )
    )


def check_reuse(session: Session, actor: Actor, body: s.ReuseRequest) -> s.ReuseDecision:
    project = _get(session, actor, StudioProject, body.project_id, "Project")
    # The actor must be able to see the source too: rights never widen a person's own access.
    asset = session.scalar(
        select(StudioAsset).where(
            StudioAsset.media_asset_id == body.media_asset_id,
            StudioAsset.organization_id == actor.organization_id,
            StudioAsset.workspace_id.in_(workspaces.accessible_ids(actor)),
        )
    )
    if asset is None:
        raise NotFoundError("Media asset not found")
    _not_a_source(asset.media_asset)
    if asset.workspace_id == project.workspace_id:
        return s.ReuseDecision(allowed=True, reason="The asset is in this project's workspace")
    candidates = list(
        session.scalars(
            select(StudioAssetRights)
            .where(
                StudioAssetRights.media_asset_id == body.media_asset_id,
                StudioAssetRights.workspace_id == asset.workspace_id,
                StudioAssetRights.subject_type == StudioRightsSubject.FOOTAGE,
            )
            .order_by(StudioAssetRights.created_at.desc())
        )
    )
    if not candidates:
        return s.ReuseDecision(allowed=False, reason="No rights are recorded for this asset")
    now = datetime.now(UTC)
    reason = ""
    for rights in candidates:
        problem = _rights_problem(rights, project.workspace_id, body.usage, now)
        if problem is None:
            return s.ReuseDecision(
                allowed=True, reason="Covered by recorded rights", rights_id=rights.id
            )
        reason = reason or problem
    return s.ReuseDecision(allowed=False, reason=reason)


def create_reuse(session: Session, actor: Actor, body: s.ReuseRequest) -> StudioAssetReuse:
    decision = check_reuse(session, actor, body)
    if not decision.allowed:
        raise ReuseDeniedError(decision.reason)
    if decision.rights_id is None:
        raise StudioError("The asset is already in this workspace")
    project = _get(session, actor, StudioProject, body.project_id, "Project")
    reuse = session.scalar(
        select(StudioAssetReuse).where(
            StudioAssetReuse.project_id == project.id,
            StudioAssetReuse.media_asset_id == body.media_asset_id,
        )
    )
    if reuse is None:
        reuse = StudioAssetReuse(
            organization_id=actor.organization_id,
            workspace_id=project.workspace_id,
            project_id=project.id,
            media_asset_id=body.media_asset_id,
        )
        session.add(reuse)
    reuse.rights_id, reuse.usage = decision.rights_id, body.usage
    session.flush()
    return reuse


def create_rights(session: Session, actor: Actor, body: s.RightsCreate) -> StudioAssetRights:
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    if body.media_asset_id is not None:
        owned = session.scalar(
            select(StudioAsset.id).where(
                StudioAsset.media_asset_id == body.media_asset_id,
                StudioAsset.workspace_id == workspace.id,
                StudioAsset.source_platform.is_(None),  # Reup sources carry no rights records
            )
        )
        if owned is None:
            raise NotFoundError("Media asset not found")
    rights = StudioAssetRights(
        organization_id=actor.organization_id,
        workspace_id=workspace.id,
        media_asset_id=body.media_asset_id,
        subject_type=body.subject_type,
        subject_label=body.subject_label,
        usage_scope=list(body.usage_scope),
        permissions=body.permissions,
        allowed_workspace_ids=_allowed(session, actor, body.allowed_workspace_ids),
        starts_at=body.starts_at,
        expires_at=body.expires_at,
        restrictions=body.restrictions,
        retention_date=body.retention_date,
    )
    session.add(rights)
    session.flush()
    return rights


def _allowed(session: Session, actor: Actor, ids: list[uuid.UUID]) -> list[str]:
    return [str(workspaces.get_workspace(session, actor, i).id) for i in dict.fromkeys(ids)]


def update_rights(
    session: Session, actor: Actor, rights_id: uuid.UUID, body: s.RightsUpdate
) -> StudioAssetRights:
    rights = _get(session, actor, StudioAssetRights, rights_id, "Rights")
    _required(body, "usage_scope", "permissions", "allowed_workspace_ids", "revoked")
    _set(rights, body, "permissions", "starts_at", "expires_at", "restrictions", "retention_date")
    if body.usage_scope is not None:
        rights.usage_scope = list(body.usage_scope)
    if body.allowed_workspace_ids is not None:
        rights.allowed_workspace_ids = _allowed(session, actor, body.allowed_workspace_ids)
    if body.revoked is not None:
        rights.revoked_at = datetime.now(UTC) if body.revoked else None
    session.flush()
    return rights


def list_rights(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    media_asset_id: uuid.UUID | None,
    *,
    page: int = 1,
    page_size: int = 100,
) -> list[StudioAssetRights]:
    stmt = _scoped(session, actor, StudioAssetRights, workspace_id)
    if media_asset_id is not None:
        stmt = stmt.where(StudioAssetRights.media_asset_id == media_asset_id)
    stmt = stmt.order_by(StudioAssetRights.created_at.desc(), StudioAssetRights.id)
    return list(session.scalars(_page(stmt, page, page_size)))


# --------------------------------------------------------------------------- assets

_ASSET_OPTIONS = (
    selectinload(StudioAsset.media_asset)
    .selectinload(MediaAsset.variants)
    .selectinload(MediaFileVariant.root),
    selectinload(StudioAsset.job),
)


def readable_asset(session: Session, actor: Actor, asset_id: uuid.UUID) -> tuple[StudioAsset, bool]:
    """(asset, reused): owned by a workspace the actor may enter, or lent to one by rights."""
    asset = session.scalar(
        select(StudioAsset)
        .options(*_ASSET_OPTIONS)
        .where(StudioAsset.id == asset_id, StudioAsset.organization_id == actor.organization_id)
    )
    if asset is not None:
        if session.scalar(workspaces.accessible(actor).where(Workspace.id == asset.workspace_id)):
            return asset, False
        lent = _valid_reuses(workspaces.accessible_ids(actor)).where(
            StudioAssetReuse.media_asset_id == asset.media_asset_id
        )
        if session.scalar(lent.limit(1)) is not None:
            return asset, True
    raise NotFoundError("Studio asset not found")


def _own_asset(session: Session, actor: Actor, asset_id: uuid.UUID) -> StudioAsset:
    return _get(session, actor, StudioAsset, asset_id, "Studio asset")


@dataclass(frozen=True, slots=True)
class AssetFilters:
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    shoot_id: uuid.UUID | None = None
    status: StudioProcessingStatus | None = None
    q: str | None = None
    page: int = 1
    page_size: int = 50


def _in_workspace(workspace_id: uuid.UUID, project_id: uuid.UUID | None):
    """Assets a workspace works with: its own, plus those lent to it by valid rights."""
    # Reup sources (source_platform set) have their own library.
    own = and_(StudioAsset.workspace_id == workspace_id, StudioAsset.source_platform.is_(None))
    lent = _valid_reuses([workspace_id])
    if project_id is not None:
        own = and_(own, StudioAsset.project_id == project_id)
        lent = lent.where(StudioAssetReuse.project_id == project_id)
    return or_(own, StudioAsset.media_asset_id.in_(lent))


def _path_matches(q: str):
    """The source path contains the text. One pass over the files, not one lookup per shot."""
    return StudioAsset.media_asset_id.in_(
        select(MediaFileVariant.asset_id).where(
            MediaFileVariant.kind == MediaVariantKind.ORIGINAL,
            MediaFileVariant.relative_path.icontains(q, autoescape=True),
        )
    )


def list_assets(session: Session, actor: Actor, f: AssetFilters) -> tuple[list[StudioAsset], int]:
    workspace = workspaces.get_workspace(session, actor, f.workspace_id)
    stmt = select(StudioAsset).where(_in_workspace(workspace.id, f.project_id))
    if f.shoot_id is not None:
        stmt = stmt.where(StudioAsset.shoot_id == f.shoot_id)
    if f.status is not None:
        stmt = stmt.where(StudioAsset.processing_status == f.status)
    if f.q:
        stmt = stmt.where(_path_matches(f.q))
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = session.scalars(
        stmt.options(*_ASSET_OPTIONS)
        .order_by(StudioAsset.created_at.desc(), StudioAsset.id)
        .offset((f.page - 1) * f.page_size)
        .limit(f.page_size)
    )
    return list(items), total


def update_asset(
    session: Session, actor: Actor, asset_id: uuid.UUID, body: s.AssetUpdate
) -> StudioAsset:
    asset = _own_asset(session, actor, asset_id)
    _not_a_source(asset.media_asset)
    _required(body, "source_type")
    project_id = body.project_id if "project_id" in body.model_fields_set else asset.project_id
    shoot_id = body.shoot_id if "shoot_id" in body.model_fields_set else asset.shoot_id
    project = _get(session, actor, StudioProject, project_id, "Project") if project_id else None
    shoot = _get(session, actor, StudioShoot, shoot_id, "Shoot") if shoot_id else None
    _same(asset.workspace_id, project, shoot)
    if shoot is not None:
        if project is not None and shoot.project_id != project.id:
            raise StudioError("The shoot belongs to another project")
        project_id = shoot.project_id
    asset.project_id, asset.shoot_id = project_id, shoot_id
    _set(asset, body, "source_type", "retention_date", "notes")
    if "provenance" in body.model_fields_set:
        asset.provenance = body.provenance.model_dump(mode="json") if body.provenance else None
    if "recorded_at" in body.model_fields_set:
        asset.recorded_at = body.recorded_at
        asset.recorded_at_source = "manual" if body.recorded_at else None
        groups = set()
        for take in takes.asset_takes(session, asset):
            take.recorded_at = body.recorded_at
            groups.add((take.shoot_id, take.look_id))
        for shoot_key, look_key in groups:
            takes.renumber(session, shoot_key, look_key)
    if body.reviewed:
        _reviewed(asset)
    session.flush()
    return asset


def _reviewed(asset: StudioAsset) -> None:
    asset.review_notes = []
    if (
        asset.processing_status == StudioProcessingStatus.NEEDS_REVIEW
        and asset.identification != StudioIdentification.UNIDENTIFIED
    ):
        asset.processing_status = StudioProcessingStatus.READY


def retry(
    session: Session, actor: Actor, asset_id: uuid.UUID, *, settings: Settings, restart: bool
) -> StudioAsset:
    asset = _own_asset(session, actor, asset_id)
    _not_a_source(asset.media_asset)  # R0A-1 registers sources; processing comes with R0B
    ingest.enqueue(session, asset, max_attempts=settings.studio_job_max_attempts, restart=restart)
    return asset


def identify(
    session: Session, actor: Actor, asset_id: uuid.UUID, body: s.IdentifyRequest
) -> StudioAsset:
    """An operator's answer for a clip whose slate is missing or wrong."""
    asset = _own_asset(session, actor, asset_id)
    _not_a_source(asset.media_asset)
    if body.mode == "not_required":
        asset.identification = StudioIdentification.NOT_REQUIRED
        _reviewed(asset)
        session.flush()
        return asset
    if body.shoot_id is None:
        raise StudioError("Choose a shoot")
    fmap = _map(asset)
    if takes.asset_takes(session, asset):
        raise StudioConflictError("This clip already has takes; edit them instead")
    create_take(
        session,
        actor,
        s.TakeCreate(
            studio_asset_id=asset.id,
            shoot_id=body.shoot_id,
            look_id=body.look_id,
            in_frame=0,
            out_frame=fmap.frame_count,
        ),
    )
    return asset


def _map(asset: StudioAsset) -> FrameMap:
    fmap = takes.frame_map(asset)
    if fmap is None:
        raise StudioConflictError("This file has not been analysed yet")
    return fmap


def _check_range(fmap: FrameMap, in_frame: int, out_frame: int) -> None:
    if not 0 <= in_frame < out_frame <= fmap.frame_count:
        raise StudioError(
            f"Frames must satisfy 0 <= in < out <= {fmap.frame_count}",
            details={"frame_count": fmap.frame_count},
        )


# ---------------------------------------------------------------------------- takes


def list_takes(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    *,
    page: int = 1,
    page_size: int = 100,
    **filters: Any,
):
    stmt = _scoped(session, actor, StudioTake, workspace_id)
    for name, value in filters.items():
        if value is not None:
            stmt = stmt.where(getattr(StudioTake, name) == value)
    stmt = stmt.order_by(
        StudioTake.shoot_id, StudioTake.look_id, StudioTake.take_order, StudioTake.id
    )
    return list(session.scalars(_page(stmt, page, page_size)))


def create_take(session: Session, actor: Actor, body: s.TakeCreate) -> StudioTake:
    asset = _own_asset(session, actor, body.studio_asset_id)
    _not_a_source(asset.media_asset)
    shoot = _get(session, actor, StudioShoot, body.shoot_id, "Shoot")
    look = _look_of(session, actor, shoot, body.look_id)
    _same(asset.workspace_id, shoot, look)
    if asset.project_id is not None and asset.project_id != shoot.project_id:
        raise StudioError("The shoot belongs to another project")
    fmap = _map(asset)
    first = body.in_frame or 0
    last = body.out_frame if body.out_frame is not None else fmap.frame_count
    _check_range(fmap, first, last)
    if any(t.in_frame < last and first < t.out_frame for t in takes.asset_takes(session, asset)):
        raise StudioConflictError("Another take of this clip covers these frames")
    take = takes.build_take(
        asset,
        fmap,
        shoot_id=shoot.id,
        look_id=look.id if look else None,
        in_frame=first,
        out_frame=last,
        identification=StudioIdentification.MANUAL,
    )
    session.add(take)
    asset.project_id = shoot.project_id
    asset.shoot_id = asset.shoot_id or shoot.id
    asset.identification = StudioIdentification.MANUAL
    _reviewed(asset)
    takes.renumber(session, shoot.id, take.look_id)
    takes.link_shots(session, asset)
    return take


def update_take(
    session: Session, actor: Actor, take_id: uuid.UUID, body: s.TakeUpdate
) -> StudioTake:
    take = _get(session, actor, StudioTake, take_id, "Take")
    asset = _own_asset(session, actor, take.studio_asset_id)
    _required(body, "shoot_id", "take_order", "in_frame", "out_frame")
    before = (take.shoot_id, take.look_id)
    shoot = _get(session, actor, StudioShoot, body.shoot_id or take.shoot_id, "Shoot")
    if "look_id" in body.model_fields_set:
        look_id = body.look_id
    else:
        look_id = take.look_id if shoot.id == take.shoot_id else None
    look = _look_of(session, actor, shoot, look_id)
    _same(asset.workspace_id, shoot, look)
    if asset.project_id is not None and asset.project_id != shoot.project_id:
        raise StudioError("The shoot belongs to another project")
    fmap = _map(asset)
    first = take.in_frame if body.in_frame is None else body.in_frame
    last = take.out_frame if body.out_frame is None else body.out_frame
    _check_range(fmap, first, last)
    if any(
        t.id != take.id and t.in_frame < last and first < t.out_frame
        for t in takes.asset_takes(session, asset)
    ):
        raise StudioConflictError("Another take of this clip covers these frames")
    take.shoot_id, take.look_id = shoot.id, look.id if look else None
    take.in_frame, take.out_frame = first, last
    source_first, source_end = fmap.source_range(first, last)
    take.source_start_seconds = float(fmap.source_seconds(source_first))
    take.source_end_seconds = float(fmap.source_seconds(source_end - 1))
    # From now on the operator's word counts: detection never replaces this take again.
    take.identification = StudioIdentification.MANUAL
    asset.identification = StudioIdentification.MANUAL
    asset.shoot_id = shoot.id
    _set(take, body, "notes")
    if body.take_order is not None:
        take.take_order, take.order_source = body.take_order, slate.ORDER_MANUAL
    elif body.automatic_order or before != (take.shoot_id, take.look_id):
        take.order_source = slate.ORDER_SEQUENCE
    for shoot_key, look_key in {before, (take.shoot_id, take.look_id)}:
        takes.renumber(session, shoot_key, look_key)
    takes.link_shots(session, asset)
    _reviewed(asset)
    session.flush()
    return take


def delete_take(session: Session, actor: Actor, take_id: uuid.UUID) -> None:
    """Remove the grouping only: the clip and its shots stay."""
    take = _get(session, actor, StudioTake, take_id, "Take")
    asset = _own_asset(session, actor, take.studio_asset_id)
    group = (take.shoot_id, take.look_id)
    for shot in takes.asset_shots(session, asset):
        if shot.take_id == take.id:
            shot.take_id = shot.look_id = None
    session.flush()
    session.delete(take)
    session.flush()
    takes.renumber(session, *group)
    if not takes.asset_takes(session, asset):
        asset.identification = StudioIdentification.UNIDENTIFIED
        if asset.processing_status == StudioProcessingStatus.READY:
            asset.processing_status = StudioProcessingStatus.NEEDS_REVIEW


# ---------------------------------------------------------------------------- shots


@dataclass(frozen=True, slots=True)
class ShotFilters:
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    shoot_id: uuid.UUID | None = None
    look_id: uuid.UUID | None = None
    take_id: uuid.UUID | None = None
    studio_asset_id: uuid.UUID | None = None
    status: StudioProcessingStatus | None = None
    q: str | None = None
    include_slates: bool = False
    page: int = 1
    page_size: int = 50


_SHOT_OPTIONS = (
    selectinload(StudioShot.asset)
    .selectinload(StudioAsset.media_asset)
    .selectinload(MediaAsset.variants),
    selectinload(StudioShot.take),
    selectinload(StudioShot.look),
)


def list_shots(session: Session, actor: Actor, f: ShotFilters) -> tuple[list[StudioShot], int]:
    workspace = workspaces.get_workspace(session, actor, f.workspace_id)
    stmt = (
        select(StudioShot)
        .join(StudioAsset, StudioAsset.id == StudioShot.studio_asset_id)
        .outerjoin(StudioTake, StudioTake.id == StudioShot.take_id)
        .where(_in_workspace(workspace.id, f.project_id))
    )
    if f.shoot_id is not None:
        stmt = stmt.where(
            or_(
                StudioTake.shoot_id == f.shoot_id,
                and_(StudioTake.id.is_(None), StudioAsset.shoot_id == f.shoot_id),
            )
        )
    if f.look_id is not None:
        stmt = stmt.where(StudioShot.look_id == f.look_id)
    if f.take_id is not None:
        stmt = stmt.where(StudioShot.take_id == f.take_id)
    if f.studio_asset_id is not None:
        stmt = stmt.where(StudioShot.studio_asset_id == f.studio_asset_id)
    if f.status is not None:
        stmt = stmt.where(StudioAsset.processing_status == f.status)
    if not f.include_slates:
        stmt = stmt.where(StudioShot.is_slate.is_(False))
    if f.q:
        stmt = stmt.where(
            or_(
                StudioShot.label.icontains(f.q, autoescape=True),
                StudioShot.notes.icontains(f.q, autoescape=True),
                _path_matches(f.q),
            )
        )
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = session.scalars(
        stmt.options(*_SHOT_OPTIONS)
        .order_by(StudioAsset.recorded_at.desc().nulls_last(), StudioAsset.id, StudioShot.in_frame)
        .offset((f.page - 1) * f.page_size)
        .limit(f.page_size)
    )
    return list(items), total


def _shot(session: Session, actor: Actor, shot_id: uuid.UUID, version: int) -> StudioShot:
    shot = session.scalar(
        select(StudioShot)
        .options(*_SHOT_OPTIONS)
        .where(
            StudioShot.id == shot_id,
            StudioShot.organization_id == actor.organization_id,
            StudioShot.workspace_id.in_(workspaces.accessible_ids(actor)),
        )
        .with_for_update(of=StudioShot)
        .execution_options(populate_existing=True)
    )
    if shot is None:
        raise NotFoundError("Shot not found")
    if shot.version != version:
        raise StudioConflictError("This shot changed since the page loaded; reload it")
    return shot


def _touch(shot: StudioShot) -> None:
    """An operator changed it: detection never replaces it again."""
    shot.origin = StudioShotOrigin.MANUAL
    shot.version += 1


def update_shot(
    session: Session, actor: Actor, shot_id: uuid.UUID, body: s.ShotUpdate
) -> StudioShot:
    shot = _shot(session, actor, shot_id, body.version)
    _required(body, "in_frame", "out_frame", "meta")
    first = shot.in_frame if body.in_frame is None else body.in_frame
    last = shot.out_frame if body.out_frame is None else body.out_frame
    if (first, last) != (shot.in_frame, shot.out_frame):
        fmap = _map(shot.asset)
        _check_range(fmap, first, last)
        takes.place_shot(shot, fmap, first, last)
    if "look_id" in body.model_fields_set and body.look_id != shot.look_id:
        if shot.take_id is not None:
            raise StudioError("This shot's look comes from its take; change the take")
        look = _get(session, actor, StudioLook, body.look_id, "Look") if body.look_id else None
        _same(shot.workspace_id, look)
        shot.look_id = look.id if look else None
    _set(shot, body, "label", "notes", "meta")
    _touch(shot)
    takes.link_shots(session, shot.asset)
    return shot


def create_shot(session: Session, actor: Actor, body: s.ShotCreate) -> StudioShot:
    asset = _own_asset(session, actor, body.studio_asset_id)
    fmap = _map(asset)
    _check_range(fmap, body.in_frame, body.out_frame)
    shot = takes.build_shot(
        asset, fmap, body.in_frame, body.out_frame, origin=StudioShotOrigin.MANUAL
    )
    shot.label = body.label
    session.add(shot)
    takes.link_shots(session, asset)
    return shot


def split_shot(
    session: Session, actor: Actor, shot_id: uuid.UUID, body: s.ShotSplit
) -> list[StudioShot]:
    shot = _shot(session, actor, shot_id, body.version)
    if not shot.in_frame < body.at_frame < shot.out_frame:
        raise StudioError("Split inside the shot")
    fmap = _map(shot.asset)
    end = shot.out_frame
    second = takes.build_shot(shot.asset, fmap, body.at_frame, end, origin=StudioShotOrigin.MANUAL)
    second.notes, second.meta, second.look_id = shot.notes, dict(shot.meta), shot.look_id
    takes.place_shot(shot, fmap, shot.in_frame, body.at_frame)
    _touch(shot)
    session.add(second)
    takes.link_shots(session, shot.asset)
    return [shot, second]


def merge_shots(
    session: Session, actor: Actor, shot_id: uuid.UUID, body: s.ShotMerge
) -> StudioShot:
    shot = _shot(session, actor, shot_id, body.version)
    other = _shot(session, actor, body.with_id, body.with_version)
    if shot.id == other.id or shot.studio_asset_id != other.studio_asset_id:
        raise StudioError("Only two shots of the same clip can be merged")
    first, second = sorted((shot, other), key=lambda x: x.in_frame)
    if first.out_frame < second.in_frame:
        raise StudioError("Only neighbouring shots can be merged")
    takes.place_shot(
        first, _map(first.asset), first.in_frame, max(first.out_frame, second.out_frame)
    )
    first.label = first.label or second.label
    first.notes = "\n".join(n for n in (first.notes, second.notes) if n) or None
    first.meta = {**second.meta, **first.meta}
    first.is_slate = first.is_slate and second.is_slate
    _touch(first)
    session.delete(second)
    session.flush()
    takes.link_shots(session, first.asset)
    return first


def delete_shot(session: Session, actor: Actor, shot_id: uuid.UUID, version: int) -> None:
    """Remove the library entry; the footage itself is untouched."""
    session.delete(_shot(session, actor, shot_id, version))
    session.flush()


# ------------------------------------------------------------------------- baseline


def create_baseline(session: Session, actor: Actor, body: s.BaselineCreate) -> StudioBaseline:
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    project = (
        _get(session, actor, StudioProject, body.project_id, "Project") if body.project_id else None
    )
    _same(workspace.id, project)
    if body.production_cost is not None and body.currency is None:
        raise StudioError("Give the currency of the cost")
    row = StudioBaseline(organization_id=actor.organization_id, **body.model_dump())
    session.add(row)
    session.flush()
    session.refresh(row)
    return row


def list_baselines(
    session: Session, actor: Actor, workspace_id: uuid.UUID, *, page: int = 1, page_size: int = 100
) -> list[StudioBaseline]:
    stmt = _scoped(session, actor, StudioBaseline, workspace_id).order_by(
        StudioBaseline.recorded_on.desc(), StudioBaseline.created_at.desc(), StudioBaseline.id
    )
    return list(session.scalars(_page(stmt, page, page_size)))


# ---------------------------------------------------------------------------- files


def preview_path(
    session: Session, actor: Actor, asset_id: uuid.UUID, registry: MediaRootRegistry
) -> tuple[Path, str]:
    """What the browser plays: the working copy of a video, the file itself for imported
    images and audio (types it can show)."""
    asset, _ = readable_asset(session, actor, asset_id)
    kind = (
        MediaVariantKind.WORKING
        if asset.media_type == StudioMediaType.VIDEO
        else MediaVariantKind.ORIGINAL
    )
    variant = asset.media_asset.variant(kind)
    if asset.media_asset.asset_kind == MediaAssetKind.SOURCE and (
        variant is None or variant.status != MediaVariantStatus.PRESENT
    ):
        # A source can be watched before its working copy exists.
        variant = asset.media_asset.variant(MediaVariantKind.ORIGINAL)
    if variant is None or variant.status != MediaVariantStatus.PRESENT:
        raise NotFoundError("The preview is not ready yet")
    path = registry.resolve_variant(variant)
    if not path.is_file():
        raise NotFoundError("The preview file is missing")
    types = {
        ".mp4": "video/mp4",
        ".m4v": "video/mp4",
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".flac": "audio/flac",
    }
    return path, types.get(path.suffix.lower(), "application/octet-stream")


def thumbnail_path(
    session: Session, actor: Actor, asset_id: uuid.UUID, registry: MediaRootRegistry
) -> Path:
    asset, _ = readable_asset(session, actor, asset_id)
    variant = asset.media_asset.variant(MediaVariantKind.THUMBNAIL)
    if variant is None or asset.media_asset.thumbnail_status != ThumbnailStatus.READY:
        raise NotFoundError("Thumbnail not generated yet")
    path = registry.resolve_variant(variant)
    if not path.is_file():
        raise NotFoundError("Thumbnail file is missing")
    return path


# ------------------------------------------------------------------------ responses


def look_response(look: StudioLook) -> s.LookResponse:
    return s.LookResponse(
        id=look.id,
        shoot_id=look.shoot_id,
        name=look.name,
        notes=look.notes,
        items=[
            s.LookItemResponse(
                product_id=i.product_id,
                product_name=i.product.name if i.product else None,
                sku_label=i.sku_label,
            )
            for i in look.items
        ],
    )


def shoot_response(shoot: StudioShoot) -> s.ShootResponse:
    return s.ShootResponse(
        id=shoot.id,
        workspace_id=shoot.workspace_id,
        project_id=shoot.project_id,
        name=shoot.name,
        shoot_date=shoot.shoot_date,
        notes=shoot.notes,
        meta=shoot.meta,
        looks=[look_response(look) for look in shoot.looks],
    )


def _thumbnail_url(asset: StudioAsset, prefix: str) -> str | None:
    ready = asset.media_asset.thumbnail_status == ThumbnailStatus.READY
    return f"{prefix}/assets/{asset.id}/thumbnail" if ready else None


def asset_response(asset: StudioAsset, *, prefix: str, reused: bool) -> s.AssetResponse:
    media = asset.media_asset

    def present(kind: MediaVariantKind) -> MediaFileVariant | None:
        variant = media.variant(kind)
        ok = variant is not None and variant.status == MediaVariantStatus.PRESENT
        return variant if ok else None

    original = media.variant(MediaVariantKind.ORIGINAL)
    proxy, working = present(MediaVariantKind.PROXY), present(MediaVariantKind.WORKING)
    playable = working is not None or (
        asset.media_type != StudioMediaType.VIDEO and original is not None
    )
    return s.AssetResponse(
        id=asset.id,
        media_asset_id=media.id,
        workspace_id=asset.workspace_id,
        project_id=None if reused else asset.project_id,
        shoot_id=None if reused else asset.shoot_id,
        title=media.title,
        relative_path=original.relative_path if original else None,
        proxy_path=proxy.relative_path if proxy else None,
        working_path=working.relative_path if working else None,
        source_type=asset.source_type,
        media_type=asset.media_type,
        processing_status=asset.processing_status,
        processing_error=asset.processing_error,
        identification=asset.identification,
        review_notes=asset.review_notes,
        proxy_state=asset.proxy_state,
        content_hash=asset.content_hash,
        fingerprint=original.fingerprint if original else None,
        file_size=original.file_size if original else None,
        working_size=working.file_size if working else None,
        width=asset.analysis.get("width") or media.width,
        height=asset.analysis.get("height") or media.height,
        duration_seconds=media.duration_seconds,
        video_codec=media.video_codec,
        audio_codec=media.audio_codec,
        fps_num=asset.fps_num,
        fps_den=asset.fps_den,
        frame_count=asset.frame_count,
        variable_frame_rate=bool(asset.analysis.get("variable_frame_rate")),
        recorded_at=asset.recorded_at,
        recorded_at_source=asset.recorded_at_source,
        provenance=s.Provenance(**asset.provenance) if asset.provenance else None,
        retention_date=asset.retention_date,
        notes=None if reused else asset.notes,
        reused=reused,
        preview_url=f"{prefix}/assets/{asset.id}/preview" if playable else None,
        thumbnail_url=_thumbnail_url(asset, prefix),
        job=s.JobResponse.model_validate(asset.job) if asset.job else None,
        created_at=asset.created_at,
    )


def shot_response(shot: StudioShot, *, prefix: str, workspace_id: uuid.UUID) -> s.ShotResponse:
    asset = shot.asset
    reused = shot.workspace_id != workspace_id
    original = asset.media_asset.variant(MediaVariantKind.ORIGINAL)
    return s.ShotResponse(
        id=shot.id,
        studio_asset_id=asset.id,
        media_asset_id=asset.media_asset_id,
        take_id=None if reused else shot.take_id,
        take_order=shot.take.take_order if shot.take and not reused else None,
        look_id=None if reused else shot.look_id,
        look_name=shot.look.name if shot.look and not reused else None,
        source_title=asset.media_asset.title,
        source_path=original.relative_path if original else None,
        processing_status=asset.processing_status,
        in_frame=shot.in_frame,
        out_frame=shot.out_frame,
        source_in_frame=shot.source_in_frame,
        source_out_frame=shot.source_out_frame,
        in_seconds=shot.in_seconds,
        out_seconds=shot.out_seconds,
        fps_num=asset.fps_num or 1,
        fps_den=asset.fps_den or 1,
        origin=shot.origin,
        is_slate=shot.is_slate,
        label=shot.label,
        notes=None if reused else shot.notes,
        meta={} if reused else shot.meta,
        version=shot.version,
        reused=reused,
        preview_url=f"{prefix}/assets/{asset.id}/preview",
        thumbnail_url=_thumbnail_url(asset, prefix),
    )
