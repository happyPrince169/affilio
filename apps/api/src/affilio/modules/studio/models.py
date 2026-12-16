"""Studio tables (F0). The file itself stays a `media_assets` / `media_file_variants` row
owned by the media module; `studio_assets` is its one-to-one production extension.

Every table carries `organization_id`; everything below a workspace also carries
`workspace_id`, so each query can be scoped without a join. Frames are frames of the CFR
working copy, `out_frame` is exclusive; source frames come from the stored frame map.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from affilio.core.enums import (
    CategoryAiState,
    CategoryOrigin,
    ClassificationOrigin,
    StudioArtifactKind,
    StudioCutState,
    StudioEditOrigin,
    StudioEditStage,
    StudioEditStatus,
    StudioIdentification,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioLocalizationStage,
    StudioLocalizationState,
    StudioMediaType,
    StudioProcessingStatus,
    StudioProductionMode,
    StudioProjectKind,
    StudioProjectStatus,
    StudioProviderCallStatus,
    StudioProxyState,
    StudioRightsSubject,
    StudioShotOrigin,
    StudioSourceType,
    StudioTrackKind,
)
from affilio.db.base import Base, CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin
from affilio.db.types import str_enum
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.media.models import MediaAsset
from affilio.modules.products.models import Product
from affilio.modules.taxonomy import service as taxonomy_service
from affilio.modules.taxonomy.models import ContentCategory

EMPTY_OBJECT = text("'{}'::jsonb")
EMPTY_LIST = text("'[]'::jsonb")


def _fk(target: str, *, ondelete: str | None = None, nullable: bool = False, **kwargs: Any):
    return mapped_column(
        UUID(as_uuid=True), ForeignKey(target, ondelete=ondelete), nullable=nullable, **kwargs
    )


class WorkspaceScoped(UUIDPrimaryKeyMixin, TimestampMixin):
    @declared_attr
    def organization_id(cls) -> Mapped[uuid.UUID]:  # noqa: N805 - declared_attr
        return _fk("organizations.id", ondelete="CASCADE")

    @declared_attr
    def workspace_id(cls) -> Mapped[uuid.UUID]:  # noqa: N805 - declared_attr
        return _fk("workspaces.id", index=True)


class StudioProject(WorkspaceScoped, Base):
    __tablename__ = "studio_projects"
    __table_args__ = (UniqueConstraint("workspace_id", "name"),)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    production_mode: Mapped[StudioProductionMode] = mapped_column(
        str_enum(StudioProductionMode, "production_mode"), nullable=False
    )
    status: Mapped[StudioProjectStatus] = mapped_column(
        str_enum(StudioProjectStatus, "project_status"),
        nullable=False,
        default=StudioProjectStatus.ACTIVE,
    )
    kind: Mapped[StudioProjectKind] = mapped_column(
        str_enum(StudioProjectKind, "project_kind"),
        nullable=False,
        default=StudioProjectKind.STUDIO,
        server_default=StudioProjectKind.STUDIO.value,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class StudioProjectSource(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A source a Reup project works with. A working list: what a final was made of is its
    lineage (`media_final_sources`), recorded when the final is uploaded."""

    __tablename__ = "studio_project_sources"
    __table_args__ = (UniqueConstraint("project_id", "media_asset_id"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id", index=True)
    project_id: Mapped[uuid.UUID] = _fk("studio_projects.id")
    media_asset_id: Mapped[uuid.UUID] = _fk("media_assets.id", index=True)
    added_by_user_id: Mapped[uuid.UUID | None] = _fk("users.id", ondelete="SET NULL", nullable=True)


class StudioProjectUpload(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A final uploaded from a Reup project. The upload itself is an ordinary editor upload."""

    __tablename__ = "studio_project_uploads"
    __table_args__ = (UniqueConstraint("upload_id"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    project_id: Mapped[uuid.UUID] = _fk("studio_projects.id", index=True)
    upload_id: Mapped[uuid.UUID] = _fk("media_uploads.id", ondelete="CASCADE")


class StudioShoot(WorkspaceScoped, Base):
    __tablename__ = "studio_shoots"

    project_id: Mapped[uuid.UUID] = _fk("studio_projects.id", index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    shoot_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    looks: Mapped[list[StudioLook]] = relationship(order_by="StudioLook.created_at")


class StudioLook(WorkspaceScoped, Base):
    """An outfit or set-up of a shoot. Optional everywhere; may hold several products."""

    __tablename__ = "studio_looks"

    shoot_id: Mapped[uuid.UUID] = _fk("studio_shoots.id", index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    items: Mapped[list[StudioLookProduct]] = relationship(
        cascade="all, delete-orphan", order_by="StudioLookProduct.position"
    )


class StudioLookProduct(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One SKU of a look: a registry product and/or the SKU written by the operator."""

    __tablename__ = "studio_look_products"
    __table_args__ = (
        UniqueConstraint("look_id", "position"),
        CheckConstraint("product_id IS NOT NULL OR sku_label IS NOT NULL", name="has_reference"),
    )

    look_id: Mapped[uuid.UUID] = _fk("studio_looks.id", ondelete="CASCADE")
    product_id: Mapped[uuid.UUID | None] = _fk(
        "products.id", ondelete="CASCADE", nullable=True, index=True
    )
    sku_label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    product: Mapped[Product | None] = relationship()


class StudioAsset(WorkspaceScoped, Base):
    """Studio's view of one media asset. `workspace_id` always equals the asset's own."""

    __tablename__ = "studio_assets"
    __table_args__ = (
        UniqueConstraint("media_asset_id"),
        # Reup sources (source_platform is set): one per video and per content in a workspace.
        Index(
            "uq_studio_assets_source_video",
            "workspace_id",
            "source_platform",
            "source_video_id",
            unique=True,
            postgresql_where=text("source_platform IS NOT NULL AND source_video_id IS NOT NULL"),
        ),
        Index(
            "uq_studio_assets_source_content",
            "workspace_id",
            "content_hash",
            unique=True,
            postgresql_where=text("source_platform IS NOT NULL AND content_hash IS NOT NULL"),
        ),
        Index("ix_studio_assets_workspace_status", "workspace_id", "processing_status"),
        Index("ix_studio_assets_workspace_created", "workspace_id", "created_at"),
    )

    media_asset_id: Mapped[uuid.UUID] = _fk("media_assets.id")
    project_id: Mapped[uuid.UUID | None] = _fk("studio_projects.id", nullable=True, index=True)
    shoot_id: Mapped[uuid.UUID | None] = _fk("studio_shoots.id", nullable=True, index=True)
    source_type: Mapped[StudioSourceType] = mapped_column(
        str_enum(StudioSourceType, "source_type"), nullable=False
    )
    media_type: Mapped[StudioMediaType] = mapped_column(
        str_enum(StudioMediaType, "media_type"), nullable=False
    )
    # AI/imported media only: tool, model, prompt, parameters, disclosure. Optional.
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # A reminder date only. Nothing in AFFILIO deletes footage because of it.
    retention_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    processing_status: Mapped[StudioProcessingStatus] = mapped_column(
        str_enum(StudioProcessingStatus, "processing_status"),
        nullable=False,
        default=StudioProcessingStatus.QUEUED,
    )
    processing_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    identification: Mapped[StudioIdentification] = mapped_column(
        str_enum(StudioIdentification, "identification"),
        nullable=False,
        default=StudioIdentification.UNIDENTIFIED,
    )
    review_notes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recorded_at_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # SHA-256 of the whole source, read before processing.
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    analysis: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    # Loaded only when used: lists never read it (a long VFR clip's map is large).
    frame_map: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, deferred=True)
    fps_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fps_den: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frame_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    proxy_state: Mapped[StudioProxyState] = mapped_column(
        str_enum(StudioProxyState, "proxy_state"),
        nullable=False,
        default=StudioProxyState.UNKNOWN,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Reup: where an external source came from. All NULL for footage and other imports.
    source_platform: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_video_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    creator_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    creator_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    acquired_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    import_batch: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    classified_by_user_id: Mapped[uuid.UUID | None] = _fk("users.id", nullable=True)
    classification_origin: Mapped[ClassificationOrigin | None] = mapped_column(
        str_enum(ClassificationOrigin, "classification_origin"), nullable=True
    )
    # Reup (R1D): the product category a source is filed under, who chose it, and what the
    # platform's page said about the video when it was imported (never refreshed).
    category_id: Mapped[uuid.UUID | None] = _fk("content_categories.id", nullable=True, index=True)
    category_origin: Mapped[CategoryOrigin | None] = mapped_column(
        str_enum(CategoryOrigin, "category_origin"), nullable=True
    )
    category_ai_state: Mapped[CategoryAiState | None] = mapped_column(
        str_enum(CategoryAiState, "category_ai_state"), nullable=True
    )
    source_details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Reup (R1E, ADR 0030): the Page this source is for, who said so, and whether AI was
    # asked. Every final made from the source inherits it by lineage.
    target_account_id: Mapped[uuid.UUID | None] = _fk(
        "social_accounts.id", ondelete="SET NULL", nullable=True, index=True
    )
    target_origin: Mapped[CategoryOrigin | None] = mapped_column(
        str_enum(CategoryOrigin, "target_origin"), nullable=True
    )
    target_set_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    target_ai_state: Mapped[CategoryAiState | None] = mapped_column(
        str_enum(CategoryAiState, "target_ai_state"), nullable=True
    )

    media_asset: Mapped[MediaAsset] = relationship()
    target_account: Mapped[SocialAccount | None] = relationship()
    category: Mapped[ContentCategory | None] = relationship()
    job: Mapped[StudioIngestJob | None] = relationship(back_populates="asset", uselist=False)


class StudioIngestJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Exactly one per Studio asset: enqueueing twice never creates a second one."""

    __tablename__ = "studio_ingest_jobs"
    __table_args__ = (
        UniqueConstraint("studio_asset_id"),
        Index("ix_studio_ingest_jobs_status_next_attempt_at", "status", "next_attempt_at"),
        Index("ix_studio_ingest_jobs_lane_started", "lane_id", "started_at"),
    )

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    studio_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id", ondelete="CASCADE")
    status: Mapped[StudioIngestJobStatus] = mapped_column(
        str_enum(StudioIngestJobStatus, "ingest_job_status"),
        nullable=False,
        default=StudioIngestJobStatus.QUEUED,
    )
    stage: Mapped[StudioIngestStage] = mapped_column(
        str_enum(StudioIngestStage, "ingest_stage"),
        nullable=False,
        default=StudioIngestStage.QUEUED,
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Project (or workspace) whose turn this job takes: lanes are served in rotation, so one
    # large delivery never holds up the other projects.
    lane_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    worker_host: Mapped[str | None] = mapped_column(String(120), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # size, mtime_ns, fingerprint of the source this job is working on.
    source: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    asset: Mapped[StudioAsset] = relationship(back_populates="job")


class StudioIngestRun(UUIDPrimaryKeyMixin, Base):
    """One attempt of one job, append-only: the source of every capacity figure."""

    __tablename__ = "studio_ingest_runs"
    __table_args__ = (
        Index("ix_studio_ingest_runs_organization_finished", "organization_id", "finished_at"),
        Index("ix_studio_ingest_runs_workspace_finished", "workspace_id", "finished_at"),
    )

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    studio_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id", ondelete="CASCADE", index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_host: Mapped[str | None] = mapped_column(String(120), nullable=True)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)  # succeeded|retried|failed
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    wait_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    run_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    media_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    working_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )


class StudioWorkerSlot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One worker process slot of one machine. Belongs to the installation, not to a tenant."""

    __tablename__ = "studio_workers"
    __table_args__ = (UniqueConstraint("machine_id", "slot"),)

    machine_id: Mapped[str] = mapped_column(String(64), nullable=False)
    slot: Mapped[int] = mapped_column(Integer, nullable=False)
    instance_id: Mapped[str] = mapped_column(String(64), nullable=False)
    install_id: Mapped[str] = mapped_column(String(300), nullable=False)
    hostname: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    # Admin's decisions; a worker never writes them (no Python default: the database's applies).
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    max_running: Mapped[int | None] = mapped_column(Integer, nullable=True)
    limits: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    capabilities: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    resources: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    state: Mapped[str] = mapped_column(String(64), nullable=False, server_default="starting")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stopped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StudioTake(WorkspaceScoped, Base):
    __tablename__ = "studio_takes"
    __table_args__ = (
        CheckConstraint("in_frame >= 0 AND out_frame > in_frame", name="frames_ordered"),
    )

    studio_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id", index=True)
    shoot_id: Mapped[uuid.UUID] = _fk("studio_shoots.id", index=True)
    look_id: Mapped[uuid.UUID | None] = _fk("studio_looks.id", nullable=True, index=True)
    take_order: Mapped[int] = mapped_column(Integer, nullable=False)
    order_source: Mapped[str] = mapped_column(String(16), nullable=False)  # see slate.ORDER_*
    in_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    out_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    source_start_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    source_end_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    identification: Mapped[StudioIdentification] = mapped_column(
        str_enum(StudioIdentification, "identification"), nullable=False
    )
    slate_payload: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    asset: Mapped[StudioAsset] = relationship()
    shoot: Mapped[StudioShoot] = relationship()
    look: Mapped[StudioLook | None] = relationship()


class StudioShot(WorkspaceScoped, Base):
    __tablename__ = "studio_shots"
    __table_args__ = (
        CheckConstraint("in_frame >= 0 AND out_frame > in_frame", name="frames_ordered"),
        Index("ix_studio_shots_asset_in_frame", "studio_asset_id", "in_frame"),
    )

    studio_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id")
    take_id: Mapped[uuid.UUID | None] = _fk(
        "studio_takes.id", ondelete="SET NULL", nullable=True, index=True
    )
    look_id: Mapped[uuid.UUID | None] = _fk("studio_looks.id", nullable=True, index=True)
    in_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    out_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    source_in_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    source_out_frame: Mapped[int] = mapped_column(Integer, nullable=False)
    in_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    out_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    origin: Mapped[StudioShotOrigin] = mapped_column(
        str_enum(StudioShotOrigin, "shot_origin"), nullable=False
    )
    is_slate: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    asset: Mapped[StudioAsset] = relationship()
    take: Mapped[StudioTake | None] = relationship()
    look: Mapped[StudioLook | None] = relationship()


class StudioAssetRights(WorkspaceScoped, Base):
    """A permission: for one asset, or for a subject (actor, music, font…) by label."""

    __tablename__ = "studio_asset_rights"

    media_asset_id: Mapped[uuid.UUID | None] = _fk("media_assets.id", nullable=True, index=True)
    subject_type: Mapped[StudioRightsSubject] = mapped_column(
        str_enum(StudioRightsSubject, "rights_subject"), nullable=False
    )
    subject_label: Mapped[str] = mapped_column(String(200), nullable=False)
    usage_scope: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    permissions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    # Workspaces (ids) that may reuse the asset. Empty: the owning workspace only.
    allowed_workspace_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    restrictions: Mapped[str | None] = mapped_column(Text, nullable=True)
    retention_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StudioAssetReuse(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Use of another workspace's asset in a project. Valid only while its rights are."""

    __tablename__ = "studio_asset_reuses"
    __table_args__ = (UniqueConstraint("project_id", "media_asset_id"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id", index=True)  # the borrower
    project_id: Mapped[uuid.UUID] = _fk("studio_projects.id")
    media_asset_id: Mapped[uuid.UUID] = _fk("media_assets.id", index=True)
    rights_id: Mapped[uuid.UUID] = _fk("studio_asset_rights.id")
    usage: Mapped[str] = mapped_column(String(32), nullable=False)


class StudioBaseline(WorkspaceScoped, Base):
    """How long a video takes to make today, so later automation can be measured against it."""

    __tablename__ = "studio_baselines"
    __table_args__ = (
        CheckConstraint(
            "manual_editing_minutes >= 0 AND final_duration_seconds > 0 "
            "AND source_clip_count >= 0 AND revisions >= 0",
            name="values_valid",
        ),
    )

    project_id: Mapped[uuid.UUID | None] = _fk("studio_projects.id", nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    video_type: Mapped[StudioProductionMode] = mapped_column(
        str_enum(StudioProductionMode, "video_type"), nullable=False
    )
    manual_editing_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    final_duration_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    source_clip_count: Mapped[int] = mapped_column(Integer, nullable=False)
    revisions: Mapped[int] = mapped_column(Integer, nullable=False)
    production_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    recorded_on: Mapped[date] = mapped_column(Date, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


taxonomy_service.register_reference("studio_assets", "category_id")


# ------------------------------------------------------------------ edits (S1.1, ADR 0020)


class StudioRecipe(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A validated recipe as it was stored. Never updated: a change is another row."""

    __tablename__ = "studio_recipes"
    __table_args__ = (UniqueConstraint("organization_id", "recipe_id"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    recipe_id: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 of `body`
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    engine: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class StudioTrack(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """The words of an edit (a subtitle track). Never updated; named by its content."""

    __tablename__ = "studio_tracks"
    __table_args__ = (UniqueConstraint("workspace_id", "kind", "content_hash"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    kind: Mapped[StudioTrackKind] = mapped_column(
        str_enum(StudioTrackKind, "track_kind"), nullable=False
    )
    language: Mapped[str] = mapped_column(String(35), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class StudioEdit(WorkspaceScoped, Base):
    """One render of one source with one recipe, and its place in the queue. The same
    `request_key` always names the same edit, so asking twice never renders twice."""

    __tablename__ = "studio_edits"
    __table_args__ = (
        UniqueConstraint("organization_id", "request_key"),
        Index("ix_studio_edits_status_next_attempt_at", "status", "next_attempt_at"),
        Index("ix_studio_edits_workspace_created", "workspace_id", "created_at"),
        CheckConstraint("progress >= 0 AND progress <= 100", name="progress_is_percent"),
    )

    source_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id", index=True)
    recipe_row_id: Mapped[uuid.UUID] = _fk("studio_recipes.id")
    subtitle_track_id: Mapped[uuid.UUID | None] = _fk("studio_tracks.id", nullable=True)
    origin: Mapped[StudioEditOrigin] = mapped_column(
        str_enum(StudioEditOrigin, "edit_origin"), nullable=False
    )
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    requested_by_user_id: Mapped[uuid.UUID | None] = _fk("users.id", nullable=True)
    status: Mapped[StudioEditStatus] = mapped_column(
        str_enum(StudioEditStatus, "edit_status"),
        nullable=False,
        default=StudioEditStatus.QUEUED,
    )
    stage: Mapped[StudioEditStage] = mapped_column(
        str_enum(StudioEditStage, "edit_stage"), nullable=False, default=StudioEditStage.QUEUED
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    worker_host: Mapped[str | None] = mapped_column(String(120), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What was rendered and checked: plan, timings, the published file. Paths are relative.
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    final_asset_id: Mapped[uuid.UUID | None] = _fk("media_assets.id", nullable=True, index=True)
    # Recipe version 2: the voice track this edit is rendered with (S1.2).
    voice_artifact_id: Mapped[uuid.UUID | None] = _fk("studio_artifacts.id", nullable=True)

    source: Mapped[StudioAsset] = relationship()
    recipe: Mapped[StudioRecipe] = relationship()
    subtitle_track: Mapped[StudioTrack | None] = relationship()


class StudioEditRun(UUIDPrimaryKeyMixin, Base):
    """One attempt of one edit, append-only."""

    __tablename__ = "studio_edit_runs"
    __table_args__ = (
        Index("ix_studio_edit_runs_organization_finished", "organization_id", "finished_at"),
    )

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    edit_id: Mapped[uuid.UUID] = _fk("studio_edits.id", ondelete="CASCADE", index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    worker_host: Mapped[str | None] = mapped_column(String(120), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # succeeded | retried | failed | cancelled
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    run_seconds: Mapped[float] = mapped_column(Float, nullable=False)
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )


class StudioArtifact(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """A file a stage made, in the Studio root, named by what it was made from. A stage that
    finds its artifact does not do the work again (S1.2: does not pay again)."""

    __tablename__ = "studio_artifacts"
    __table_args__ = (UniqueConstraint("workspace_id", "kind", "input_key"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    workspace_id: Mapped[uuid.UUID] = _fk("workspaces.id")
    kind: Mapped[StudioArtifactKind] = mapped_column(
        str_enum(StudioArtifactKind, "artifact_kind"), nullable=False
    )
    input_key: Mapped[str] = mapped_column(String(64), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )


# ------------------------------------------------------ localization (S1.2, ADR 0021)


class StudioLocalization(WorkspaceScoped, Base):
    """One Vietnamese version of one source under one policy, and its place in the queue.
    Created with the import that completed the source, or by an admin's request."""

    __tablename__ = "studio_localizations"
    __table_args__ = (
        UniqueConstraint("source_asset_id", "policy_version"),
        Index("ix_studio_localizations_state_next_attempt_at", "state", "next_attempt_at"),
        Index("ix_studio_localizations_workspace_created", "workspace_id", "created_at"),
    )

    source_asset_id: Mapped[uuid.UUID] = _fk("studio_assets.id", index=True)
    policy_version: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[StudioLocalizationState] = mapped_column(
        str_enum(StudioLocalizationState, "localization_state"),
        nullable=False,
        default=StudioLocalizationState.WAITING,
    )
    stage: Mapped[StudioLocalizationStage] = mapped_column(
        str_enum(StudioLocalizationStage, "localization_stage"),
        nullable=False,
        default=StudioLocalizationStage.QUEUED,
    )
    # Why someone should look: no_speech, no_audio, already_vietnamese, voice_fallback, ...
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    worker_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    worker_host: Mapped[str | None] = mapped_column(String(120), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Figures for the expanded view: language, lines, speeds, timings. No paths, no text.
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    cost_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    edit_id: Mapped[uuid.UUID | None] = _fk("studio_edits.id", nullable=True, index=True)
    # The most this version may cost, as a person approved it; NULL: the limit of one video.
    # Written by the server only: the worker reads it.
    cost_approved_micro_usd: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cost_approved_by_user_id: Mapped[uuid.UUID | None] = _fk(
        "users.id", ondelete="SET NULL", nullable=True
    )
    cost_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # How it is made: {"mode": voiceover | dub | subtitles, "speed": 0.75-1.5}. Empty: the
    # defaults of `localize.options_of`.
    options: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    # How often it was made again; part of its edit's request key, so each time is an edit.
    revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )

    source: Mapped[StudioAsset] = relationship()
    edit: Mapped[StudioEdit | None] = relationship()


class StudioProviderCall(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """One request to a provider, local or paid. Written before the request is made and
    settled after its result is stored, so a crash in between is on record."""

    __tablename__ = "studio_provider_calls"
    __table_args__ = (Index("ix_studio_provider_calls_localization", "localization_id"),)

    organization_id: Mapped[uuid.UUID] = _fk("organizations.id", ondelete="CASCADE")
    localization_id: Mapped[uuid.UUID] = _fk("studio_localizations.id", ondelete="CASCADE")
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    input_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[StudioProviderCallStatus] = mapped_column(
        str_enum(StudioProviderCallStatus, "provider_call_status"), nullable=False
    )
    units: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=EMPTY_OBJECT
    )
    cost_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StudioCutPlan(WorkspaceScoped, Base):
    """One long Vietnamese version cut into parts (C1, ADR 0027): proposed by the writer,
    confirmed by a person, and then one edit per part. One per localization and revision."""

    __tablename__ = "studio_cut_plans"
    __table_args__ = (
        # Several plans of one version are allowed since 0046: a cut can be made again, and the
        # newest is the one that counts (`cut_plans.current`).
        Index("ix_studio_cut_plans_localization_id_revision", "localization_id", "revision"),
        Index("ix_studio_cut_plans_state_next_attempt_at", "state", "next_attempt_at"),
    )

    localization_id: Mapped[uuid.UUID] = _fk(
        "studio_localizations.id", ondelete="CASCADE", index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    # The finished edit the parts are cut from: its recipe, its track, its voice.
    edit_id: Mapped[uuid.UUID] = _fk("studio_edits.id")
    state: Mapped[StudioCutState] = mapped_column(
        str_enum(StudioCutState, "cut_state"), nullable=False, default=StudioCutState.ASKED
    )
    # Confirmed as proposed, without a person looking first.
    auto: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    origin: Mapped[str | None] = mapped_column(String(16), nullable=True)  # writer|equal|person
    # [{number, start_ms, end_ms, first_line, last_line, title}], in the source's time.
    parts: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    # The edit of each part, in the parts' order, once confirmed.
    edit_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=EMPTY_LIST
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cost_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    asked_by_user_id: Mapped[uuid.UUID | None] = _fk("users.id", ondelete="SET NULL", nullable=True)
    confirmed_by_user_id: Mapped[uuid.UUID | None] = _fk(
        "users.id", ondelete="SET NULL", nullable=True
    )
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    localization: Mapped[StudioLocalization] = relationship()
