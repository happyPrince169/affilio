"""Finish video deletions an admin requested (Videos > Delete).

The API only marks the video (`deletion_requested_at`), because only the worker may write in the
uploads root. Here, one video per call: re-check it is still unused, remove the files AFFILIO owns
(uploads, thumbnails, exports; never originals, proxies or the shared FINAL folder) through each
root's traversal guard, then delete the row. Files already gone are fine; any other file error
leaves the request in place for the next round.
"""

from __future__ import annotations

import structlog
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from affilio.core.audit import record_audit
from affilio.core.enums import MediaRootKind
from affilio.modules.media.models import MediaAsset, MediaFileVariant
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.publishing import service as publishing_service

log = structlog.get_logger("affilio.worker.deletions")

OWNED_KINDS = frozenset({MediaRootKind.UPLOAD, MediaRootKind.THUMBNAIL, MediaRootKind.EXPORT})


def process_next(session_factory, registry: MediaRootRegistry) -> bool:
    """Complete one requested deletion. Returns True if one was handled."""
    with session_factory() as session:
        asset = session.scalar(
            select(MediaAsset)
            .options(selectinload(MediaAsset.variants).selectinload(MediaFileVariant.root))
            .where(MediaAsset.deletion_requested_at.is_not(None))
            .order_by(MediaAsset.deletion_requested_at)
            .limit(1)
            .with_for_update(skip_locked=True, of=MediaAsset)
        )
        if asset is None:
            return False
        if publishing_service.video_usage(session, asset.organization_id, asset.id):
            # Used since the request (should not happen: the API refuses used videos).
            asset.deletion_requested_at = None
            asset.deletion_requested_by = None
            session.commit()
            log.warning("media.delete_cancelled_in_use", asset_id=str(asset.id))
            return True
        removed: list[str] = []
        for variant in asset.variants:
            binding = registry.binding_for(variant)
            if binding is None or binding.kind not in OWNED_KINDS:
                continue  # read-only roots are never touched; their rows go with the asset
            if not binding.is_writable_kind or not binding.availability().writable:
                session.rollback()
                log.warning("media.delete_root_not_writable", root=binding.key)
                return False
            try:
                path = binding.resolve(variant.relative_path)
                path.unlink(missing_ok=True)
            except OSError as exc:
                session.rollback()
                log.error("media.delete_file_failed", asset_id=str(asset.id), error=str(exc))
                return False
            removed.append(f"{binding.key}:{variant.relative_path}")
        title, organization_id, asset_id = asset.title, asset.organization_id, asset.id
        session.delete(asset)
        record_audit(
            session,
            organization_id=organization_id,
            identity=None,
            action="media.deleted",
            entity_type="media_asset",
            entity_id=asset_id,
            data={"title": title, "files_removed": removed},
        )
        session.commit()
        log.info("media.deleted", asset_id=str(asset_id), files=len(removed))
        return True
