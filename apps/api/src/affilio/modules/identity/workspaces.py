"""Studio workspaces (F0): who may enter one, and which footage belongs to it.

Access rule, enforced here and nowhere else:
- owners and admins enter every workspace of their organization;
- other members enter internal workspaces, and a client workspace only when granted;
- anything else answers "not found", so a workspace's existence is not disclosed.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import PurePosixPath

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from affilio.core.enums import MembershipRole, WorkspaceType
from affilio.core.errors import AppError, NotFoundError
from affilio.modules.identity.models import OrganizationMembership, Workspace, WorkspaceMember
from affilio.modules.identity.service import role_at_least


class WorkspaceConflictError(AppError):
    status_code = 409
    code = "workspace_conflict"


class WorkspaceInvalidError(AppError):
    status_code = 422
    code = "workspace_invalid"


@dataclass(frozen=True, slots=True)
class Actor:
    """The signed-in person, as the workspace rules see them."""

    organization_id: uuid.UUID
    user_id: uuid.UUID | None
    role: MembershipRole

    @property
    def is_admin(self) -> bool:
        return role_at_least(self.role, MembershipRole.ADMIN)


def accessible(actor: Actor):
    """Select of the workspaces the actor may enter."""
    stmt = select(Workspace).where(Workspace.organization_id == actor.organization_id)
    if actor.is_admin:
        return stmt
    granted = select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == actor.user_id)
    return stmt.where(or_(Workspace.type == WorkspaceType.INTERNAL, Workspace.id.in_(granted)))


def list_workspaces(session: Session, actor: Actor) -> list[Workspace]:
    return list(session.scalars(accessible(actor).order_by(Workspace.type, Workspace.name)))


def get_workspace(session: Session, actor: Actor, workspace_id: uuid.UUID) -> Workspace:
    workspace = session.scalar(accessible(actor).where(Workspace.id == workspace_id))
    if workspace is None:
        raise NotFoundError("Workspace not found")
    return workspace


def normalize_prefix(value: str | None) -> str | None:
    """A folder under the originals root, without leading or trailing slashes."""
    value = (value or "").strip().strip("/")
    if not value:
        return None
    parts = PurePosixPath(value).parts
    if "\\" in value or "\x00" in value or any(p in {"..", "."} for p in parts):
        raise WorkspaceInvalidError("The footage folder is not a valid relative path")
    return PurePosixPath(*parts).as_posix()


def under_prefix(relative_path: str, prefix: str) -> bool:
    return relative_path.startswith(f"{prefix}/")


def _check_prefix(
    session: Session, organization_id: uuid.UUID, prefix: str | None, exclude: uuid.UUID | None
) -> None:
    if prefix is None:
        return
    for other in session.scalars(
        select(Workspace).where(
            Workspace.organization_id == organization_id, Workspace.source_prefix.is_not(None)
        )
    ):
        if other.id == exclude:
            continue
        theirs = other.source_prefix or ""
        if prefix == theirs or under_prefix(prefix, theirs) or under_prefix(theirs, prefix):
            raise WorkspaceConflictError("Another workspace already owns this footage folder")


def create_workspace(
    session: Session,
    organization_id: uuid.UUID,
    *,
    name: str,
    type: WorkspaceType,
    source_prefix: str | None,
    brand_kit: dict,
) -> Workspace:
    name = name.strip()
    exists = session.scalar(
        select(Workspace.id).where(
            Workspace.organization_id == organization_id, Workspace.name == name
        )
    )
    if exists is not None:
        raise WorkspaceConflictError("A workspace with this name already exists")
    prefix = normalize_prefix(source_prefix)
    if type == WorkspaceType.CLIENT and prefix is None:
        # Without its own folder a scan would first list the client's files for everyone.
        raise WorkspaceInvalidError("A client workspace needs its own footage folder")
    _check_prefix(session, organization_id, prefix, None)
    workspace = Workspace(
        organization_id=organization_id,
        name=name,
        type=type,
        source_prefix=prefix,
        brand_kit=brand_kit,
    )
    session.add(workspace)
    session.flush()
    return workspace


def set_members(
    session: Session, workspace: Workspace, user_ids: list[uuid.UUID]
) -> list[uuid.UUID]:
    wanted = set(user_ids)
    valid = set(
        session.scalars(
            select(OrganizationMembership.user_id).where(
                OrganizationMembership.organization_id == workspace.organization_id,
                OrganizationMembership.user_id.in_(wanted),
            )
        )
    )
    if valid != wanted:
        raise WorkspaceInvalidError("Only members of the organization can be granted a workspace")
    for row in session.scalars(
        select(WorkspaceMember).where(WorkspaceMember.workspace_id == workspace.id)
    ):
        if row.user_id not in wanted:
            session.delete(row)
        wanted.discard(row.user_id)
    for user_id in wanted:
        session.add(WorkspaceMember(workspace_id=workspace.id, user_id=user_id))
    session.flush()
    return sorted(valid, key=str)


def member_ids(session: Session, workspace: Workspace) -> list[uuid.UUID]:
    return list(
        session.scalars(
            select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace.id)
        )
    )


def workspace_for_path(
    session: Session, organization_id: uuid.UUID, relative_path: str
) -> Workspace | None:
    """The workspace whose footage folder holds this path (folders never overlap)."""
    for workspace in session.scalars(
        select(Workspace).where(
            Workspace.organization_id == organization_id, Workspace.source_prefix.is_not(None)
        )
    ):
        if under_prefix(relative_path, workspace.source_prefix or ""):
            return workspace
    return None


def client_workspace_ids():
    """Subquery: ids of client workspaces (their footage never shows outside Studio)."""
    return select(Workspace.id).where(Workspace.type == WorkspaceType.CLIENT)


def get_in_organization(
    session: Session, organization_id: uuid.UUID, workspace_id: uuid.UUID
) -> Workspace | None:
    return session.scalar(
        select(Workspace).where(
            Workspace.organization_id == organization_id, Workspace.id == workspace_id
        )
    )


def accessible_ids(actor: Actor):
    """The same as a subquery of ids, for scoping other queries."""
    return accessible(actor).with_only_columns(Workspace.id)
