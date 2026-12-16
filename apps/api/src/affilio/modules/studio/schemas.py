"""Studio request and response shapes (mirrored in packages/shared-types)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from affilio.core.enums import (
    CategoryAiState,
    CategoryOrigin,
    ClassificationOrigin,
    LineageMethod,
    SourceClass,
    StudioIdentification,
    StudioIngestJobStatus,
    StudioIngestStage,
    StudioMediaType,
    StudioProcessingStatus,
    StudioProductionMode,
    StudioProjectStatus,
    StudioProxyState,
    StudioRightsSubject,
    StudioShotOrigin,
    StudioSourceType,
    UploadStatus,
    UsageContext,
    WorkspaceType,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
UsageScope = Literal["internal", "organic_social", "paid_ads", "website", "client_delivery", "any"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Row(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class StatusResponse(BaseModel):
    """`configured`: this installation has a Studio folder (MEDIA_STUDIO_PATH)."""

    configured: bool


# --------------------------------------------------------------------------- workspaces


class BrandFont(Body):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    reference: Annotated[str, StringConstraints(max_length=500)] | None = None
    license_note: Annotated[str, StringConstraints(max_length=500)] | None = None


class BrandColor(Body):
    name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    hex: Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]


class CaptionStyle(Body):
    font: Annotated[str, StringConstraints(max_length=120)] | None = None
    size: Annotated[int, Field(ge=1, le=500)] | None = None
    color: Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")] | None = None
    background: Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")] | None = None
    position: Literal["top", "middle", "bottom"] | None = None
    notes: Annotated[str, StringConstraints(max_length=1000)] | None = None


class BrandKit(Body):
    logo_reference: Annotated[str, StringConstraints(max_length=500)] | None = None
    fonts: list[BrandFont] = Field(default_factory=list, max_length=20)
    colors: list[BrandColor] = Field(default_factory=list, max_length=30)
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)


class WorkspaceCreate(Body):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    type: WorkspaceType
    source_prefix: Annotated[str, StringConstraints(max_length=500)] | None = None
    brand_kit: BrandKit = Field(default_factory=BrandKit)


class WorkspaceUpdate(Body):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None
    brand_kit: BrandKit | None = None


class WorkspaceResponse(Row):
    id: uuid.UUID
    name: str
    type: WorkspaceType
    source_prefix: str | None
    brand_kit: BrandKit


class MembersUpdate(Body):
    user_ids: list[uuid.UUID] = Field(max_length=200)


class MembersResponse(BaseModel):
    user_ids: list[uuid.UUID]


# ------------------------------------------------------------- projects, shoots, looks


class ProjectCreate(Body):
    workspace_id: uuid.UUID
    name: Name
    production_mode: StudioProductionMode
    notes: Note | None = None


class ProjectUpdate(Body):
    name: Name | None = None
    production_mode: StudioProductionMode | None = None
    status: StudioProjectStatus | None = None
    notes: Note | None = None


class ProjectResponse(Row):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    production_mode: StudioProductionMode
    status: StudioProjectStatus
    notes: str | None


class LookItem(Body):
    product_id: uuid.UUID | None = None
    sku_label: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
        | None
    ) = None

    @model_validator(mode="after")
    def _some(self) -> LookItem:
        if self.product_id is None and self.sku_label is None:
            raise ValueError("Give a product or a SKU")
        return self


class LookCreate(Body):
    shoot_id: uuid.UUID
    name: Name
    items: list[LookItem] = Field(default_factory=list, max_length=30)
    notes: Note | None = None


class LookUpdate(Body):
    name: Name | None = None
    items: list[LookItem] | None = Field(default=None, max_length=30)
    notes: Note | None = None


class LookItemResponse(BaseModel):
    product_id: uuid.UUID | None
    product_name: str | None
    sku_label: str | None


class LookResponse(BaseModel):
    id: uuid.UUID
    shoot_id: uuid.UUID
    name: str
    notes: str | None
    items: list[LookItemResponse]


class ShootCreate(Body):
    project_id: uuid.UUID
    name: Name
    shoot_date: date | None = None
    notes: Note | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class ShootUpdate(Body):
    name: Name | None = None
    shoot_date: date | None = None
    notes: Note | None = None
    meta: dict[str, Any] | None = None


class ShootResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    shoot_date: date | None
    notes: str | None
    meta: dict[str, Any]
    looks: list[LookResponse]


# ------------------------------------------------------------------------------ assets


class Provenance(Body):
    """Where imported or AI media came from. Every field is optional."""

    tool: Annotated[str, StringConstraints(max_length=200)] | None = None
    provider: Annotated[str, StringConstraints(max_length=200)] | None = None
    model: Annotated[str, StringConstraints(max_length=200)] | None = None
    version: Annotated[str, StringConstraints(max_length=100)] | None = None
    prompt: Annotated[str, StringConstraints(max_length=20_000)] | None = None
    parameters: dict[str, Any] | None = None
    rights: Annotated[str, StringConstraints(max_length=2000)] | None = None
    disclosure: Annotated[str, StringConstraints(max_length=2000)] | None = None


class EnrolRequest(Body):
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    shoot_id: uuid.UUID | None = None
    source_type: StudioSourceType = StudioSourceType.REAL
    asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    # Files already placed under the originals root (the only way to add images and audio).
    # Few at a time: unlike indexed footage, these are read during the request.
    relative_paths: list[Annotated[str, StringConstraints(min_length=1, max_length=1024)]] = Field(
        default_factory=list, max_length=20
    )
    slate_not_required: bool = False
    provenance: Provenance | None = None
    retention_date: date | None = None


class EnrolResult(BaseModel):
    reference: str
    ok: bool
    asset_id: uuid.UUID | None = None
    queued: bool = False
    error: str | None = None


class EnrolFolderRequest(Body):
    workspace_id: uuid.UUID
    folder: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    project_id: uuid.UUID | None = None
    shoot_id: uuid.UUID | None = None
    source_type: StudioSourceType = StudioSourceType.REAL
    slate_not_required: bool = False
    provenance: Provenance | None = None
    retention_date: date | None = None


class EnrolFolderResult(BaseModel):
    added: int
    refused: list[EnrolResult]
    remaining: bool


class FootageItem(BaseModel):
    media_asset_id: uuid.UUID
    title: str
    relative_path: str
    duration_seconds: float | None
    file_size: int


class AssetUpdate(Body):
    project_id: uuid.UUID | None = None
    shoot_id: uuid.UUID | None = None
    source_type: StudioSourceType | None = None
    provenance: Provenance | None = None
    retention_date: date | None = None
    recorded_at: datetime | None = None
    notes: Note | None = None
    reviewed: Literal[True] | None = None


class IdentifyRequest(Body):
    """Correct a clip without a readable slate."""

    mode: Literal["manual", "not_required"]
    shoot_id: uuid.UUID | None = None
    look_id: uuid.UUID | None = None


class JobResponse(Row):
    status: StudioIngestJobStatus
    stage: StudioIngestStage
    attempt: int
    max_attempts: int
    error_code: str | None
    error: str | None
    stats: dict[str, Any]
    started_at: datetime | None
    finished_at: datetime | None


class AssetResponse(BaseModel):
    id: uuid.UUID
    media_asset_id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    shoot_id: uuid.UUID | None
    title: str
    relative_path: str | None
    proxy_path: str | None
    working_path: str | None
    source_type: StudioSourceType
    media_type: StudioMediaType
    processing_status: StudioProcessingStatus
    processing_error: str | None
    identification: StudioIdentification
    review_notes: list[str]
    proxy_state: StudioProxyState
    content_hash: str | None
    fingerprint: str | None
    file_size: int | None
    working_size: int | None
    width: int | None
    height: int | None
    duration_seconds: float | None
    video_codec: str | None
    audio_codec: str | None
    fps_num: int | None
    fps_den: int | None
    frame_count: int | None
    variable_frame_rate: bool
    recorded_at: datetime | None
    recorded_at_source: str | None
    provenance: Provenance | None
    retention_date: date | None
    notes: str | None
    reused: bool
    preview_url: str | None
    thumbnail_url: str | None
    job: JobResponse | None
    created_at: datetime


class AssetPage(BaseModel):
    items: list[AssetResponse]
    total: int
    page: int
    page_size: int


class TakeResponse(Row):
    id: uuid.UUID
    studio_asset_id: uuid.UUID
    shoot_id: uuid.UUID
    look_id: uuid.UUID | None
    take_order: int
    order_source: str
    in_frame: int
    out_frame: int
    source_start_seconds: float
    source_end_seconds: float
    recorded_at: datetime | None
    identification: StudioIdentification
    notes: str | None


class TakeCreate(Body):
    studio_asset_id: uuid.UUID
    shoot_id: uuid.UUID
    look_id: uuid.UUID | None = None
    in_frame: int | None = Field(default=None, ge=0)
    out_frame: int | None = Field(default=None, ge=1)


class TakeUpdate(Body):
    shoot_id: uuid.UUID | None = None
    look_id: uuid.UUID | None = None
    take_order: int | None = Field(default=None, ge=1, le=10_000)
    automatic_order: Literal[True] | None = None
    in_frame: int | None = Field(default=None, ge=0)
    out_frame: int | None = Field(default=None, ge=1)
    notes: Note | None = None


# ------------------------------------------------------------------------------- shots


class ShotResponse(BaseModel):
    id: uuid.UUID
    studio_asset_id: uuid.UUID
    media_asset_id: uuid.UUID
    take_id: uuid.UUID | None
    take_order: int | None
    look_id: uuid.UUID | None
    look_name: str | None
    source_title: str
    source_path: str | None
    processing_status: StudioProcessingStatus
    in_frame: int
    out_frame: int
    source_in_frame: int
    source_out_frame: int
    in_seconds: float
    out_seconds: float
    fps_num: int
    fps_den: int
    origin: StudioShotOrigin
    is_slate: bool
    label: str | None
    notes: str | None
    meta: dict[str, Any]
    version: int
    reused: bool
    preview_url: str
    thumbnail_url: str | None


class ShotPage(BaseModel):
    items: list[ShotResponse]
    total: int
    page: int
    page_size: int


class ShotUpdate(Body):
    version: int
    in_frame: int | None = Field(default=None, ge=0)
    out_frame: int | None = Field(default=None, ge=1)
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    notes: Note | None = None
    meta: dict[str, Any] | None = None
    look_id: uuid.UUID | None = None


class ShotCreate(Body):
    studio_asset_id: uuid.UUID
    in_frame: int = Field(ge=0)
    out_frame: int = Field(ge=1)
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


class ShotSplit(Body):
    version: int
    at_frame: int = Field(ge=1)


class ShotMerge(Body):
    version: int
    with_id: uuid.UUID
    with_version: int


# ---------------------------------------------------------------------------- metrics


class Spread(BaseModel):
    average: float | None
    median: float | None
    p95: float | None
    maximum: float | None


class WorkerSlotResponse(Row):
    machine_id: str
    slot: int
    hostname: str
    version: str
    enabled: bool
    max_running: int | None
    limits: dict[str, Any]
    capabilities: dict[str, Any]
    resources: dict[str, Any]
    state: str
    started_at: datetime
    last_seen_at: datetime
    stopped_at: datetime | None


class WorkerUpdate(Body):
    """Admin's decision about one machine (all its slots)."""

    enabled: bool | None = None
    max_running: int | None = Field(default=None, ge=0, le=64)


class FailureCount(BaseModel):
    code: str
    count: int


class HostThroughput(BaseModel):
    host: str
    runs: int
    media_seconds: float
    run_seconds: float


class StorageUsage(BaseModel):
    original_bytes: int
    working_bytes: int
    files: int
    free_bytes: int | None


class MetricsResponse(BaseModel):
    """Measured figures only; nothing here is a forecast."""

    since: datetime
    queued: int
    running: int
    oldest_queued_seconds: float | None
    max_running: int
    succeeded: int
    failed: int
    retried: int
    media_seconds: float
    source_bytes: int
    working_bytes: int
    wait_seconds: Spread
    run_seconds: Spread
    work_per_media_second: Spread
    transfer_in_seconds: Spread
    publish_seconds: Spread
    cpu_seconds: Spread
    peak_rss_mb: Spread
    disk_read_mb: Spread
    disk_write_mb: Spread
    failures: list[FailureCount]
    hosts: list[HostThroughput]
    storage: StorageUsage


# ---------------------------------------------------------------- rights, reuse, baseline


class RightsCreate(Body):
    workspace_id: uuid.UUID
    media_asset_id: uuid.UUID | None = None
    subject_type: StudioRightsSubject
    subject_label: Name
    usage_scope: list[UsageScope] = Field(default_factory=list, max_length=10)
    permissions: dict[str, Any] = Field(default_factory=dict)
    allowed_workspace_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    restrictions: Note | None = None
    retention_date: date | None = None


class RightsUpdate(Body):
    usage_scope: list[UsageScope] | None = Field(default=None, max_length=10)
    permissions: dict[str, Any] | None = None
    allowed_workspace_ids: list[uuid.UUID] | None = Field(default=None, max_length=50)
    starts_at: datetime | None = None
    expires_at: datetime | None = None
    restrictions: Note | None = None
    retention_date: date | None = None
    revoked: bool | None = None


class RightsResponse(Row):
    id: uuid.UUID
    workspace_id: uuid.UUID
    media_asset_id: uuid.UUID | None
    subject_type: StudioRightsSubject
    subject_label: str
    usage_scope: list[str]
    permissions: dict[str, Any]
    allowed_workspace_ids: list[uuid.UUID]
    starts_at: datetime | None
    expires_at: datetime | None
    restrictions: str | None
    retention_date: date | None
    revoked_at: datetime | None


class ReuseRequest(Body):
    project_id: uuid.UUID
    media_asset_id: uuid.UUID
    usage: UsageScope


class ReuseDecision(BaseModel):
    allowed: bool
    reason: str
    rights_id: uuid.UUID | None = None


class ReuseResponse(Row):
    id: uuid.UUID
    project_id: uuid.UUID
    media_asset_id: uuid.UUID
    rights_id: uuid.UUID
    usage: str


class BaselineCreate(Body):
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None = None
    title: Name
    video_type: Literal[StudioProductionMode.MONTAGE, StudioProductionMode.DIALOGUE]
    manual_editing_minutes: int = Field(ge=0, le=100_000)
    final_duration_seconds: float = Field(gt=0, le=36_000)
    source_clip_count: int = Field(ge=0, le=10_000)
    revisions: int = Field(ge=0, le=1000)
    production_cost: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None
    recorded_on: date
    notes: Note | None = None


class BaselineResponse(Row):
    id: uuid.UUID
    workspace_id: uuid.UUID
    project_id: uuid.UUID | None
    title: str
    video_type: StudioProductionMode
    manual_editing_minutes: int
    final_duration_seconds: float
    source_clip_count: int
    revisions: int
    production_cost: Decimal | None
    currency: str | None
    recorded_on: date
    notes: str | None


# ---------------------------------------------------------------------- Reup (R0A-1)


Platform = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z0-9_-]{1,32}$"),
]
SourceUrl = Annotated[str, StringConstraints(pattern=r"^https?://", max_length=2048)]
VideoId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class SourceStats(Body):
    """Counters as the platform showed them when the video was imported."""

    likes: int | None = Field(default=None, ge=0)
    comments: int | None = Field(default=None, ge=0)
    favorites: int | None = Field(default=None, ge=0)
    shares: int | None = Field(default=None, ge=0)


class SourceCollection(Body):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    episode: int | None = Field(default=None, ge=0, le=100_000)
    total: int | None = Field(default=None, ge=0, le=100_000)


class SourceDetails(Body):
    """What the platform's page said about a video when it was imported. Read once by the
    operator's browser; never refreshed, and never proof of anything."""

    description: Annotated[str, StringConstraints(max_length=4000)] | None = None
    hashtags: list[Annotated[str, StringConstraints(min_length=1, max_length=100)]] = Field(
        default_factory=list, max_length=30
    )
    posted_at: datetime | None = None
    collection: SourceCollection | None = None
    music_title: Annotated[str, StringConstraints(max_length=300)] | None = None
    music_author: Annotated[str, StringConstraints(max_length=255)] | None = None
    ai_generated: bool | None = None
    stats: SourceStats | None = None
    read_from: Literal["page_data", "screen"] | None = None


class CategoryChoice(BaseModel):
    id: uuid.UUID
    name: str


class PageChoice(BaseModel):
    """A Page a source may be sent to: its id and its name, nothing else."""

    id: uuid.UUID
    name: str


class PageOptions(BaseModel):
    pages: list[PageChoice]
    ai_available: bool


class BulkTarget(Body):
    """Send the chosen sources to a Page; `account_id` null sends them to none."""

    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    account_id: uuid.UUID | None = None


class BulkTargetAi(Body):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


class TargetResult(BaseModel):
    changed: int


class VideoTarget(BaseModel):
    """The Page a finished video is for, and where that was said."""

    media_asset_id: uuid.UUID
    target: PageChoice
    origin: Literal["video", "source"]


class VideoTargets(BaseModel):
    items: list[VideoTarget]


class CategoryOptions(BaseModel):
    """The product categories a source can be filed under, and whether AI can choose."""

    categories: list[CategoryChoice]
    ai_available: bool


class SourceRegistration(BaseModel):
    """What a trusted import knows about one file (no HTTP route yet: R0B)."""

    model_config = ConfigDict(extra="forbid")

    relative_path: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    source_platform: Annotated[
        str,
        StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[A-Za-z0-9_-]{1,32}$"),
    ]
    source_class: SourceClass = SourceClass.UNKNOWN
    source_url: Annotated[str, StringConstraints(pattern=r"^https?://", max_length=2048)] | None = (
        None
    )
    source_video_id: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None
    creator_id: Annotated[str, StringConstraints(max_length=128)] | None = None
    creator_name: Annotated[str, StringConstraints(max_length=255)] | None = None
    acquired_on: date | None = None
    import_batch: Annotated[str, StringConstraints(max_length=128)] | None = None
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    category_id: uuid.UUID | None = None
    category_ai: bool = False
    target_account_id: uuid.UUID | None = None
    target_ai: bool = False
    details: SourceDetails | None = None


class SourceClassify(Body):
    source_class: SourceClass


class SourceResponse(BaseModel):
    id: uuid.UUID
    media_asset_id: uuid.UUID
    workspace_id: uuid.UUID
    title: str
    source_class: SourceClass
    classification_origin: ClassificationOrigin | None
    classified_at: datetime | None
    source_platform: str
    source_url: str | None
    source_video_id: str | None
    creator_id: str | None
    creator_name: str | None
    acquired_on: date | None
    import_batch: str | None
    content_hash: str | None
    processing_status: StudioProcessingStatus
    problem: str | None
    duration_seconds: float | None
    width: int | None
    height: int | None
    created_at: datetime
    thumbnail_url: str | None
    preview_url: str
    category: CategoryChoice | None = None
    category_origin: CategoryOrigin | None = None
    category_ai_state: CategoryAiState | None = None
    # R1E: the Page this source is for, who chose it, and whether AI is choosing.
    target: PageChoice | None = None
    target_origin: CategoryOrigin | None = None
    target_ai_state: CategoryAiState | None = None
    details: SourceDetails | None = None
    # S1.2: where this video's Vietnamese version stands; None when none was asked for.
    localization_state: str | None = None


class SourcePage(BaseModel):
    items: list[SourceResponse]
    total: int
    page: int
    page_size: int


class BulkClassify(Body):
    """Chosen sources, or everything in a workspace nobody classified yet."""

    ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    unclassified_in: uuid.UUID | None = None
    source_class: SourceClass

    @model_validator(mode="after")
    def _one(self) -> BulkClassify:
        if bool(self.ids) == (self.unclassified_in is not None):
            raise ValueError("Give sources or a workspace")
        return self


class ClassifyResult(BaseModel):
    changed: int
    remaining: int


class SourceUpdate(Body):
    source_class: SourceClass | None = None
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    source_platform: Platform | None = None
    source_url: SourceUrl | None = None
    source_video_id: VideoId | None = None
    creator_id: Annotated[str, StringConstraints(max_length=128)] | None = None
    creator_name: Annotated[str, StringConstraints(max_length=255)] | None = None
    acquired_on: date | None = None
    # `null` takes the category away; `category_ai` asks AI to choose one.
    category_id: uuid.UUID | None = None
    category_ai: Literal[True] | None = None


MANIFEST = "affilio.reup.manifest/1"


class ManifestItem(BaseModel):
    """One file of an import. The browser builds it; nobody writes it by hand. It never carries
    a usage confirmation."""

    model_config = ConfigDict(extra="forbid")

    manifest: Literal["affilio.reup.manifest/1"] = MANIFEST
    source_class: SourceClass = SourceClass.UNKNOWN
    source_platform: Platform = "manual"
    source_url: SourceUrl | None = None
    source_video_id: VideoId | None = None
    creator_id: Annotated[str, StringConstraints(max_length=128)] | None = None
    creator_name: Annotated[str, StringConstraints(max_length=255)] | None = None
    acquired_on: date | None = None
    # R1D. Either a product category, or AI is asked to choose one; never both.
    category_id: uuid.UUID | None = None
    category_ai: bool = False
    # R1E. Either the Page the video is for, or AI is asked to choose; never both.
    target_account_id: uuid.UUID | None = None
    target_ai: bool = False
    details: SourceDetails | None = None

    @model_validator(mode="after")
    def _one_way_to_a_category(self) -> ManifestItem:
        if self.category_id is not None and self.category_ai:
            raise ValueError("Choose a category or let AI choose, not both")
        if self.target_account_id is not None and self.target_ai:
            raise ValueError("Choose a Page or let AI choose, not both")
        return self


class ImportCreate(Body):
    workspace_id: uuid.UUID
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    size: int = Field(gt=0)
    batch_id: uuid.UUID
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")] | None = None
    item: ManifestItem = Field(default_factory=ManifestItem)


ImportState = Literal["uploading", "processing", "imported", "duplicate", "failed"]


class ImportResponse(BaseModel):
    """`id`, `status`, `chunk_bytes`, `committed_offset` and `expected_size` drive the browser's
    transfer; the rest is for people."""

    id: uuid.UUID
    status: UploadStatus
    chunk_bytes: int
    committed_offset: int
    expected_size: int
    original_filename: str
    batch_id: uuid.UUID | None
    state: ImportState
    message: str | None
    can_retry: bool
    source_id: uuid.UUID | None
    created_at: datetime


class ImportPage(BaseModel):
    items: list[ImportResponse]
    total: int
    page: int
    page_size: int


class ImportSummary(BaseModel):
    can_import: bool
    max_file_bytes: int
    allowed_extensions: list[str]
    uploading: int
    processing: int
    imported: int
    duplicate: int
    failed: int
    retryable: int
    preparing: int
    unclassified: int
    sources: int


class RetryRequest(Body):
    """Without ids: everything in the workspace that failed and can be tried again."""

    workspace_id: uuid.UUID
    import_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    source_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)


class RetryResult(BaseModel):
    retried: int
    skipped: int


class LineageUpdate(Body):
    """`reason` is required when a declared source is taken away, and kept in the audit."""

    source_asset_ids: list[uuid.UUID] = Field(max_length=50)
    expected_fingerprint: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None


class ConfirmationCreate(Body):
    expected_fingerprint: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    usage_context: UsageContext
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None
    accept_statement: Literal[True]


class LineageSource(BaseModel):
    media_asset_id: uuid.UUID
    title: str
    source_class: SourceClass | None
    method: LineageMethod


class ConfirmationResponse(Row):
    id: uuid.UUID
    lineage_fingerprint: str
    usage_context: UsageContext
    note: str | None
    confirmed_by_user_id: uuid.UUID
    confirmed_at: datetime


class FinalUsageResponse(BaseModel):
    """`statement` is what the operator confirms; it is not proof of permission."""

    media_asset_id: uuid.UUID
    lineage_fingerprint: str
    sources: list[LineageSource]
    confirmation_required: bool
    confirmation: ConfirmationResponse | None
    blocked_code: str | None
    blocked_reason: str | None
    statement: str


# ----------------------------------------------------------------------- Reup projects (R0C)

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Ids = Annotated[list[uuid.UUID], Field(max_length=500)]
FinalState = Literal[
    "uploading",
    "processing",
    "failed",
    "duplicate",
    "needs_confirmation",
    "needs_correction",
    "restricted",
    "in_review",
    "rejected",
    "ready",
    "published",
]


class ReupProjectCreate(Body):
    """`name` is made up when left out. `source_ids` are library ids (`ReupSource.id`)."""

    workspace_id: uuid.UUID
    name: Name | None = None
    source_ids: Ids = []


class ReupProjectUpdate(Body):
    name: Name | None = None
    status: StudioProjectStatus | None = None


class ProjectSourcesChange(Body):
    add: Ids = []
    remove: Ids = []

    @model_validator(mode="after")
    def _some(self) -> ProjectSourcesChange:
        if not self.add and not self.remove:
            raise ValueError("Add or remove at least one source")
        return self


class ProjectFinalCreate(Body):
    """`source_ids` left out: the project's sources at this moment. Given: exactly these."""

    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    production_owner_category_id: uuid.UUID
    product_category_id: uuid.UUID
    content_type_id: uuid.UUID
    batch_id: uuid.UUID | None = None
    client_sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    source_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)] | None = None


class ProjectUploadResponse(BaseModel):
    """What the browser's transfer needs; bytes then go to the ordinary upload routes."""

    id: uuid.UUID
    status: UploadStatus
    chunk_bytes: int
    committed_offset: int
    expected_size: int


class ProjectFinal(BaseModel):
    final_id: uuid.UUID | None
    title: str
    state: FinalState
    message: str | None
    created_at: datetime


class ReupProject(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    status: StudioProjectStatus
    created_at: datetime
    sources: int
    finals: int
    attention: int
    ready: int


class ReupProjectDetail(ReupProject):
    source_items: list[SourceResponse]
    final_items: list[ProjectFinal]


class AttentionFinal(BaseModel):
    final_id: uuid.UUID
    title: str
    state: FinalState
    message: str


class ReupDashboard(BaseModel):
    sources_ready: int
    sources_unclassified: int
    projects: list[ReupProject]
    attention: list[AttentionFinal]
    attention_total: int
    failed_imports: int
    retryable_imports: int
    failed_sources: int
    failed_uploads: int


# ------------------------------------------------------------------------ Douyin links (R1)


class DouyinCheck(Body):
    workspace_id: uuid.UUID
    text: Annotated[str, StringConstraints(min_length=1, max_length=20_000)]


class DouyinLink(BaseModel):
    """One pasted link. `state` new: a video this workspace does not have yet."""

    text: str
    state: Literal["new", "in_library", "repeated", "invalid", "unsupported", "unresolved"]
    video_id: str | None
    url: str | None
    message: str | None


# ------------------------------------------------------------------------------ edits (S1.1)


class EditCreate(Body):
    """A render request. `recipe` and `subtitles` are checked by `studio.recipes`; their shape
    is that module's, not repeated here."""

    source_id: uuid.UUID
    recipe: dict[str, Any]
    subtitles: dict[str, Any] | None = None
    request_key: Annotated[str | None, StringConstraints(min_length=8, max_length=128)] = None


class EditResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    source_id: uuid.UUID
    recipe_id: str
    has_subtitles: bool
    origin: Literal["manual", "auto"]
    request_key: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    stage: Literal["queued", "planned", "rendered", "checked", "registered"]
    progress: int
    cancel_requested: bool
    attempt: int
    max_attempts: int
    error_code: str | None
    error: str | None
    final_asset_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class RenderRegistration(Body):
    """A worker on another machine says where it put an edit's checked render (ADR 0022)."""

    relative_path: Annotated[str, StringConstraints(min_length=10, max_length=300)]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    worker_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    attempt: Annotated[int, Field(ge=1, le=100)]


# ------------------------------------------------------------------- localization (S1.2)


Pct = Annotated[float, Field(ge=0.0, le=100.0)]
# voiceover: Vietnamese voice over the quieter original; dub: Vietnamese voice alone;
# subtitles: the original sound with Vietnamese subtitles.
LocalizationMode = Literal["voiceover", "dub", "subtitles"]
LocalizationSpeed = Annotated[float, Field(ge=0.75, le=1.5)]


class LocalizationCreate(Body):
    """An admin asks for the Vietnamese version of sources already in the library."""

    source_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=50)]
    mode: LocalizationMode = "voiceover"
    speed: LocalizationSpeed = 1.0
    # Finish them whatever they cost, without stopping to ask; the server's stop holds.
    any_cost: bool = False


class LocalizationRework(Body):
    """Make a finished Vietnamese version again, another way. What was already made and
    still applies (what was said, the lines, the spoken lines) is used again."""

    mode: LocalizationMode = "voiceover"
    speed: LocalizationSpeed = 1.0
    any_cost: bool = False


class LocalizationCall(BaseModel):
    stage: str
    provider: str
    model: str
    status: Literal["started", "succeeded", "failed"]
    cost_micro_usd: int


class CostDay(BaseModel):
    day: date
    cost_micro_usd: int
    videos: int


class CostVideo(BaseModel):
    localization_id: uuid.UUID
    title: str
    month_micro_usd: int
    total_micro_usd: int  # over all its revisions, whenever they were made
    revision: int
    state: str


class CostSummary(BaseModel):
    """What Vietnamese versions have cost, by AFFILIO's own record of each request at
    list prices. Not the provider's invoice; localization only."""

    timezone: str
    today: date
    today_micro_usd: int
    month_micro_usd: int
    previous_month_micro_usd: int
    month_videos: int
    month_average_micro_usd: int | None
    awaiting_approval: int
    limit_micro_usd: int
    stop_micro_usd: int | None
    days: list[CostDay]  # the last 30, oldest first, days without cost included
    top: list[CostVideo]  # this month's dearest


class CutSummary(BaseModel):
    """On a version that can be cut: what asking costs, and where its plan stands."""

    estimate_micro_usd: int
    plan_id: uuid.UUID | None = None
    state: Literal["asked", "proposed", "cutting", "done", "failed", "cancelled"] | None = None
    parts: int = 0
    auto: bool = False


class CutAsk(Body):
    """`auto`: cut as proposed, without a person looking at the parts first. `again`: make a
    new cut of a version whose cut is done; the earlier parts stay as the videos they are."""

    auto: bool = False
    again: bool = False


class CutPartChange(Body):
    first_line: Annotated[int, Field(ge=1, le=100_000)]
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""


class CutChange(Body):
    """The parts as a person wants them: the line each begins at, and its title."""

    parts: Annotated[list[CutPartChange], Field(min_length=1, max_length=200)]


class CutPart(BaseModel):
    number: int
    start_ms: int
    end_ms: int
    duration_ms: int
    over_reel: bool  # longer than AFFILIO posts as a Reel
    recap_ms: int = 0  # of `duration_ms`: said again from the part before
    first_line: int
    last_line: int
    lines: int
    title: str
    first_text: str | None = None
    last_text: str | None = None
    edit_id: uuid.UUID | None = None
    edit_status: str | None = None
    edit_progress: int | None = None
    final_asset_id: uuid.UUID | None = None


class CutLine(BaseModel):
    number: int
    start_ms: int
    text: str


class CutPlanResponse(BaseModel):
    id: uuid.UUID
    localization_id: uuid.UUID
    revision: int
    state: Literal["asked", "proposed", "cutting", "done", "failed", "cancelled"]
    auto: bool
    origin: str | None = None  # writer | equal | person
    note: str | None = None
    error: str | None = None
    line_count: int
    reel_ms: int
    cost_micro_usd: int
    parts: list[CutPart]
    lines: list[CutLine] = []
    created_at: datetime
    proposed_at: datetime | None = None
    confirmed_at: datetime | None = None
    finished_at: datetime | None = None


class LocalizationCostApproval(Body):
    """`any_cost`: whatever it comes to, up to the amount at which the server stops a
    video, instead of the estimate and half again."""

    any_cost: bool = False


class LocalizationLine(BaseModel):
    number: int
    text: str  # the Vietnamese line
    source: str  # what was said in the video
    start_ms: int
    end_ms: int


class LocalizationNotice(BaseModel):
    """Something a person should be told about a version that may well have turned out fine."""

    code: Literal["cost_approval", "over_cost_limit", "long_video", "lines_approval"]
    # lines_approval: the lines that cannot be spoken, for a person to agree to leave out.
    lines: list[LocalizationLine] | None = None
    cost_micro_usd: int | None = None
    estimate_micro_usd: int | None = None
    stop_micro_usd: int | None = None
    limit_micro_usd: int | None = None
    parts: int | None = None
    phrases: int | None = None
    duration_ms: int | None = None


class LocalizationResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    source_id: uuid.UUID
    source_title: str
    source_seconds: float | None
    state: Literal[
        "waiting",
        "processing",
        "awaiting_approval",
        "ready",
        "needs_attention",
        "failed",
        "cancelled",
    ]
    stage: Literal["queued", "prepared", "transcribed", "scripted", "voiced", "mixed", "requested"]
    reason: str | None
    mode: LocalizationMode = "voiceover"
    speed: float = 1.0
    revision: int = 0
    notes: list[str]
    notices: list[LocalizationNotice] = []
    waiting_for_tomorrow: bool = False
    attempt: int
    error_code: str | None
    error: str | None
    stats: dict[str, Any]
    cost_micro_usd: int
    cost_estimate_micro_usd: int | None = None
    cost_approved_micro_usd: int | None = None
    # It is finished whatever it costs, up to the server's stop: never stopped to ask.
    any_cost: bool = False
    edit_id: uuid.UUID | None
    edit_progress: int | None
    final_asset_id: uuid.UUID | None
    created_at: datetime
    finished_at: datetime | None
    calls: list[LocalizationCall] = []
    cut: CutSummary | None = None


class ScriptAsk(Body):
    """A worker on another machine asks the server to write a localization's script."""

    worker_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    attempt: Annotated[int, Field(ge=1, le=100)]
    phrases: Annotated[
        list[tuple[int, int, Annotated[str, StringConstraints(min_length=1, max_length=400)]]],
        Field(min_length=1, max_length=400),
    ]
    budgets: Annotated[list[Annotated[int, Field(ge=1, le=2000)]], Field(max_length=400)]
    title: Annotated[str | None, StringConstraints(max_length=500)] = None
    description: Annotated[str | None, StringConstraints(max_length=5000)] = None
    hashtags: Annotated[
        list[Annotated[str, StringConstraints(max_length=100)]], Field(max_length=60)
    ] = []
    frames_jpeg: Annotated[
        list[Annotated[str, StringConstraints(max_length=2_100_000)]], Field(max_length=4)
    ] = []
    shorten: Annotated[list[int], Field(max_length=400)] = []
    previous: Annotated[
        list[Annotated[str, StringConstraints(max_length=2000)]], Field(max_length=400)
    ] = []


class LookPlace(Body):
    box: tuple[Pct, Pct, Pct, Pct]
    frames: Annotated[int, Field(ge=1, le=1000)]
    of: Annotated[int, Field(ge=1, le=1000)]
    samples: Annotated[
        list[Annotated[str, StringConstraints(max_length=200)]], Field(max_length=8)
    ] = []


class LookAsk(Body):
    """A worker on another machine asks the server what the places are where it found text
    in a source's picture."""

    worker_id: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    attempt: Annotated[int, Field(ge=1, le=100)]
    places: Annotated[list[LookPlace], Field(min_length=1, max_length=24)]
    frames_jpeg: Annotated[
        list[Annotated[str, StringConstraints(max_length=2_100_000)]], Field(max_length=4)
    ] = []


class LookAnswer(BaseModel):
    kinds: list[str]
    input_tokens: int
    output_tokens: int


class ScriptAnswer(BaseModel):
    lines: list[str]
    omitted: list[str]
    notes: list[str]
    screen_text: str
    content_type: str | None = None
    # The video's Vietnamese title. Left out of this answer, it never reached the worker and
    # no version got one (production, 2026-12-16).
    title: str | None = None
    input_tokens: int
    output_tokens: int
