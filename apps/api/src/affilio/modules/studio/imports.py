"""Reup source imports (R0B).

The editor upload engine does the work: resumable chunks, staging, verification, atomic
placement, leases and bounded retries (`media.uploads`, `media.upload_finalize`). This module
adds what a source needs: a workspace instead of a taxonomy, its own root, duplicates decided
inside the workspace, registration as a source and the Studio ingest job.

    <sources>/staging/<organization>/<token>.part            bytes arriving, written by the API
    <sources>/<workspace>/<YYYY>/<MM>/<import id>.<ext>       the source, written once
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from affilio.api.deps import Identity
from affilio.core.audit import record_audit
from affilio.core.config import Settings
from affilio.core.enums import StudioProcessingStatus, UploadPurpose, UploadStatus
from affilio.core.errors import AppError, ConflictError, NotFoundError
from affilio.modules.identity import workspaces
from affilio.modules.identity.models import OrganizationMembership
from affilio.modules.identity.workspaces import Actor
from affilio.modules.media import uploads
from affilio.modules.media.errors import UploadInvalidFileError, UploadStorageUnavailableError
from affilio.modules.media.models import MediaRoot, MediaUpload
from affilio.modules.media.roots import RootBinding
from affilio.modules.media.upload_finalize import (
    FinalizationFailedError,
    Finalizer,
    Outcome,
    RetryableError,
)
from affilio.modules.media.upload_storage import (
    ReadyStore,
    StagingStore,
    StorageError,
    new_staging_name,
    sanitize_filename,
)
from affilio.modules.studio import ingest, localize, reup, targets
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioAsset

ACTIVE = (UploadStatus.CREATED, UploadStatus.UPLOADING)
WORKING = (UploadStatus.UPLOADED, UploadStatus.VERIFYING, UploadStatus.FINALIZING)
LOST = (UploadStatus.FAILED, UploadStatus.EXPIRED)
# Failures that trying again can fix; the others need the file again, or another file.
RETRYABLE = frozenset(
    {
        "finalize_attempts_exhausted",
        "destination_unavailable",
        "placement_failed",
        "registration_failed",
        "import_failed",
    }
)
MESSAGES = {
    "invalid_media": "This file is not a video that can be read",
    "size_mismatch": "The file arrived damaged. Import it again",
    "hash_mismatch": "The file arrived damaged. Import it again",
    "staging_missing": "The upload was lost. Import it again",
    "expired": "The upload was interrupted. Import it again",
    "workspace_unavailable": "You no longer have access to this workspace",
}
FALLBACK = "The server could not finish this import. Try again"
STALE_PARTIAL = timedelta(minutes=2)
FAILED_SHOWN = timedelta(days=7)


def staging_of(settings: Settings) -> StagingStore | None:
    staging = StagingStore.for_root(settings.media_sources_path)
    if staging is not None and not staging.available():
        staging.ensure()
    return staging


# ------------------------------------------------------------------------------ requests


def _imports(workspace_id: uuid.UUID):
    return select(MediaUpload).where(
        MediaUpload.purpose == UploadPurpose.SOURCE, MediaUpload.workspace_id == workspace_id
    )


def get_import(session: Session, actor: Actor, import_id: uuid.UUID) -> MediaUpload:
    row = session.scalar(
        select(MediaUpload).where(
            MediaUpload.id == import_id,
            MediaUpload.organization_id == actor.organization_id,
            MediaUpload.purpose == UploadPurpose.SOURCE,
            MediaUpload.workspace_id.in_(workspaces.accessible_ids(actor)),
        )
    )
    if row is None:
        raise NotFoundError("Import not found")
    return row


def create(
    session: Session, identity: Identity, body: s.ImportCreate, *, settings: Settings
) -> MediaUpload:
    actor = Actor(identity.organization.id, identity.user_id, identity.role)
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    staging = staging_of(settings)
    if staging is None or not staging.available() or identity.user is None:
        raise UploadStorageUnavailableError("Importing is not set up on this server")
    limits = uploads.UploadLimits.from_settings(settings)
    try:
        safe_name = sanitize_filename(body.filename, set(settings.media_video_extensions))
    except ValueError as exc:
        raise UploadInvalidFileError(str(exc)) from exc
    if body.size > limits.max_file_bytes:
        raise UploadInvalidFileError(
            "The file is too large", details={"max_bytes": limits.max_file_bytes}
        )
    if body.item.category_id is not None:
        reup.product_category(session, actor.organization_id, body.item.category_id)
    if body.item.category_ai and not reup.ai_available(settings):
        raise reup.StudioError("AI categorising is not set up on this server")
    if body.item.target_account_id is not None:
        targets.page_for(session, actor.organization_id, body.item.target_account_id)
    if body.item.target_ai and not reup.ai_available(settings):
        raise reup.StudioError("AI is not set up on this server")
    _refuse_known_video(session, workspace.id, body.item)
    _drop_partials(session, actor, identity.user.id, workspace.id, body, staging)
    uploads.check_quotas(
        session, identity, staging, limits, body.size, purpose=UploadPurpose.SOURCE
    )
    staging_name = new_staging_name()
    try:
        staging.create(actor.organization_id, staging_name)
    except StorageError as exc:
        raise UploadStorageUnavailableError(str(exc)) from exc
    now = datetime.now(UTC)
    item = body.item.model_copy(update={"acquired_on": body.item.acquired_on or now.date()})
    row = MediaUpload(
        id=uuid.uuid4(),
        organization_id=actor.organization_id,
        purpose=UploadPurpose.SOURCE,
        workspace_id=workspace.id,
        source_item=item.model_dump(mode="json"),
        uploaded_by_user_id=identity.user.id,
        batch_id=body.batch_id,
        original_filename=body.filename[:255],
        safe_filename=safe_name,
        expected_size=body.size,
        client_sha256=body.sha256,
        chunk_bytes=limits.chunk_bytes,
        committed_offset=0,
        staging_name=staging_name,
        status=UploadStatus.CREATED,
        expires_at=now + timedelta(hours=limits.session_ttl_hours),
    )
    session.add(row)
    session.flush()
    return row


class SourceExistsError(ConflictError):
    code = "source_exists"


def _refuse_known_video(session: Session, workspace_id: uuid.UUID, item: s.ManifestItem) -> None:
    """A platform video this workspace already has is not uploaded again. Only this workspace
    is consulted; registration repeats the check for imports that race each other."""
    if not item.source_video_id:
        return
    platform = item.source_platform.strip().lower()
    if session.scalar(
        select(StudioAsset.id).where(
            StudioAsset.workspace_id == workspace_id,
            StudioAsset.source_platform == platform,
            StudioAsset.source_video_id == item.source_video_id,
        )
    ):
        raise SourceExistsError("This video is already in this workspace")


def _drop_partials(
    session: Session,
    actor: Actor,
    user_id: uuid.UUID,
    workspace_id: uuid.UUID,
    body: s.ImportCreate,
    staging: StagingStore,
) -> None:
    """The same file chosen again after an interruption replaces its own idle remainder, so
    reloading the page never uses up the upload slots."""
    rows = session.scalars(
        _imports(workspace_id).where(
            MediaUpload.uploaded_by_user_id == user_id,
            MediaUpload.original_filename == body.filename[:255],
            MediaUpload.expected_size == body.size,
            MediaUpload.status.in_(ACTIVE),
            func.coalesce(MediaUpload.last_chunk_at, MediaUpload.created_at)
            < func.now() - STALE_PARTIAL,
        )
    ).all()
    for row in rows:
        uploads.abort_upload(session, actor.organization_id, row.id, staging)


def complete(session: Session, identity: Identity, import_id: uuid.UUID) -> MediaUpload:
    actor = Actor(identity.organization.id, identity.user_id, identity.role)
    row = get_import(session, actor, import_id)
    uploads.authorize_access(identity, row)
    row, changed = uploads.complete_upload(
        session, actor.organization_id, row.id, now=datetime.now(UTC)
    )
    if changed:
        record_audit(
            session,
            organization_id=actor.organization_id,
            identity=identity,
            action="reup.import_received",
            entity_type="media_upload",
            entity_id=row.id,
            data={"size": row.expected_size, "workspace_id": str(row.workspace_id)},
        )
    return row


def list_imports(
    session: Session,
    actor: Actor,
    workspace_id: uuid.UUID,
    *,
    state: s.ImportState | None,
    batch_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> tuple[list[MediaUpload], int]:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    stmt = _imports(workspace.id).where(MediaUpload.status != UploadStatus.ABORTED)
    if batch_id is not None:
        stmt = stmt.where(MediaUpload.batch_id == batch_id)
    if state is not None:
        stmt = stmt.where(MediaUpload.status.in_(STATES[state]))
    if state == "failed":
        stmt = stmt.where(_recent())
    total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = session.scalars(
        stmt.order_by(MediaUpload.created_at.desc(), MediaUpload.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


STATES: dict[str, tuple[UploadStatus, ...]] = {
    "uploading": ACTIVE,
    "processing": WORKING,
    "imported": (UploadStatus.COMPLETED,),
    "duplicate": (UploadStatus.DUPLICATE,),
    "failed": LOST,
}


def _recent():
    """Failures nobody came back to stop asking for attention."""
    return MediaUpload.created_at > func.now() - FAILED_SHOWN


def state_of(row: MediaUpload) -> s.ImportState:
    for state, statuses in STATES.items():
        if row.status in statuses:
            return state  # type: ignore[return-value]
    return "failed"


def can_retry(row: MediaUpload) -> bool:
    return row.status == UploadStatus.FAILED and row.failure_code in RETRYABLE


def message_of(row: MediaUpload) -> str | None:
    state = state_of(row)
    if state == "duplicate":
        return "Already in this workspace"
    if state == "failed":
        return MESSAGES.get(row.failure_code or "", FALLBACK)
    return None


def responses(session: Session, rows: list[MediaUpload]) -> list[s.ImportResponse]:
    media = {r.media_asset_id or r.duplicate_of_asset_id for r in rows} - {None}
    ids = {
        row[0]: row[1]
        for row in session.execute(
            select(StudioAsset.media_asset_id, StudioAsset.id).where(
                StudioAsset.media_asset_id.in_(media)
            )
        )
    }
    return [
        s.ImportResponse(
            id=r.id,
            status=r.status,
            chunk_bytes=r.chunk_bytes,
            committed_offset=r.committed_offset,
            expected_size=r.expected_size,
            original_filename=r.original_filename,
            batch_id=r.batch_id,
            state=state_of(r),
            message=message_of(r),
            can_retry=can_retry(r),
            source_id=ids.get(r.media_asset_id or r.duplicate_of_asset_id),
            created_at=r.created_at,
        )
        for r in rows
    ]


def summary(
    session: Session, actor: Actor, workspace_id: uuid.UUID, *, settings: Settings
) -> s.ImportSummary:
    workspace = workspaces.get_workspace(session, actor, workspace_id)
    staging = staging_of(settings)

    def count(*conditions):
        return func.count().filter(and_(*conditions))

    counts = session.execute(
        select(
            *(count(MediaUpload.status.in_(STATES[name])) for name in STATES if name != "failed"),
            count(MediaUpload.status.in_(LOST), _recent()),
            count(
                MediaUpload.status == UploadStatus.FAILED,
                MediaUpload.failure_code.in_(RETRYABLE),
                _recent(),
            ),
        ).where(
            MediaUpload.purpose == UploadPurpose.SOURCE, MediaUpload.workspace_id == workspace.id
        )
    ).one()
    waiting = (StudioProcessingStatus.QUEUED, StudioProcessingStatus.PROCESSING)
    sources = session.execute(
        select(
            func.count(),
            count(StudioAsset.processing_status.in_(waiting)),
            count(StudioAsset.classified_at.is_(None)),
            count(StudioAsset.processing_status == StudioProcessingStatus.FAILED),
        ).where(StudioAsset.workspace_id == workspace.id, StudioAsset.source_platform.is_not(None))
    ).one()
    return s.ImportSummary(
        can_import=staging is not None and staging.available(),
        max_file_bytes=settings.upload_max_file_bytes,
        allowed_extensions=list(settings.media_video_extensions),
        uploading=counts[0],
        processing=counts[1],
        imported=counts[2],
        duplicate=counts[3],
        failed=counts[4] + sources[3],
        retryable=counts[5] + sources[3],
        preparing=sources[1],
        unclassified=sources[2],
        sources=sources[0],
    )


def retry(
    session: Session, identity: Identity, body: s.RetryRequest, *, settings: Settings
) -> s.RetryResult:
    """Try failed items again. Finished items are never touched."""
    actor = Actor(identity.organization.id, identity.user_id, identity.role)
    workspace = workspaces.get_workspace(session, actor, body.workspace_id)
    everything = not body.import_ids and not body.source_ids
    retried = 0
    imports = _imports(workspace.id).where(
        MediaUpload.status == UploadStatus.FAILED, MediaUpload.failure_code.in_(RETRYABLE)
    )
    if not everything:
        imports = imports.where(MediaUpload.id.in_(body.import_ids))
    for row in session.scalars(imports.limit(500).with_for_update(skip_locked=True)).all():
        retried += _retry_import(session, row)
    sources = select(StudioAsset).where(
        StudioAsset.workspace_id == workspace.id,
        StudioAsset.source_platform.is_not(None),
        StudioAsset.processing_status == StudioProcessingStatus.FAILED,
    )
    if not everything:
        sources = sources.where(StudioAsset.id.in_(body.source_ids))
    for row in session.scalars(sources.limit(500)).all():
        _, queued = ingest.enqueue(session, row, max_attempts=settings.studio_job_max_attempts)
        retried += queued
    asked = len(set(body.import_ids)) + len(set(body.source_ids))
    record_audit(
        session,
        organization_id=actor.organization_id,
        identity=identity,
        action="reup.retried",
        entity_type="workspace",
        entity_id=workspace.id,
        data={"retried": retried, "all": everything},
    )
    return s.RetryResult(retried=retried, skipped=0 if everything else max(0, asked - retried))


def _retry_import(session: Session, row: MediaUpload) -> int:
    try:
        with session.begin_nested():
            # Where it stopped: a recorded destination is checked first, never written twice.
            row.status = (
                UploadStatus.FINALIZING if row.final_relative_path else UploadStatus.UPLOADED
            )
            row.finalize_attempts = 0
            row.failure_code = row.failure_detail = None
            row.completed_at = row.lease_until = None
            session.flush()
    except IntegrityError:
        session.refresh(row)  # the same video arrived meanwhile
        row.status = UploadStatus.DUPLICATE
        row.failure_code = "duplicate_content"
        row.duplicate_of_asset_id = session.scalar(
            select(StudioAsset.media_asset_id).where(
                StudioAsset.workspace_id == row.workspace_id,
                StudioAsset.content_hash == row.verified_sha256,
            )
        )
        session.flush()
        return 0
    return 1


# ------------------------------------------------------------------------------- worker


class SourceImporter(Finalizer):
    """The editor uploads' finalizer, for sources."""

    purpose: ClassVar[UploadPurpose] = UploadPurpose.SOURCE

    def _enabled(self) -> bool:
        return self.settings.media_sources_writable

    def _binding(self) -> RootBinding | None:
        return self.registry.get("sources")

    def _stores(
        self, organization_id: uuid.UUID
    ) -> tuple[Path, MediaRoot, StagingStore, ReadyStore]:
        binding = self._binding()
        if binding is None or not binding.path.is_dir():
            raise RetryableError("the sources folder is not available")
        staging = StagingStore.for_root(binding.path)
        if staging is None or not os.access(binding.path, os.W_OK):
            raise RetryableError("the sources folder is not writable")
        roots = self.registry.ensure_db_roots(self.session, organization_id)
        # Files lie directly under the root: <workspace>/<year>/<month>.
        return binding.path, roots["sources"], staging, ReadyStore(binding.path)

    def _folders(self, upload: MediaUpload, now: datetime) -> list[str]:
        return [str(upload.workspace_id), now.strftime("%Y"), now.strftime("%m")]

    def _relative(self, folders: list[str], filename: str) -> str:
        return "/".join([*folders, filename])

    def _recorded_folders(self, relative_path: str) -> tuple[list[str], str]:
        parts = relative_path.split("/")
        return parts[:-1], parts[-1]

    def _item(self, upload: MediaUpload) -> s.ManifestItem:
        return s.ManifestItem.model_validate(upload.source_item)

    def _existing(
        self, upload: MediaUpload, size: int, fingerprint: str, content_hash: str
    ) -> uuid.UUID | None:
        item = self._item(upload)
        same = [StudioAsset.content_hash == content_hash]
        if item.source_video_id is not None:
            same.append(
                and_(
                    StudioAsset.source_platform == item.source_platform,
                    StudioAsset.source_video_id == item.source_video_id,
                )
            )
        return self.session.scalar(
            select(StudioAsset.media_asset_id)
            .where(
                StudioAsset.workspace_id == upload.workspace_id,
                StudioAsset.source_platform.is_not(None),
                or_(*same),
            )
            .limit(1)
        )

    def _actor(self, upload: MediaUpload) -> Actor:
        role = self.session.scalar(
            select(OrganizationMembership.role).where(
                OrganizationMembership.organization_id == upload.organization_id,
                OrganizationMembership.user_id == upload.uploaded_by_user_id,
            )
        )
        if role is None:
            raise FinalizationFailedError("workspace_unavailable", "uploader left")
        return Actor(upload.organization_id, upload.uploaded_by_user_id, role)

    def _register(
        self, upload: MediaUpload, root_row: MediaRoot, staging: StagingStore, now: datetime
    ) -> Outcome:
        item = self._item(upload)
        actor = self._actor(upload)
        try:
            workspaces.get_workspace(self.session, actor, upload.workspace_id)
        except NotFoundError as exc:
            raise FinalizationFailedError("workspace_unavailable", "access withdrawn") from exc
        try:
            row, _ = reup.register_source(
                self.session,
                actor,
                upload.workspace_id,
                s.SourceRegistration(
                    relative_path=upload.final_relative_path or "",
                    import_batch=str(upload.batch_id) if upload.batch_id else None,
                    sha256=upload.verified_sha256,
                    **item.model_dump(exclude={"manifest"}),
                ),
                settings=self.settings,
                registry=self.registry,
                title=upload.safe_filename,
                verified_sha256=upload.verified_sha256,
            )
        except reup.DuplicateSourceError as exc:
            twin = self.session.get(StudioAsset, uuid.UUID(exc.details["studio_asset_id"]))
            return self._duplicate(upload, twin.media_asset_id if twin else None, staging, now)
        except AppError as exc:
            raise FinalizationFailedError("import_failed", exc.message) from exc
        ingest.enqueue(self.session, row, max_attempts=self.settings.studio_job_max_attempts)
        # S1.2: with the switch on, the import itself asks for the Vietnamese version.
        localize.on_import(self.session, self.settings, row)
        upload.status = UploadStatus.COMPLETED
        upload.media_asset_id = row.media_asset_id
        upload.completed_at = now
        upload.lease_until = None
        upload.failure_code = upload.failure_detail = None
        record_audit(
            self.session,
            organization_id=upload.organization_id,
            identity=None,
            action="reup.imported",
            entity_type="media_upload",
            entity_id=upload.id,
            data={
                "studio_asset_id": str(row.id),
                "uploaded_by_user_id": str(upload.uploaded_by_user_id),
                "batch_id": str(upload.batch_id) if upload.batch_id else None,
            },
        )
        self.session.commit()
        return Outcome(
            upload_id=upload.id, status=UploadStatus.COMPLETED, media_asset_id=row.media_asset_id
        )
