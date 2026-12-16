"""Domain enumerations shared across modules.

Keep values in sync with `packages/shared-types/src/domain.ts`.
Stored in PostgreSQL as VARCHAR with a CHECK constraint (not native enums) so that adding a
value is a simple, reversible migration.
"""

from enum import StrEnum


class Platform(StrEnum):
    """Platforms the architecture is designed for. Only `SHOPEE` is in MVP scope."""

    SHOPEE = "shopee"
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"


class SocialAccountStatus(StrEnum):
    PENDING = "pending"  # record exists, no credentials/authorization yet
    CONNECTED = "connected"  # authorized through an official platform flow
    DISCONNECTED = "disconnected"  # authorization revoked or expired
    DISABLED = "disabled"  # intentionally paused by the organization


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    SUSPENDED = "suspended"


class MembershipRole(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    EDITOR = "editor"
    VIEWER = "viewer"


class MediaRootKind(StrEnum):
    """Logical media roots. Paths are bound at runtime from settings, never stored in the DB."""

    ORIGINAL = "original"  # read-only: camera originals / masters
    PROXY = "proxy"  # read-only: existing HEVC proxies produced by the NAS workflow
    FINAL = "final"  # read-only: legacy finished videos copied onto the share (handoff)
    UPLOAD = "upload"  # read-write, application-managed: finals delivered through AFFILIO
    THUMBNAIL = "thumbnail"  # read-write: AFFILIO-generated thumbnails
    EXPORT = "export"  # read-write: future publish-ready H.264/AAC exports
    WORKING = "working"  # read-write: Studio CFR working copies (F0)
    SOURCE = "source"  # read-only: external source videos (Reup); never scanned


class MediaRootAccess(StrEnum):
    READ_ONLY = "read_only"
    READ_WRITE = "read_write"


class MediaAssetStatus(StrEnum):
    ACTIVE = "active"  # original present and probed
    MISSING = "missing"  # original no longer found at its last known path
    UNSUPPORTED = "unsupported"  # present but ffprobe could not read it as video


class MediaVariantKind(StrEnum):
    ORIGINAL = "original"
    PROXY = "proxy"
    FINAL = "final"
    THUMBNAIL = "thumbnail"
    EXPORT = "export"
    WORKING = "working"  # Studio CFR working copy of footage (F0)


class MediaAssetKind(StrEnum):
    FOOTAGE = "footage"  # indexed from the originals root
    FINAL = "final"  # indexed from the finals root (edited, ready for review)
    IMPORT = "import"  # Studio import (image/audio); never scanned, never in the library
    SOURCE = "source"  # external source video (Reup); never in the library, never published


class HandoffStatus(StrEnum):
    """Human review gate for final videos. Only `approved` finals may be published (M3)."""

    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"


class MediaVariantStatus(StrEnum):
    PRESENT = "present"
    MISSING = "missing"


class ThumbnailStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
    SKIPPED = "skipped"  # e.g. asset unsupported or thumbnails root not configured


class ScanJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ScanTrigger(StrEnum):
    MANUAL = "manual"
    CLI = "cli"
    SCHEDULED = "scheduled"


class ExportJobStatus(StrEnum):
    """Publish-ready export job (E1). `blocked` = needs a human policy decision (HDR source)."""

    QUEUED = "queued"
    RUNNING = "running"
    READY = "ready"
    SKIPPED = "skipped"  # the source already satisfies the publishing profile
    BLOCKED = (
        "blocked"  # HDR / PQ / HLG source: tone-mapping policy not decided (no silent convert)
    )
    FAILED = "failed"
    CANCELLED = "cancelled"


class ExportTrigger(StrEnum):
    MANUAL = "manual"
    CLI = "cli"
    APPROVAL = "approval"  # reserved for E3; nothing enqueues on approval in E1
    PUBLISH = "publish"  # reserved for E2/E3


class ProductStatus(StrEnum):
    """Product research lifecycle. WINNER is only ever set by an explicit human confirmation."""

    DISCOVERED = "discovered"
    SHORTLISTED = "shortlisted"
    TESTING = "testing"
    WINNER = "winner"
    PAUSED = "paused"
    ARCHIVED = "archived"


class ProductSource(StrEnum):
    MANUAL = "manual"
    MEOSCOUT = "meoscout"


class ImportStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"  # same file already imported


class PurchaseRequestStatus(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    ORDERED = "ordered"
    CANCELLED = "cancelled"


class PurchaseOrderStatus(StrEnum):
    DRAFT = "draft"
    PLACED = "placed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    PARTIALLY_RECEIVED = "partially_received"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class ProductionStatus(StrEnum):
    PLANNED = "planned"
    SCHEDULED = "scheduled"
    FILMING = "filming"
    FILMED = "filmed"
    CANCELLED = "cancelled"


class EditingStatus(StrEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    REVIEW = "review"
    DONE = "done"


class ProductionMediaRole(StrEnum):
    FOOTAGE = "footage"
    FINAL = "final"
    REFERENCE = "reference"


class SocialAccountType(StrEnum):
    PAGE = "page"
    PROFILE = "profile"
    GROUP = "group"
    CHANNEL = "channel"
    SHOP = "shop"


class SocialAccountSource(StrEnum):
    MANUAL = "manual"  # registered by an operator; unverified until OAuth (M3B)
    OAUTH = "oauth"


class ConnectionProvider(StrEnum):
    META = "meta"


class ConnectionStatus(StrEnum):
    """Health of a provider-level grant (one Meta user authorizing the app)."""

    ACTIVE = "active"
    REVOKED = "revoked"  # revoked by an admin (locally and, when possible, at the provider)
    EXPIRED = "expired"  # the provider reports the user grant expired
    INVALID = "invalid"  # the provider rejected the stored token (190 and friends)


class CredentialKind(StrEnum):
    META_USER = "meta_user_long_lived"
    META_PAGE = "meta_page"


class CredentialStatus(StrEnum):
    ACTIVE = "active"
    SUPERSEDED = "superseded"  # replaced by a newer version (reconnect / rotation)
    REVOKED = "revoked"
    INVALID = "invalid"


class OAuthAttemptStatus(StrEnum):
    PENDING = "pending"
    COMPLETED = "completed"
    DENIED = "denied"  # the person cancelled at the consent screen
    FAILED = "failed"  # provider or validation error
    EXPIRED = "expired"  # swept without ever being consumed


class UploadPhase(StrEnum):
    """Phase of one API publishing attempt (`publication_uploads`). See
    docs/architecture/publishing-engine.md for the machine and the recovery rules."""

    PENDING = "pending"  # created; nothing sent yet
    VALIDATING = "validating"  # media checks running (local I/O only)
    SESSION_STARTING = "session_starting"  # about to ask the provider for an upload session
    UPLOADING = "uploading"  # bytes are being transferred (resumable by offset)
    UPLOAD_COMPLETE = "upload_complete"  # provider acknowledged all bytes
    PROCESSING = "processing"  # provider is transcoding/checking the video
    FINALIZING = "finalizing"  # publish (finish) request persisted BEFORE it is sent
    VERIFYING = "verifying"  # finish acknowledged; polling until the post is live
    RETRY_WAIT = "retry_wait"  # transient failure; next_action_at holds the backoff
    PUBLISHED = "published"  # terminal success
    FAILED = "failed"  # terminal, permanent failure (explicit retry creates a new row)
    NEEDS_RECONCILIATION = "needs_reconciliation"  # finish may have succeeded; human/provider check
    ABANDONED = "abandoned"  # terminal; the job left PUBLISHING by another path


class PublishRequestStatus(StrEnum):
    """Whether the publish (finish) request was sent and what the provider said."""

    NOT_SENT = "not_sent"
    SENT = "sent"  # persisted before the call; response not yet recorded
    ACKNOWLEDGED = "acknowledged"  # provider answered success; post may still be processing
    CONFIRMED = "confirmed"  # provider reports the post as published
    REJECTED = "rejected"  # provider answered with a permanent error
    UNKNOWN = "unknown"  # sent, but the outcome could not be determined


class AffiliateLinkStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class AffiliateLinkSource(StrEnum):
    MANUAL = "manual"
    IMPORT = "import"


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class PublicationStatus(StrEnum):
    DRAFT = "draft"
    READY_FOR_REVIEW = "ready_for_review"
    APPROVED = "approved"
    SCHEDULED = "scheduled"
    READY_TO_PUBLISH = "ready_to_publish"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_RECONCILIATION = "needs_reconciliation"


class PublicationAttemptStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    AMBIGUOUS = "ambiguous"


class PublishMode(StrEnum):
    ASSISTED = "assisted"  # operator publishes manually following a checklist
    API = "api"  # reserved for authorized integrations (M3B+)


class EvidenceKind(StrEnum):
    OPERATOR_REPORTED = "operator_reported"
    API_VERIFIED = "api_verified"


class LinkPlacement(StrEnum):
    """Where a publication's affiliate link is delivered (D2.1)."""

    CAPTION = "caption"
    FIRST_COMMENT = "first_comment"
    BOTH = "both"


class LinkDeliveryStatus(StrEnum):
    """Delivery of the affiliate link, tracked independently of the Reel (D2.1)."""

    PENDING = "pending"  # Reel published; nothing sent yet (or waiting to retry)
    POSTING = "posting"  # intent persisted; request sent or being verified
    POSTED = "posted"  # read back from the provider, or confirmed by an operator
    LINK_INCOMPLETE = "link_incomplete"  # automation stopped; an operator task is open


class CommentRequestStatus(StrEnum):
    """What is known about the comment creation request."""

    NOT_SENT = "not_sent"
    INTENT = "intent"  # persisted before the call; no response recorded yet
    CONFIRMED = "confirmed"  # the provider returned a comment id
    REJECTED = "rejected"  # the provider answered with an explicit error: nothing was created
    UNKNOWN = "unknown"  # sent, outcome undetermined (timeout, lost response, restart)


class CommentVerification(StrEnum):
    NOT_VERIFIED = "not_verified"
    API_READ_BACK = "api_read_back"  # the Page's own comment with the exact link was read
    OPERATOR_REPORTED = "operator_reported"


class PinStatus(StrEnum):
    NOT_REQUIRED = "not_required"
    PENDING = "pending"
    PINNED = "pinned"
    UNSUPPORTED = "unsupported"  # no documented API; recorded, never attempted
    FAILED = "failed"


class LinkExceptionKind(StrEnum):
    """Why a link delivery needs an operator."""

    LINK_INCOMPLETE = "link_incomplete"
    PERMISSION_FAILURE = "permission_failure"
    UNSUPPORTED_TARGET = "unsupported_target"
    RECONCILIATION_REQUIRED = "reconciliation_required"


class PlannedBy(StrEnum):
    """Who put a publication on the schedule (R1). NULL on rows created by a person."""

    AUTOPILOT = "autopilot"


class CommentTargetStrategy(StrEnum):
    """Which provider object receives the comment. Not interchangeable; unverified live."""

    VIDEO_ID = "video_id"
    POST_ID = "post_id"


class AuditActorKind(StrEnum):
    USER = "user"
    SERVICE = "service"
    SYSTEM = "system"


class CategoryStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class CategoryAssignmentSource(StrEnum):
    FOLDER = "folder"
    MANUAL = "manual"
    IMPORT = "import"
    # Chosen by AI from the organization's own list (P1: a Studio final's content type).
    # The stored value keeps the name it was reserved under.
    AI_FUTURE = "ai_future"
    PATH = "path"  # derived from the structured finals path (facet classification)
    UPLOAD = "upload"  # derived from the taxonomy the editor chose at upload (fast track F1)
    OVERRIDE = "override"  # facet value set by a person; wins over folder-derived facets (F2)
    LINEAGE = "lineage"  # taken from the source a Studio final was made from (P1)


class PageGoal(StrEnum):
    """What a Page is run for (P1). Shown to whoever places videos; not scored yet."""

    AFFILIATE_SALES = "affiliate_sales"  # clicks and orders through affiliate links
    GROW_AUDIENCE = "grow_audience"  # followers and reach
    ENGAGEMENT = "engagement"  # keep a community talking
    BRAND = "brand"  # build a name


class CategoryFacet(StrEnum):
    """Logical dimension of a category. Facet roots are top-level categories carrying a
    facet; their descendants inherit it. Categories without a facet are generic (M3A.1)."""

    PRODUCTION_OWNER = "production_owner"
    PRODUCT_CATEGORY = "product_category"
    CONTENT_TYPE = "content_type"


class CategorySuggestionStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class OwnerMappingStatus(StrEnum):
    """Editor → production-owner mapping (upload track U2). Revoked rows are kept."""

    ACTIVE = "active"
    REVOKED = "revoked"


class UploadStatus(StrEnum):
    """Editor upload session (upload track U4). Terminal: completed, duplicate, failed,
    aborted, expired."""

    CREATED = "created"
    UPLOADING = "uploading"
    UPLOADED = "uploaded"
    VERIFYING = "verifying"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    DUPLICATE = "duplicate"
    FAILED = "failed"
    ABORTED = "aborted"
    EXPIRED = "expired"


class IngestSource(StrEnum):
    """How a media asset entered the library (upload track U4)."""

    SCAN = "scan"
    UPLOAD = "upload"
    STUDIO = "studio"  # rendered by Studio from a recipe (S1.1)


class ChannelMatchPolicy(StrEnum):
    ALLOW = "allow"
    PREFER = "prefer"
    BLOCK = "block"


class IngestBatchStatus(StrEnum):
    """One MeoScout → AFFILIO ingest batch (`product_ingest_batches`, M3.2-B.2 P1)."""

    COMPLETED = "completed"
    FAILED = "failed"  # processing raised; the row keeps the error and a retry re-runs it


class IngestItemStatus(StrEnum):
    """Per-candidate outcome of an ingest batch. Mirrors the API contract verbatim."""

    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"
    CONFLICT = "conflict"
    REJECTED = "rejected"


class CaptionSource(StrEnum):
    """Where an autopilot post's caption came from (R1.11)."""

    TEMPLATE = "template"
    PENDING_AI = "pending_ai"
    AI = "ai"
    HUMAN = "human"


class ProductsChosenBy(StrEnum):
    """Who put the products on an Autopilot post, when they did not come with the video.
    NULL: the video's own products (a person linked them to it), or none."""

    AUTOPILOT = "autopilot"  # filled from the Page's product categories; a person looks first
    HUMAN = "human"  # a person chose them on Today


# ---------------------------------------------------------------- AFFILIO Studio (F0)


class WorkspaceType(StrEnum):
    INTERNAL = "internal"
    CLIENT = "client"


class StudioProductionMode(StrEnum):
    MONTAGE = "montage"
    DIALOGUE = "dialogue"
    MIXED = "mixed"


class StudioProjectStatus(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class StudioProjectKind(StrEnum):
    STUDIO = "studio"  # shoots and footage (F0)
    REUP = "reup"  # finals made from external sources (R0C)


class StudioSourceType(StrEnum):
    REAL = "real"
    AI_GENERATED = "ai_generated"
    IMPORTED = "imported"


class StudioMediaType(StrEnum):
    VIDEO = "video"
    IMAGE = "image"
    AUDIO = "audio"


class StudioProcessingStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"  # ingested, but no slate identified its takes
    READY = "ready"
    FAILED = "failed"


class StudioIngestStage(StrEnum):
    """Last completed stage; a resumed job continues after it."""

    QUEUED = "queued"
    FINGERPRINTED = "fingerprinted"
    ANALYZED = "analyzed"
    WORKING_COPY = "working_copy"
    SHOTS = "shots"
    DONE = "done"


class StudioIngestJobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class StudioProxyState(StrEnum):
    UNKNOWN = "unknown"
    MISSING = "missing"  # the external proxy worker has not delivered one yet
    MATCHED = "matched"  # same length as the source: frames map 1:1
    MISMATCH = "mismatch"


class StudioIdentification(StrEnum):
    UNIDENTIFIED = "unidentified"
    QR = "qr"
    MANUAL = "manual"
    NOT_REQUIRED = "not_required"


class StudioShotOrigin(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class StudioRightsSubject(StrEnum):
    FOOTAGE = "footage"
    ACTOR = "actor"
    MUSIC = "music"
    FONT = "font"
    LOGO = "logo"
    OTHER = "other"


# ------------------------------------------------------------------ Reup Studio (R0A-1)


class SourceClass(StrEnum):
    """Where an external source came from, as the operator states it. Not a legal finding."""

    OWNED = "owned"
    SELLER_PROVIDED = "seller_provided"
    CLIENT_PROVIDED = "client_provided"
    THIRD_PARTY = "third_party"
    UNKNOWN = "unknown"


class ClassificationOrigin(StrEnum):
    IMPORT = "import"
    OPERATOR = "operator"


class CategoryOrigin(StrEnum):
    """Who chose a Reup source's category."""

    IMPORT = "import"  # chosen when the video was imported
    AI = "ai"  # chosen by AI categorising, until a person changes it
    OPERATOR = "operator"


class CategoryAiState(StrEnum):
    """AI categorising asked for and not finished. NULL when nothing is asked."""

    PENDING = "pending"
    FAILED = "failed"


class LineageMethod(StrEnum):
    DECLARED = "declared"  # chosen at upload or corrected by an operator
    CONTENT_MATCH = "content_match"  # the final has the same bytes as the source
    RENDER = "render"  # Studio rendered the final from this source (S1.1); never removable


class UsageContext(StrEnum):
    ORGANIC_SOCIAL = "organic_social"
    PAID_ADS = "paid_ads"
    CLIENT_DELIVERY = "client_delivery"
    OTHER = "other"


class UploadPurpose(StrEnum):
    FINAL = "final"  # a finished video (editor upload)
    SOURCE = "source"  # an external source video (Reup import)


# ------------------------------------------------------------------ Studio edits (S1.1)


class StudioEditStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StudioEditStage(StrEnum):
    """Last completed stage; a resumed render continues after it."""

    QUEUED = "queued"
    PLANNED = "planned"
    RENDERED = "rendered"
    CHECKED = "checked"
    REGISTERED = "registered"


class StudioEditOrigin(StrEnum):
    MANUAL = "manual"  # asked for by a person
    AUTO = "auto"  # asked for by AFFILIO itself (S1.2)


class StudioTrackKind(StrEnum):
    SUBTITLE = "subtitle"


class StudioArtifactKind(StrEnum):
    SUBTITLES = "subtitles"  # the .ass file of an edit
    RENDER = "render"  # the rendered video before it is registered
    TRANSCRIPT = "transcript"  # what was said in the source, timed (S1.2)
    SCRIPT = "script"  # the Vietnamese lines written for it
    VOICE_LINE = "voice_line"  # one spoken line
    VOICE_TRACK = "voice_track"  # all lines on the video's timeline


# ---------------------------------------------------------- Studio localization (S1.2)


class StudioLocalizationState(StrEnum):
    """What the operator sees."""

    WAITING = "waiting"
    PROCESSING = "processing"
    # Stopped before paying more than one video is meant to cost: a person approves the
    # estimate or cancels (ADR 0026, amended 2026-12-14).
    AWAITING_APPROVAL = "awaiting_approval"
    READY = "ready"  # a final awaits review
    NEEDS_ATTENTION = "needs_attention"  # a final awaits review, with a reason to look closer
    FAILED = "failed"
    CANCELLED = "cancelled"


class StudioCutState(StrEnum):
    """A long version cut into parts (C1, ADR 0027)."""

    ASKED = "asked"  # the writer has not proposed the parts yet
    PROPOSED = "proposed"  # the parts wait for a person to confirm them
    CUTTING = "cutting"  # confirmed: the parts are being rendered
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StudioLocalizationStage(StrEnum):
    """Last completed stage; a resumed job continues after it."""

    QUEUED = "queued"
    PREPARED = "prepared"
    TRANSCRIBED = "transcribed"
    SCRIPTED = "scripted"
    VOICED = "voiced"
    MIXED = "mixed"
    REQUESTED = "requested"  # the render was asked for; the edit carries on from here


class StudioProviderCallStatus(StrEnum):
    STARTED = "started"  # asked, not yet settled: possibly charged if nothing follows
    SUCCEEDED = "succeeded"
    FAILED = "failed"
