"""Identity tables: organizations, users, memberships, sessions, audit, integration keys."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from affilio.core.enums import AuditActorKind, MembershipRole, UserStatus, WorkspaceType
from affilio.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin
from affilio.db.types import str_enum

if TYPE_CHECKING:
    from affilio.modules.accounts.models import SocialAccount


class Organization(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Tenant boundary. Every business record is scoped to exactly one organization."""

    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("daily_plan_hour BETWEEN 0 AND 23", name="daily_plan_hour_range"),
        CheckConstraint("plan_horizon_days BETWEEN 1 AND 14", name="plan_horizon_days_range"),
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    # IANA zone used to display schedules; storage is always UTC.
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Ho_Chi_Minh", server_default=text("'UTC'")
    )
    # Automation switches (R1.7), changed by admins in Settings. Each is ANDed with the server
    # cap in the environment (META_LIVE_PUBLISHING_ENABLED, META_COMMENT_AUTOMATION_ENABLED),
    # which stays the emergency off. All start off.
    live_publishing_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    comment_automation_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    daily_plan_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    daily_plan_hour: Mapped[int] = mapped_column(
        Integer, nullable=False, default=6, server_default=text("6")
    )
    # R1.11: how many days each plan covers, and whether Claude writes the captions.
    plan_horizon_days: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    ai_captions_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # S1.2: a Reup source is localized into Vietnamese as soon as its import completes
    # (ADR 0021). Capped by STUDIO_AUTO_LOCALIZATION_ENABLED on the server.
    auto_localization_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    # ADR 0026: a video localized by itself is not stopped to ask about its cost. The
    # server's stop (STUDIO_LOCALIZATION_STOP_COST_MICRO_USD) still holds.
    auto_localization_any_cost: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )
    social_accounts: Mapped[list[SocialAccount]] = relationship(
        back_populates="organization", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Organization slug={self.slug!r}>"


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A production scope inside one organization (Studio F0): the shop itself or one client.

    Not a tenant: sign-in, roles and billing stay with the organization. A client workspace is
    closed to staff who were not granted it, and its footage is hidden from the ordinary media
    library. `source_prefix` is the folder under the originals root that belongs to it.
    """

    __tablename__ = "workspaces"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        UniqueConstraint("organization_id", "source_prefix"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[WorkspaceType] = mapped_column(
        str_enum(WorkspaceType, "workspace_type"), nullable=False
    )
    source_prefix: Mapped[str | None] = mapped_column(String(512), nullable=True)
    brand_kit: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class WorkspaceMember(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Staff granted a client workspace (admins always have access)."""

    __tablename__ = "workspace_members"
    __table_args__ = (UniqueConstraint("workspace_id", "user_id"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A person who can sign in. Users may belong to many organizations."""

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    # argon2id hash (affilio.core.security). NULL = cannot sign in (invited, not yet set).
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    display_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[UserStatus] = mapped_column(
        str_enum(UserStatus, "user_status"), nullable=False, default=UserStatus.ACTIVE
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    memberships: Mapped[list[OrganizationMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    sessions: Mapped[list[UserSession]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<User email={self.email!r}>"


class OrganizationMembership(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Links a user to an organization with a role. RBAC checks will read this table."""

    __tablename__ = "organization_memberships"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id"),
        Index("ix_organization_memberships_user_id", "user_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[MembershipRole] = mapped_column(
        str_enum(MembershipRole, "membership_role"), nullable=False
    )

    organization: Mapped[Organization] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class UserSession(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Server-side session. Only the SHA-256 of the cookie token is stored."""

    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_user_id_expires_at", "user_id", "expires_at"),)

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)

    user: Mapped[User] = relationship(back_populates="sessions")


class AuditEvent(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Who did what, to which entity, under which request. Append-only."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_organization_id_created_at", "organization_id", "created_at"),
        Index("ix_audit_events_entity", "entity_type", "entity_id"),
    )

    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=True
    )
    actor_kind: Mapped[AuditActorKind] = mapped_column(
        str_enum(AuditActorKind, "audit_actor_kind"), nullable=False
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_label: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)


class IntegrationApiKey(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Scoped machine credential for one external integration (ADR 0013).

    Only the SHA-256 of the key is stored; `prefix` (the first characters of the plaintext)
    exists so an operator can tell keys apart and revoke the right one. The key is bound to
    exactly one organization and carries an explicit list of scopes (`products:ingest`).
    Revocation is a timestamp, never a delete, so audit history keeps pointing at the row;
    rotation creates a new row that references the one it replaced.
    """

    __tablename__ = "integration_api_keys"
    __table_args__ = (
        Index(
            "ix_integration_api_keys_organization_id_created_at", "organization_id", "created_at"
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    scopes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rotated_from_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("integration_api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )

    organization: Mapped[Organization] = relationship()

    def is_active(self, now: datetime) -> bool:
        return self.revoked_at is None and (self.expires_at is None or self.expires_at > now)

    def __repr__(self) -> str:  # never includes the hash
        return f"<IntegrationApiKey name={self.name!r} prefix={self.prefix!r}>"
