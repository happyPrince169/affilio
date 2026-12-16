"""Studio HTTP routes (F0). Everything is scoped by workspace in the service."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import FileResponse

from affilio.api.deps import (
    CurrentIdentity,
    DbSession,
    ForbiddenError,
    Identity,
    MediaRegistry,
    RequireAdmin,
    RequireEditor,
    SettingsDep,
    require_scope,
)
from affilio.core.audit import record_audit
from affilio.core.enums import MembershipRole, SourceClass, StudioProcessingStatus
from affilio.core.errors import NotFoundError
from affilio.modules.identity import service as identity_service
from affilio.modules.identity import workspaces
from affilio.modules.identity.workspaces import Actor
from affilio.modules.studio import (
    costs,
    cut_plans,
    douyin,
    edits,
    imports,
    localize,
    metrics,
    projects,
    providers,
    recipes,
    reup,
    screen_text,
    service,
    targets,
    workers,
)
from affilio.modules.studio import schemas as s

router = APIRouter(prefix="/studio", tags=["studio"])


def actor_of(identity: Identity) -> Actor:
    if identity.user is None:
        raise ForbiddenError("Studio is for signed-in people")
    return Actor(identity.organization.id, identity.user_id, identity.role)


def get_actor(identity: CurrentIdentity) -> Actor:
    return actor_of(identity)


CurrentActor = Annotated[Actor, Depends(get_actor)]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=service.MAX_PAGE_SIZE)]
Search = Annotated[str | None, Query(max_length=120)]


def _audit(session, identity: Identity, action: str, kind: str, row: Any, **data: Any) -> None:
    record_audit(
        session,
        organization_id=identity.organization.id,
        identity=identity,
        action=f"studio.{action}",
        entity_type=kind,
        entity_id=row.id,
        data={k: str(v) if isinstance(v, uuid.UUID) else v for k, v in data.items()} or None,
    )


RenderRegistrar = Annotated[
    Identity,
    Depends(require_scope(identity_service.SCOPE_STUDIO_REGISTER, user_role=MembershipRole.ADMIN)),
]


def _prefix(settings) -> str:
    return f"{settings.api_v1_prefix}/studio"


@router.get("/status", response_model=s.StatusResponse)
def read_status(_actor: CurrentActor, registry: MediaRegistry):
    return s.StatusResponse(configured=registry.studio is not None)


# -------------------------------------------------------------------------- workspaces


@router.get("/workspaces", response_model=list[s.WorkspaceResponse])
def list_workspaces(session: DbSession, actor: CurrentActor):
    return workspaces.list_workspaces(session, actor)


@router.post("/workspaces", response_model=s.WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(body: s.WorkspaceCreate, session: DbSession, identity: RequireAdmin):
    row = service.create_workspace(session, actor_of(identity), body)
    _audit(session, identity, "workspace_created", "workspace", row, type=row.type.value)
    session.commit()
    return row


@router.patch("/workspaces/{workspace_id}", response_model=s.WorkspaceResponse)
def update_workspace(
    workspace_id: uuid.UUID, body: s.WorkspaceUpdate, session: DbSession, identity: RequireAdmin
):
    row = service.update_workspace(session, actor_of(identity), workspace_id, body)
    _audit(session, identity, "workspace_updated", "workspace", row)
    session.commit()
    return row


@router.get("/workspaces/{workspace_id}/members", response_model=s.MembersResponse)
def read_members(workspace_id: uuid.UUID, session: DbSession, identity: RequireAdmin):
    row = workspaces.get_workspace(session, actor_of(identity), workspace_id)
    return s.MembersResponse(user_ids=workspaces.member_ids(session, row))


@router.put("/workspaces/{workspace_id}/members", response_model=s.MembersResponse)
def set_members(
    workspace_id: uuid.UUID, body: s.MembersUpdate, session: DbSession, identity: RequireAdmin
):
    row = workspaces.get_workspace(session, actor_of(identity), workspace_id)
    ids = workspaces.set_members(session, row, body.user_ids)
    _audit(session, identity, "workspace_members", "workspace", row, user_ids=[str(i) for i in ids])
    session.commit()
    return s.MembersResponse(user_ids=ids)


# ------------------------------------------------------------- projects, shoots, looks


@router.get("/projects", response_model=list[s.ProjectResponse])
def list_projects(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    page: Page = 1,
    page_size: PageSize = 100,
):
    return service.list_projects(session, actor, workspace_id, page=page, page_size=page_size)


@router.post("/projects", response_model=s.ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(body: s.ProjectCreate, session: DbSession, identity: RequireEditor):
    row = service.create_project(session, actor_of(identity), body)
    _audit(session, identity, "project_created", "studio_project", row)
    session.commit()
    return row


@router.patch("/projects/{project_id}", response_model=s.ProjectResponse)
def update_project(
    project_id: uuid.UUID, body: s.ProjectUpdate, session: DbSession, identity: RequireEditor
):
    row = service.update_project(session, actor_of(identity), project_id, body)
    _audit(session, identity, "project_updated", "studio_project", row)
    session.commit()
    return row


@router.get("/shoots", response_model=list[s.ShootResponse])
def list_shoots(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    project_id: uuid.UUID | None = None,
    page: Page = 1,
    page_size: PageSize = 100,
):
    rows = service.list_shoots(
        session, actor, workspace_id, project_id, page=page, page_size=page_size
    )
    return [service.shoot_response(row) for row in rows]


@router.post("/shoots", response_model=s.ShootResponse, status_code=status.HTTP_201_CREATED)
def create_shoot(body: s.ShootCreate, session: DbSession, identity: RequireEditor):
    row = service.create_shoot(session, actor_of(identity), body)
    _audit(session, identity, "shoot_created", "studio_shoot", row)
    session.commit()
    return service.shoot_response(row)


@router.patch("/shoots/{shoot_id}", response_model=s.ShootResponse)
def update_shoot(
    shoot_id: uuid.UUID, body: s.ShootUpdate, session: DbSession, identity: RequireEditor
):
    row = service.update_shoot(session, actor_of(identity), shoot_id, body)
    _audit(session, identity, "shoot_updated", "studio_shoot", row)
    session.commit()
    return service.shoot_response(row)


@router.get("/shoots/{shoot_id}/slate.svg", summary="Printable QR slate")
def read_slate(
    shoot_id: uuid.UUID, session: DbSession, actor: CurrentActor, look_id: uuid.UUID | None = None
) -> Response:
    payload, svg = service.slate_for(session, actor, shoot_id, look_id)
    return Response(
        svg,
        media_type="image/svg+xml",
        headers={"Cache-Control": "private, no-store", "X-Slate-Payload": payload},
    )


@router.post("/looks", response_model=s.LookResponse, status_code=status.HTTP_201_CREATED)
def create_look(body: s.LookCreate, session: DbSession, identity: RequireEditor):
    row = service.create_look(session, actor_of(identity), body)
    _audit(session, identity, "look_created", "studio_look", row, items=len(body.items))
    session.commit()
    return service.look_response(row)


@router.patch("/looks/{look_id}", response_model=s.LookResponse)
def update_look(
    look_id: uuid.UUID, body: s.LookUpdate, session: DbSession, identity: RequireEditor
):
    row = service.update_look(session, actor_of(identity), look_id, body)
    _audit(session, identity, "look_updated", "studio_look", row)
    session.commit()
    return service.look_response(row)


# ------------------------------------------------------------------------------ assets


@router.get("/footage", response_model=list[s.FootageItem], summary="Footage not yet in Studio")
def list_footage(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    q: Search = None,
    page: Page = 1,
    page_size: PageSize = 100,
):
    return service.unenrolled_footage(
        session, actor, workspace_id, q, page=page, page_size=page_size
    )


@router.post("/assets/enrol-folder", response_model=s.EnrolFolderResult)
def enrol_folder(
    body: s.EnrolFolderRequest,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
    registry: MediaRegistry,
):
    result = service.enrol_folder(
        session, actor_of(identity), body, settings=settings, registry=registry
    )
    record_audit(
        session,
        organization_id=identity.organization.id,
        identity=identity,
        action="studio.folder_enrolled",
        entity_type="workspace",
        entity_id=body.workspace_id,
        data={"folder": body.folder, "added": result.added, "refused": len(result.refused)},
    )
    session.commit()
    return result


@router.get("/workers", response_model=list[s.WorkerSlotResponse], summary="Worker machines")
def list_workers(session: DbSession, identity: RequireAdmin):
    actor_of(identity)
    return workers.list_slots(session)


@router.patch("/workers/{machine_id}", response_model=list[s.WorkerSlotResponse])
def update_worker(
    machine_id: str, body: s.WorkerUpdate, session: DbSession, identity: RequireAdmin
):
    actor_of(identity)
    rows = workers.configure(
        session,
        machine_id,
        enabled=body.enabled,
        max_running=body.max_running,
        set_max="max_running" in body.model_fields_set,
    )
    _audit(
        session,
        identity,
        "worker_configured",
        "studio_worker",
        rows[0],
        machine_id=machine_id,
        **body.model_dump(exclude_unset=True),
    )
    session.commit()
    return rows


@router.get("/metrics", response_model=s.MetricsResponse, summary="Measured processing figures")
def read_metrics(
    session: DbSession,
    identity: RequireAdmin,
    settings: SettingsDep,
    registry: MediaRegistry,
    workspace_id: uuid.UUID | None = None,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
):
    return metrics.measure(
        session, actor_of(identity), settings, registry, workspace_id=workspace_id, days=days
    )


@router.post("/assets/enrol", response_model=list[s.EnrolResult], summary="Add files to Studio")
def enrol(
    body: s.EnrolRequest,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
    registry: MediaRegistry,
):
    results = service.enrol(session, actor_of(identity), body, settings=settings, registry=registry)
    record_audit(
        session,
        organization_id=identity.organization.id,
        identity=identity,
        action="studio.assets_enrolled",
        entity_type="workspace",
        entity_id=body.workspace_id,
        data={"ok": sum(r.ok for r in results), "refused": sum(not r.ok for r in results)},
    )
    session.commit()
    return results


@router.get("/assets", response_model=s.AssetPage)
def list_assets(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    settings: SettingsDep,
    project_id: uuid.UUID | None = None,
    shoot_id: uuid.UUID | None = None,
    status_filter: Annotated[StudioProcessingStatus | None, Query(alias="status")] = None,
    q: Search = None,
    page: Page = 1,
    page_size: PageSize = 50,
):
    items, total = service.list_assets(
        session,
        actor,
        service.AssetFilters(workspace_id, project_id, shoot_id, status_filter, q, page, page_size),
    )
    return s.AssetPage(
        items=[
            service.asset_response(
                a, prefix=_prefix(settings), reused=a.workspace_id != workspace_id
            )
            for a in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/assets/{asset_id}", response_model=s.AssetResponse)
def read_asset(asset_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep):
    asset, reused = service.readable_asset(session, actor, asset_id)
    return service.asset_response(asset, prefix=_prefix(settings), reused=reused)


def _saved_asset(session, identity: Identity, settings, asset_id: uuid.UUID) -> s.AssetResponse:
    session.commit()
    session.expire_all()
    asset, reused = service.readable_asset(session, actor_of(identity), asset_id)
    return service.asset_response(asset, prefix=_prefix(settings), reused=reused)


@router.patch("/assets/{asset_id}", response_model=s.AssetResponse)
def update_asset(
    asset_id: uuid.UUID,
    body: s.AssetUpdate,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    row = service.update_asset(session, actor_of(identity), asset_id, body)
    _audit(
        session,
        identity,
        "asset_updated",
        "studio_asset",
        row,
        fields=sorted(body.model_fields_set),
    )
    return _saved_asset(session, identity, settings, asset_id)


@router.post("/assets/{asset_id}/retry", response_model=s.AssetResponse)
def retry_asset(
    asset_id: uuid.UUID,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
    restart: bool = False,
):
    row = service.retry(session, actor_of(identity), asset_id, settings=settings, restart=restart)
    _audit(session, identity, "asset_retried", "studio_asset", row, restart=restart)
    return _saved_asset(session, identity, settings, asset_id)


@router.post("/assets/{asset_id}/identify", response_model=s.AssetResponse)
def identify_asset(
    asset_id: uuid.UUID,
    body: s.IdentifyRequest,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    row = service.identify(session, actor_of(identity), asset_id, body)
    _audit(session, identity, "asset_identified", "studio_asset", row, mode=body.mode)
    return _saved_asset(session, identity, settings, asset_id)


@router.get("/assets/{asset_id}/preview", response_class=FileResponse)
def stream_preview(
    asset_id: uuid.UUID, session: DbSession, actor: CurrentActor, registry: MediaRegistry
) -> Response:
    path, media_type = service.preview_path(session, actor, asset_id, registry)
    return FileResponse(
        path,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            "Accept-Ranges": "bytes",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/assets/{asset_id}/thumbnail", response_class=FileResponse)
def read_thumbnail(
    asset_id: uuid.UUID, session: DbSession, actor: CurrentActor, registry: MediaRegistry
) -> Response:
    return FileResponse(
        service.thumbnail_path(session, actor, asset_id, registry),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


# ------------------------------------------------------------------------------- takes


@router.get("/takes", response_model=list[s.TakeResponse])
def list_takes(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    shoot_id: uuid.UUID | None = None,
    look_id: uuid.UUID | None = None,
    studio_asset_id: uuid.UUID | None = None,
    page: Page = 1,
    page_size: PageSize = 100,
):
    return service.list_takes(
        session,
        actor,
        workspace_id,
        shoot_id=shoot_id,
        look_id=look_id,
        studio_asset_id=studio_asset_id,
        page=page,
        page_size=page_size,
    )


@router.post("/takes", response_model=s.TakeResponse, status_code=status.HTTP_201_CREATED)
def create_take(body: s.TakeCreate, session: DbSession, identity: RequireEditor):
    row = service.create_take(session, actor_of(identity), body)
    _audit(session, identity, "take_created", "studio_take", row)
    session.commit()
    return row


@router.patch("/takes/{take_id}", response_model=s.TakeResponse)
def update_take(
    take_id: uuid.UUID, body: s.TakeUpdate, session: DbSession, identity: RequireEditor
):
    row = service.update_take(session, actor_of(identity), take_id, body)
    _audit(
        session, identity, "take_updated", "studio_take", row, fields=sorted(body.model_fields_set)
    )
    session.commit()
    return row


@router.delete("/takes/{take_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_take(take_id: uuid.UUID, session: DbSession, identity: RequireEditor) -> None:
    service.delete_take(session, actor_of(identity), take_id)
    record_audit(
        session,
        organization_id=identity.organization.id,
        identity=identity,
        action="studio.take_deleted",
        entity_type="studio_take",
        entity_id=take_id,
    )
    session.commit()


# ------------------------------------------------------------------------------- shots


@router.get("/shots", response_model=s.ShotPage, summary="Search the shot library")
def list_shots(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    settings: SettingsDep,
    project_id: uuid.UUID | None = None,
    shoot_id: uuid.UUID | None = None,
    look_id: uuid.UUID | None = None,
    take_id: uuid.UUID | None = None,
    studio_asset_id: uuid.UUID | None = None,
    status_filter: Annotated[StudioProcessingStatus | None, Query(alias="status")] = None,
    q: Search = None,
    include_slates: bool = False,
    page: Page = 1,
    page_size: PageSize = 50,
):
    items, total = service.list_shots(
        session,
        actor,
        service.ShotFilters(
            workspace_id=workspace_id,
            project_id=project_id,
            shoot_id=shoot_id,
            look_id=look_id,
            take_id=take_id,
            studio_asset_id=studio_asset_id,
            status=status_filter,
            q=q,
            include_slates=include_slates,
            page=page,
            page_size=page_size,
        ),
    )
    return s.ShotPage(
        items=[
            service.shot_response(i, prefix=_prefix(settings), workspace_id=workspace_id)
            for i in items
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def _shot(shot, settings) -> s.ShotResponse:
    return service.shot_response(shot, prefix=_prefix(settings), workspace_id=shot.workspace_id)


@router.post("/shots", response_model=s.ShotResponse, status_code=status.HTTP_201_CREATED)
def create_shot(
    body: s.ShotCreate, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    row = service.create_shot(session, actor_of(identity), body)
    _audit(session, identity, "shot_created", "studio_shot", row)
    session.commit()
    return _shot(row, settings)


@router.patch("/shots/{shot_id}", response_model=s.ShotResponse)
def update_shot(
    shot_id: uuid.UUID,
    body: s.ShotUpdate,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    row = service.update_shot(session, actor_of(identity), shot_id, body)
    _audit(
        session, identity, "shot_updated", "studio_shot", row, fields=sorted(body.model_fields_set)
    )
    session.commit()
    session.refresh(row)
    return _shot(row, settings)


@router.post("/shots/{shot_id}/split", response_model=list[s.ShotResponse])
def split_shot(
    shot_id: uuid.UUID,
    body: s.ShotSplit,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    rows = service.split_shot(session, actor_of(identity), shot_id, body)
    _audit(session, identity, "shot_split", "studio_shot", rows[0], at_frame=body.at_frame)
    session.commit()
    return [_shot(row, settings) for row in rows]


@router.post("/shots/{shot_id}/merge", response_model=s.ShotResponse)
def merge_shots(
    shot_id: uuid.UUID,
    body: s.ShotMerge,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    row = service.merge_shots(session, actor_of(identity), shot_id, body)
    _audit(session, identity, "shot_merged", "studio_shot", row, with_id=body.with_id)
    session.commit()
    return _shot(row, settings)


@router.delete("/shots/{shot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_shot(
    shot_id: uuid.UUID, version: int, session: DbSession, identity: RequireEditor
) -> None:
    service.delete_shot(session, actor_of(identity), shot_id, version)
    record_audit(
        session,
        organization_id=identity.organization.id,
        identity=identity,
        action="studio.shot_deleted",
        entity_type="studio_shot",
        entity_id=shot_id,
    )
    session.commit()


# ---------------------------------------------------------------- rights, reuse, baseline


@router.get("/rights", response_model=list[s.RightsResponse])
def list_rights(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    media_asset_id: uuid.UUID | None = None,
    page: Page = 1,
    page_size: PageSize = 100,
):
    return service.list_rights(
        session, actor, workspace_id, media_asset_id, page=page, page_size=page_size
    )


@router.post("/rights", response_model=s.RightsResponse, status_code=status.HTTP_201_CREATED)
def create_rights(body: s.RightsCreate, session: DbSession, identity: RequireAdmin):
    row = service.create_rights(session, actor_of(identity), body)
    _audit(session, identity, "rights_created", "studio_rights", row)
    session.commit()
    return row


@router.patch("/rights/{rights_id}", response_model=s.RightsResponse)
def update_rights(
    rights_id: uuid.UUID, body: s.RightsUpdate, session: DbSession, identity: RequireAdmin
):
    row = service.update_rights(session, actor_of(identity), rights_id, body)
    _audit(
        session,
        identity,
        "rights_updated",
        "studio_rights",
        row,
        fields=sorted(body.model_fields_set),
    )
    session.commit()
    return row


@router.post("/reuse/check", response_model=s.ReuseDecision, summary="May this asset be reused?")
def check_reuse(body: s.ReuseRequest, session: DbSession, actor: CurrentActor):
    return service.check_reuse(session, actor, body)


@router.post("/reuse", response_model=s.ReuseResponse, status_code=status.HTTP_201_CREATED)
def create_reuse(body: s.ReuseRequest, session: DbSession, identity: RequireEditor):
    row = service.create_reuse(session, actor_of(identity), body)
    _audit(
        session, identity, "asset_reused", "studio_reuse", row, media_asset_id=body.media_asset_id
    )
    session.commit()
    return row


@router.get("/baselines", response_model=list[s.BaselineResponse])
def list_baselines(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    page: Page = 1,
    page_size: PageSize = 100,
):
    return service.list_baselines(session, actor, workspace_id, page=page, page_size=page_size)


@router.post("/baselines", response_model=s.BaselineResponse, status_code=status.HTTP_201_CREATED)
def create_baseline(body: s.BaselineCreate, session: DbSession, identity: RequireEditor):
    row = service.create_baseline(session, actor_of(identity), body)
    _audit(session, identity, "baseline_created", "studio_baseline", row)
    session.commit()
    return row


# ---------------------------------------------------------------------- Reup (R0A-1)


def _imported(session, row) -> s.ImportResponse:
    return imports.responses(session, [row])[0]


@router.get("/reup/summary", response_model=s.ImportSummary, summary="Import progress")
def read_import_summary(
    workspace_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep
):
    return imports.summary(session, actor, workspace_id, settings=settings)


@router.post("/reup/imports", response_model=s.ImportResponse, status_code=status.HTTP_201_CREATED)
def create_import(
    body: s.ImportCreate, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    """Start one file; its bytes go to `/media/uploads/{id}/chunk`."""
    actor_of(identity)
    row = imports.create(session, identity, body, settings=settings)
    _audit(
        session,
        identity,
        "import_created",
        "media_upload",
        row,
        workspace_id=body.workspace_id,
        batch_id=body.batch_id,
        source_class=body.item.source_class.value,
    )
    session.commit()
    return _imported(session, row)


@router.get("/reup/imports", response_model=s.ImportPage)
def list_imports(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    state: s.ImportState | None = None,
    batch_id: uuid.UUID | None = None,
    page: Page = 1,
    page_size: PageSize = 50,
):
    rows, total = imports.list_imports(
        session,
        actor,
        workspace_id,
        state=state,
        batch_id=batch_id,
        page=page,
        page_size=page_size,
    )
    return s.ImportPage(
        items=imports.responses(session, rows), total=total, page=page, page_size=page_size
    )


@router.get("/reup/imports/{import_id}", response_model=s.ImportResponse)
def read_import(import_id: uuid.UUID, session: DbSession, actor: CurrentActor):
    return _imported(session, imports.get_import(session, actor, import_id))


@router.post("/reup/imports/{import_id}/complete", response_model=s.ImportResponse)
def complete_import(import_id: uuid.UUID, session: DbSession, identity: RequireEditor):
    actor_of(identity)
    row = imports.complete(session, identity, import_id)
    session.commit()
    return _imported(session, row)


@router.post("/reup/retry", response_model=s.RetryResult)
def retry_failed(
    body: s.RetryRequest, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    actor_of(identity)
    result = imports.retry(session, identity, body, settings=settings)
    session.commit()
    return result


@router.get(
    "/reup/categories",
    response_model=s.CategoryOptions,
    summary="Categories a source can be filed under",
)
def list_source_categories(session: DbSession, actor: CurrentActor, settings: SettingsDep):
    """The organization's active product categories, for the library and for the extension."""
    return s.CategoryOptions(
        categories=[
            s.CategoryChoice(id=c.id, name=c.name)
            for c in reup.category_choices(session, actor.organization_id)
        ],
        ai_available=reup.ai_available(settings),
    )


@router.get(
    "/reup/pages",
    response_model=s.PageOptions,
    summary="Pages a source can be sent to",
)
def list_source_pages(session: DbSession, actor: CurrentActor, settings: SettingsDep):
    """The organization's Pages by id and name, for the library and for the extension."""
    return s.PageOptions(
        pages=[
            s.PageChoice(id=page.id, name=page.display_name)
            for page in targets.page_choices(session, actor.organization_id)
        ],
        ai_available=reup.ai_available(settings),
    )


@router.get("/reup/sources", response_model=s.SourcePage, summary="Search the source library")
def list_sources(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    settings: SettingsDep,
    q: Search = None,
    platform: Annotated[str | None, Query(max_length=32)] = None,
    source_class: SourceClass | None = None,
    status_filter: Annotated[StudioProcessingStatus | None, Query(alias="status")] = None,
    unclassified: bool = False,
    batch: Annotated[str | None, Query(max_length=128)] = None,
    category_id: uuid.UUID | None = None,
    uncategorized: bool = False,
    target_account_id: uuid.UUID | None = None,
    untargeted: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Page = 1,
    page_size: PageSize = 48,
):
    items, total = reup.list_sources(
        session,
        actor,
        reup.SourceFilters(
            workspace_id=workspace_id,
            q=q,
            platform=platform,
            source_class=source_class,
            status=status_filter,
            unclassified=unclassified,
            batch=batch,
            category_id=category_id,
            uncategorized=uncategorized,
            target_account_id=target_account_id,
            untargeted=untargeted,
            date_from=date_from,
            date_to=date_to,
            page=page,
            page_size=page_size,
        ),
    )
    states = localize.states_of(session, [row.id for row in items])
    out = []
    for row in items:
        item = reup.source_response(row, prefix=_prefix(settings))
        item.localization_state = states.get(row.id)
        out.append(item)
    return s.SourcePage(
        items=out,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/reup/platforms", response_model=list[str])
def list_platforms(workspace_id: uuid.UUID, session: DbSession, actor: CurrentActor):
    return reup.platforms(session, actor, workspace_id)


@router.post("/reup/sources/classify", response_model=s.ClassifyResult)
def classify_sources(body: s.BulkClassify, session: DbSession, identity: RequireEditor):
    result = reup.classify_many(session, actor_of(identity), body, identity=identity)
    session.commit()
    return result


@router.post(
    "/reup/sources/target",
    response_model=s.TargetResult,
    summary="Send sources to a Page (or to none)",
)
def target_sources(body: s.BulkTarget, session: DbSession, identity: RequireEditor):
    changed = targets.set_many(
        session, actor_of(identity), body.ids, body.account_id, identity=identity
    )
    session.commit()
    return s.TargetResult(changed=changed)


@router.post(
    "/reup/sources/target/ai",
    response_model=s.TargetResult,
    summary="Ask AI to choose a Page for sources that have none",
)
def target_sources_by_ai(
    body: s.BulkTargetAi, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    asked = targets.ask_ai(session, actor_of(identity), body.ids, settings)
    session.commit()
    return s.TargetResult(changed=asked)


@router.get(
    "/videos/targets",
    response_model=s.VideoTargets,
    summary="The Page each of these finished videos is for",
)
def read_video_targets(
    session: DbSession,
    actor: CurrentActor,
    ids: Annotated[list[uuid.UUID], Query(min_length=1, max_length=200)],
):
    shown = targets.shown_targets(session, actor.organization_id, ids)
    return s.VideoTargets(
        items=[
            s.VideoTarget(
                media_asset_id=final_id,
                target=s.PageChoice(id=found.account_id, name=found.name),
                origin=found.origin,
            )
            for final_id, found in shown.items()
        ]
    )


@router.post(
    "/videos/target",
    response_model=s.TargetResult,
    summary="Send finished videos to a Page (or back to their source's)",
)
def target_videos(body: s.BulkTarget, session: DbSession, identity: RequireEditor):
    changed = targets.set_videos(
        session, identity.organization.id, body.ids, body.account_id, identity=identity
    )
    session.commit()
    return s.TargetResult(changed=changed)


@router.get("/reup/sources/{studio_asset_id}", response_model=s.SourceResponse)
def read_source(
    studio_asset_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep
):
    row = reup.get_source(session, actor, studio_asset_id)
    return reup.source_response(row, prefix=_prefix(settings))


@router.patch("/reup/sources/{studio_asset_id}", response_model=s.SourceResponse)
def update_source(
    studio_asset_id: uuid.UUID,
    body: s.SourceUpdate,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    row = reup.update_source(
        session,
        actor_of(identity),
        studio_asset_id,
        body,
        identity=identity,
        ai=reup.ai_available(settings),
    )
    session.commit()
    return reup.source_response(row, prefix=_prefix(settings))


@router.get("/reup/finals/{final_id}", response_model=s.FinalUsageResponse)
def read_final_usage(final_id: uuid.UUID, session: DbSession, actor: CurrentActor):
    return reup.final_usage(session, actor, final_id)


@router.put("/reup/finals/{final_id}/sources", response_model=s.FinalUsageResponse)
def set_final_sources(
    final_id: uuid.UUID, body: s.LineageUpdate, session: DbSession, identity: RequireEditor
):
    actor = actor_of(identity)
    reup.set_sources(session, actor, final_id, body, identity=identity)
    session.commit()
    return reup.final_usage(session, actor, final_id)


@router.post("/reup/finals/{final_id}/confirmation", response_model=s.FinalUsageResponse)
def confirm_final_usage(
    final_id: uuid.UUID, body: s.ConfirmationCreate, session: DbSession, identity: RequireEditor
):
    actor = actor_of(identity)
    reup.confirm(session, actor, final_id, body, identity=identity)
    session.commit()
    return reup.final_usage(session, actor, final_id)


# ----------------------------------------------------------------------- Reup projects (R0C)


@router.get("/reup/dashboard", response_model=s.ReupDashboard)
def reup_dashboard(workspace_id: uuid.UUID, session: DbSession, actor: CurrentActor):
    return projects.dashboard(session, actor, workspace_id)


@router.get("/reup/projects", response_model=list[s.ReupProject])
def list_reup_projects(
    workspace_id: uuid.UUID, session: DbSession, actor: CurrentActor, archived: bool = False
):
    return projects.list_projects(session, actor, workspace_id, archived=archived)


@router.post(
    "/reup/projects", response_model=s.ReupProjectDetail, status_code=status.HTTP_201_CREATED
)
def create_reup_project(
    body: s.ReupProjectCreate, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    actor = actor_of(identity)
    row = projects.create(session, actor, body, identity=identity)
    session.commit()
    return projects.detail(session, actor, row.id, prefix=_prefix(settings))


@router.get("/reup/projects/{project_id}", response_model=s.ReupProjectDetail)
def read_reup_project(
    project_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep
):
    return projects.detail(session, actor, project_id, prefix=_prefix(settings))


@router.patch("/reup/projects/{project_id}", response_model=s.ReupProjectDetail)
def update_reup_project(
    project_id: uuid.UUID,
    body: s.ReupProjectUpdate,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    actor = actor_of(identity)
    projects.update(session, actor, project_id, body, identity=identity)
    session.commit()
    return projects.detail(session, actor, project_id, prefix=_prefix(settings))


@router.post("/reup/projects/{project_id}/sources", response_model=s.ReupProjectDetail)
def change_reup_project_sources(
    project_id: uuid.UUID,
    body: s.ProjectSourcesChange,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    actor = actor_of(identity)
    projects.change_sources(session, actor, project_id, body, identity=identity)
    session.commit()
    return projects.detail(session, actor, project_id, prefix=_prefix(settings))


@router.post(
    "/reup/projects/{project_id}/finals",
    response_model=s.ProjectUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_reup_project_final(
    project_id: uuid.UUID,
    body: s.ProjectFinalCreate,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    """Starts an ordinary final upload; the bytes go to `/media/uploads/{id}/chunk`."""
    upload = projects.create_final_upload(session, identity, project_id, body, settings=settings)
    session.commit()
    return s.ProjectUploadResponse(
        id=upload.id,
        status=upload.status,
        chunk_bytes=upload.chunk_bytes,
        committed_offset=upload.committed_offset,
        expected_size=upload.expected_size,
    )


# ------------------------------------------------------------------------ Douyin links (R1)


def douyin_resolver() -> douyin.Resolver:
    return douyin.Resolver()


@router.post("/reup/douyin/check", response_model=list[s.DouyinLink])
def check_douyin_links(
    body: s.DouyinCheck,
    session: DbSession,
    identity: RequireEditor,
    resolver: Annotated[douyin.Resolver, Depends(douyin_resolver)],
):
    """Which pasted links name Douyin videos this workspace does not have. Downloads nothing."""
    links = douyin.check(session, actor_of(identity), body.workspace_id, body.text, resolver)
    return [
        s.DouyinLink(
            text=x.text[:500], state=x.state, video_id=x.video_id, url=x.url, message=x.message
        )
        for x in links
    ]


# ------------------------------------------------------------------------------ edits (S1.1)


def _edit_error(exc: recipes.RecipeError) -> service.StudioError:
    return service.StudioError(exc.message, details={"code": exc.code, "problems": exc.problems})


@router.post("/edits", response_model=s.EditResponse, summary="Ask for a render")
def create_edit(
    body: s.EditCreate,
    response: Response,
    session: DbSession,
    identity: RequireEditor,
    settings: SettingsDep,
):
    """The same source, recipe and subtitles (or the same `request_key`) return the edit that
    already exists, with 200 instead of 201."""
    actor = actor_of(identity)
    source = reup.get_source(session, actor, body.source_id)
    try:
        recipe = recipes.load_recipe(body.recipe)
        track = recipes.load_track(body.subtitles) if body.subtitles is not None else None
        edit, created = edits.request(
            session,
            settings,
            source,
            recipe,
            track,
            request_key=body.request_key,
            user_id=identity.user_id,
        )
    except recipes.RecipeError as exc:
        raise _edit_error(exc) from exc
    if created:
        _audit(session, identity, "edit_requested", "studio_edit", edit, source_id=source.id)
    session.commit()
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return edits.response(edit)


@router.get("/edits", response_model=list[s.EditResponse])
def list_edits(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    source_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    rows = edits.list_edits(session, actor, workspace_id, source_id=source_id, limit=limit)
    return [edits.response(row) for row in rows]


@router.get("/edits/{edit_id}", response_model=s.EditResponse)
def read_edit(edit_id: uuid.UUID, session: DbSession, actor: CurrentActor):
    return edits.response(edits.get_edit(session, actor, edit_id))


@router.post("/edits/{edit_id}/cancel", response_model=s.EditResponse)
def cancel_edit(edit_id: uuid.UUID, session: DbSession, identity: RequireEditor):
    edit = edits.cancel(session, edits.get_edit(session, actor_of(identity), edit_id))
    _audit(session, identity, "edit_cancelled", "studio_edit", edit)
    session.commit()
    return edits.response(edit)


@router.post("/edits/{edit_id}/retry", response_model=s.EditResponse)
def retry_edit(edit_id: uuid.UUID, session: DbSession, identity: RequireEditor):
    edit = edits.retry(session, edits.get_edit(session, actor_of(identity), edit_id))
    _audit(session, identity, "edit_retried", "studio_edit", edit)
    session.commit()
    return edits.response(edit)


@router.post(
    "/edits/{edit_id}/render",
    response_model=s.EditResponse,
    summary="Register a rendered file (workers)",
)
def register_render(
    edit_id: uuid.UUID,
    body: s.RenderRegistration,
    session: DbSession,
    identity: RenderRegistrar,
    settings: SettingsDep,
    registry: MediaRegistry,
):
    """For a Studio worker's integration key (`studio:register`) or an admin. The server reads
    and checks the file itself; the caller only says which file it means."""
    try:
        edit = edits.register_render(
            session,
            settings,
            registry,
            edit_id,
            organization_id=identity.organization.id,
            relative_path=body.relative_path,
            digest=body.sha256,
            worker_id=body.worker_id,
            attempt=body.attempt,
        )
    except edits.RegistrationRefused as exc:
        session.rollback()
        if exc.code == "edit_not_found":
            raise NotFoundError(exc.message) from exc
        raise service.StudioConflictError(exc.message, details={"code": exc.code}) from exc
    _audit(session, identity, "edit_registered", "studio_edit", edit, final_id=edit.final_asset_id)
    session.commit()
    return edits.response(edit)


# ------------------------------------------------------------------- localization (S1.2)


@router.get("/localizations", response_model=list[s.LocalizationResponse])
def list_localizations(
    workspace_id: uuid.UUID,
    session: DbSession,
    actor: CurrentActor,
    settings: SettingsDep,
    attention_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
):
    rows = localize.list_rows(
        session, actor, workspace_id, attention_only=attention_only, limit=limit
    )
    return [localize.response(session, settings, row) for row in rows]


@router.post("/localizations", response_model=list[s.LocalizationResponse])
def request_localizations(
    body: s.LocalizationCreate, session: DbSession, identity: RequireAdmin, settings: SettingsDep
):
    """For sources already in the library: turning the switch on never does this by itself
    (ADR 0021). Sources that are not eligible are refused, none is asked for twice."""
    actor = actor_of(identity)
    rows = []
    for source_id in body.source_ids:
        source = reup.get_source(session, actor, source_id)
        if not localize.eligible(session, source):
            raise service.StudioError(
                "This source cannot be localized", details={"source_id": str(source_id)}
            )
        row, created = localize.request(
            session,
            settings,
            source,
            mode=body.mode,
            speed=body.speed,
            any_cost=body.any_cost,
            user_id=identity.user_id,
        )
        if created:
            _audit(session, identity, "localization_requested", "studio_localization", row)
        rows.append(row)
    session.commit()
    return [localize.response(session, settings, row) for row in rows]


@router.get("/localizations/{localization_id}", response_model=s.LocalizationResponse)
def read_localization(
    localization_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep
):
    row = localize.get_row(session, actor, localization_id)
    return localize.response(session, settings, row, calls=True)


@router.post("/localizations/{localization_id}/cancel", response_model=s.LocalizationResponse)
def cancel_localization(
    localization_id: uuid.UUID, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    row = localize.cancel(session, localize.get_row(session, actor_of(identity), localization_id))
    _audit(session, identity, "localization_cancelled", "studio_localization", row)
    session.commit()
    return localize.response(session, settings, row)


@router.post("/localizations/{localization_id}/rework", response_model=s.LocalizationResponse)
def rework_localization(
    localization_id: uuid.UUID,
    body: s.LocalizationRework,
    session: DbSession,
    identity: RequireAdmin,
    settings: SettingsDep,
):
    """Make a finished Vietnamese version again with the mode and speed given. A new final
    awaits review; the earlier ones are left as they are."""
    row = localize.get_row(session, actor_of(identity), localization_id)
    try:
        row = localize.rework(
            session,
            row,
            mode=body.mode,
            speed=body.speed,
            any_cost=body.any_cost,
            settings=settings,
            user_id=identity.user_id,
        )
    except ValueError as exc:
        raise service.StudioConflictError(str(exc), details={"code": "not_finished"}) from exc
    _audit(session, identity, "localization_reworked", "studio_localization", row)
    session.commit()
    return localize.response(session, settings, row)


# ---------------------------------------------------------------- cuts (C1, ADR 0027)


def _cut(action):
    """Run a change to a cut plan; what it refuses becomes a 409 that says why."""
    try:
        return action()
    except cut_plans.CutRefused as exc:
        raise service.StudioConflictError(str(exc), details={"code": exc.code}) from exc


@router.post("/localizations/{localization_id}/cut", response_model=s.CutPlanResponse)
def ask_cut(
    localization_id: uuid.UUID,
    session: DbSession,
    identity: RequireAdmin,
    settings: SettingsDep,
    body: s.CutAsk | None = None,
):
    """Ask for a finished long version to be cut into parts. The writer proposes them
    within a minute or two; nothing is rendered until they are confirmed, unless
    `auto` is set."""
    row = localize.get_row(session, actor_of(identity), localization_id)
    auto, again = bool(body and body.auto), bool(body and body.again)
    plan = _cut(
        lambda: cut_plans.ask(session, row, auto=auto, user_id=identity.user_id, again=again)
    )
    _audit(session, identity, "cut_asked", "studio_cut_plan", plan, auto=auto, again=again)
    session.commit()
    return cut_plans.response(session, settings, plan)


@router.get("/cuts/{plan_id}", response_model=s.CutPlanResponse)
def read_cut(plan_id: uuid.UUID, session: DbSession, actor: CurrentActor, settings: SettingsDep):
    plan = cut_plans.get_plan(session, actor, plan_id)
    out = cut_plans.response(session, settings, plan)
    session.commit()  # a cut whose parts are all rendered is closed when it is read
    return out


@router.put("/cuts/{plan_id}/parts", response_model=s.CutPlanResponse)
def change_cut(
    plan_id: uuid.UUID,
    body: s.CutChange,
    session: DbSession,
    identity: RequireAdmin,
    settings: SettingsDep,
):
    """Join, split or move: the parts as the lines they begin at. Before confirming."""
    plan = cut_plans.get_plan(session, actor_of(identity), plan_id)
    starts = [part.first_line for part in body.parts]
    titles = {part.first_line: part.title for part in body.parts}
    plan = _cut(lambda: cut_plans.change(session, plan, starts, titles))
    _audit(session, identity, "cut_changed", "studio_cut_plan", plan, parts=len(plan.parts))
    session.commit()
    return cut_plans.response(session, settings, plan)


@router.post("/cuts/{plan_id}/confirm", response_model=s.CutPlanResponse)
def confirm_cut(
    plan_id: uuid.UUID, session: DbSession, identity: RequireAdmin, settings: SettingsDep
):
    """Cut it as shown: one render for each part."""
    plan = cut_plans.get_plan(session, actor_of(identity), plan_id)
    try:
        plan = _cut(lambda: cut_plans.confirm(session, settings, plan, identity.user_id))
    except recipes.RecipeError as exc:
        raise service.StudioConflictError(str(exc), details={"code": exc.code}) from exc
    _audit(session, identity, "cut_confirmed", "studio_cut_plan", plan, parts=len(plan.parts))
    session.commit()
    return cut_plans.response(session, settings, plan)


@router.post("/cuts/{plan_id}/cancel", response_model=s.CutPlanResponse)
def cancel_cut(
    plan_id: uuid.UUID, session: DbSession, identity: RequireAdmin, settings: SettingsDep
):
    plan = cut_plans.cancel(session, cut_plans.get_plan(session, actor_of(identity), plan_id))
    _audit(session, identity, "cut_cancelled", "studio_cut_plan", plan)
    session.commit()
    return cut_plans.response(session, settings, plan)


@router.post("/cuts/{plan_id}/retry", response_model=s.CutPlanResponse)
def retry_cut(
    plan_id: uuid.UUID, session: DbSession, identity: RequireAdmin, settings: SettingsDep
):
    """Render again the parts that failed."""
    plan = cut_plans.get_plan(session, actor_of(identity), plan_id)
    plan = _cut(lambda: cut_plans.retry(session, plan))
    _audit(session, identity, "cut_retried", "studio_cut_plan", plan)
    session.commit()
    return cut_plans.response(session, settings, plan)


@router.get("/costs", response_model=s.CostSummary, summary="What Vietnamese versions cost")
def read_costs(session: DbSession, identity: RequireAdmin, settings: SettingsDep):
    """Today, this month and day by day, from the record of each paid request."""
    return costs.summary(session, identity.organization, settings)


@router.post(
    "/localizations/{localization_id}/approve-unspoken", response_model=s.LocalizationResponse
)
def approve_localization_unspoken(
    localization_id: uuid.UUID, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    """Agree that the lines a video asked about are left unspoken, and queue it again."""
    row = localize.get_row(session, actor_of(identity), localization_id)
    asked = [line["number"] for line in localize.lines_question(row)]
    try:
        row = localize.approve_unspoken(session, row)
    except localize.ApprovalRefused as exc:
        raise service.StudioConflictError(str(exc), details={"code": exc.code}) from exc
    _audit(
        session, identity, "localization_unspoken_approved", "studio_localization", row, lines=asked
    )
    session.commit()
    return localize.response(session, settings, row)


@router.post("/localizations/{localization_id}/approve-cost", response_model=s.LocalizationResponse)
def approve_localization_cost(
    localization_id: uuid.UUID,
    session: DbSession,
    identity: RequireAdmin,
    settings: SettingsDep,
    body: s.LocalizationCostApproval | None = None,
):
    """Allow a video that stopped to ask to cost what was estimated, and queue it again."""
    row = localize.get_row(session, actor_of(identity), localization_id)
    try:
        any_cost = bool(body and body.any_cost)
        row = localize.approve_cost(session, settings, row, identity.user_id, any_cost=any_cost)
    except localize.ApprovalRefused as exc:
        raise service.StudioConflictError(str(exc), details={"code": exc.code}) from exc
    _audit(
        session,
        identity,
        "localization_cost_approved",
        "studio_localization",
        row,
        estimate_micro_usd=localize.estimate_of(row),
        approved_micro_usd=row.cost_approved_micro_usd,
        any_cost=any_cost,
    )
    session.commit()
    return localize.response(session, settings, row)


@router.post("/localizations/{localization_id}/retry", response_model=s.LocalizationResponse)
def retry_localization(
    localization_id: uuid.UUID, session: DbSession, identity: RequireEditor, settings: SettingsDep
):
    row = localize.retry(session, localize.get_row(session, actor_of(identity), localization_id))
    _audit(session, identity, "localization_retried", "studio_localization", row)
    session.commit()
    return localize.response(session, settings, row)


def get_script_writer(settings: SettingsDep) -> providers.ScriptWriter:
    """The server's own script writer. A dependency, so tests put a stand-in here."""
    try:
        return providers.ClaudeScriptWriter(settings)
    except providers.ProviderError as exc:
        raise service.StudioConflictError(exc.message, details={"code": exc.code}) from exc


@router.post(
    "/localizations/{localization_id}/script",
    response_model=s.ScriptAnswer,
    summary="Write a localization's script (workers)",
)
def write_localization_script(
    localization_id: uuid.UUID,
    body: s.ScriptAsk,
    session: DbSession,
    identity: RenderRegistrar,
    writer: Annotated[providers.ScriptWriter, Depends(get_script_writer)],
):
    """For a Studio worker's integration key (`studio:register`): the Anthropic key stays on
    the server, and is used only for a localization that worker is running."""
    import base64
    import binascii

    try:
        frames = tuple(base64.b64decode(frame, validate=True) for frame in body.frames_jpeg)
    except (binascii.Error, ValueError) as exc:
        raise service.StudioError("frames are not base64") from exc
    ask = providers.ScriptRequest(
        phrases=tuple(providers.Phrase(a, b, text) for a, b, text in body.phrases),
        budgets=tuple(body.budgets),
        title=body.title,
        description=body.description,
        hashtags=tuple(body.hashtags),
        frames_jpeg=frames,
        shorten=tuple(body.shorten),
        previous=tuple(body.previous),
        job=(str(localization_id), body.worker_id, body.attempt),
    )
    try:
        script = localize.write_script_for(
            session, localization_id, identity.organization.id, ask, writer
        )
    except localize.ScriptRefused as exc:
        if exc.code == "localization_not_found":
            raise NotFoundError(exc.message) from exc
        raise service.StudioConflictError(
            exc.message, details={"code": exc.code, "retry": exc.retry}
        ) from exc
    session.commit()
    return script.to_json()


@router.post(
    "/localizations/{localization_id}/look",
    response_model=s.LookAnswer,
    summary="Find text burned into a localization's source (workers)",
)
def look_at_localization(
    localization_id: uuid.UUID,
    body: s.LookAsk,
    session: DbSession,
    identity: RenderRegistrar,
    writer: Annotated[providers.ScriptWriter, Depends(get_script_writer)],
):
    """As the script route: the server's key, for a localization that worker is running."""
    import base64
    import binascii

    try:
        frames = tuple(base64.b64decode(frame, validate=True) for frame in body.frames_jpeg)
    except (binascii.Error, ValueError) as exc:
        raise service.StudioError("frames are not base64") from exc
    ask = providers.LookRequest(
        tuple(screen_text.Place.from_json(place.model_dump()) for place in body.places),
        frames,
        job=(str(localization_id), body.worker_id, body.attempt),
    )
    try:
        look = localize.look_for(session, localization_id, identity.organization.id, ask, writer)
    except localize.ScriptRefused as exc:
        if exc.code == "localization_not_found":
            raise NotFoundError(exc.message) from exc
        raise service.StudioConflictError(
            exc.message, details={"code": exc.code, "retry": exc.retry}
        ) from exc
    session.commit()
    return look.to_json()
