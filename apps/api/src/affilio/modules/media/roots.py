"""Logical media roots.

A root is a (key, kind, access, path) binding. Keys and kinds are stored in `media_roots`;
the PATH comes from settings at runtime so the database never contains host-specific paths
and the same database works on the Ubuntu workstation and inside the Synology container.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from affilio.core.config import Settings
from affilio.core.enums import MediaRootAccess, MediaRootKind
from affilio.modules.media.errors import InvalidMediaPathError, MediaRootNotConfiguredError
from affilio.modules.media.models import MediaFileVariant, MediaRoot

ROOT_KEYS: dict[str, tuple[MediaRootKind, MediaRootAccess, str]] = {
    "originals": (MediaRootKind.ORIGINAL, MediaRootAccess.READ_ONLY, "Original videos"),
    "proxies": (MediaRootKind.PROXY, MediaRootAccess.READ_ONLY, "Proxy videos"),
    "finals": (MediaRootKind.FINAL, MediaRootAccess.READ_ONLY, "Final videos (legacy, handoff)"),
    "uploads": (MediaRootKind.UPLOAD, MediaRootAccess.READ_WRITE, "AFFILIO uploads (finals)"),
    "thumbnails": (MediaRootKind.THUMBNAIL, MediaRootAccess.READ_WRITE, "Generated thumbnails"),
    "exports": (MediaRootKind.EXPORT, MediaRootAccess.READ_WRITE, "Publish-ready exports"),
    "sources": (MediaRootKind.SOURCE, MediaRootAccess.READ_ONLY, "External sources (Reup)"),
    "studio": (MediaRootKind.WORKING, MediaRootAccess.READ_WRITE, "Studio working copies"),
}

OPTIONAL_ROOT_KEYS = frozenset({"studio", "sources"})
_MAX_RELATIVE_PATH = 1024
# Roots whose files are finals (asset_kind final, handoff review). `finals` is the legacy tree
# classified by its folders; `uploads` is application-managed and classified from the database.
FINAL_KINDS: frozenset[MediaRootKind] = frozenset({MediaRootKind.FINAL, MediaRootKind.UPLOAD})
# Only the legacy trees are walked by scans; the uploads root is written by the finalizer only.
SCANNABLE_KINDS: frozenset[MediaRootKind] = frozenset({MediaRootKind.ORIGINAL, MediaRootKind.FINAL})
# Keys a scan may target (`originals`, `finals`); proxies are variants, never scanned.
SCANNABLE_ROOT_KEYS: tuple[str, ...] = tuple(
    key for key, spec in ROOT_KEYS.items() if spec[0] in SCANNABLE_KINDS
)


@dataclass(frozen=True, slots=True)
class RootAvailability:
    exists: bool
    readable: bool
    writable: bool


@dataclass(frozen=True, slots=True)
class RootBinding:
    key: str
    kind: MediaRootKind
    access: MediaRootAccess
    path: Path  # absolute, as configured (not necessarily existing)

    @property
    def is_writable_kind(self) -> bool:
        return self.access == MediaRootAccess.READ_WRITE

    def availability(self) -> RootAvailability:
        exists = self.path.is_dir()
        readable = exists and os.access(self.path, os.R_OK | os.X_OK)
        writable = exists and self.is_writable_kind and os.access(self.path, os.W_OK)
        return RootAvailability(exists=exists, readable=readable, writable=writable)

    def resolve(self, relative_path: str) -> Path:
        """Join a stored relative path onto the root, refusing anything that escapes it."""
        normalized = normalize_relative_path(relative_path)
        real_root = Path(os.path.realpath(self.path))
        candidate = Path(os.path.realpath(real_root / normalized))
        if candidate != real_root and real_root not in candidate.parents:
            msg = "Path escapes its media root"
            raise InvalidMediaPathError(msg)
        return candidate

    def relative_to_root(self, absolute: Path) -> str:
        real_root = Path(os.path.realpath(self.path))
        try:
            rel = Path(os.path.realpath(absolute)).relative_to(real_root)
        except ValueError as exc:
            msg = "Path is outside its media root"
            raise InvalidMediaPathError(msg) from exc
        return rel.as_posix()


def normalize_relative_path(value: str) -> str:
    """Validate a POSIX relative path: no absolute, no `..`, no empty/dot segments, bounded."""
    if not isinstance(value, str) or not value or len(value) > _MAX_RELATIVE_PATH:
        msg = "Relative path is empty or too long"
        raise InvalidMediaPathError(msg)
    if "\x00" in value or value.startswith(("/", "\\")) or "\\" in value:
        msg = "Relative path must be a POSIX relative path"
        raise InvalidMediaPathError(msg)
    parts = PurePosixPath(value).parts
    if not parts or any(part in {"..", ".", ""} for part in parts):
        msg = "Relative path contains forbidden segments"
        raise InvalidMediaPathError(msg)
    return PurePosixPath(*parts).as_posix()


class MediaRootRegistry:
    """Resolves root keys to bindings. Built from settings or explicitly (tests)."""

    def __init__(self, bindings: dict[str, RootBinding]) -> None:
        self._bindings = dict(bindings)

    @classmethod
    def from_paths(
        cls,
        *,
        originals: Path | None = None,
        proxies: Path | None = None,
        finals: Path | None = None,
        uploads: Path | None = None,
        thumbnails: Path | None = None,
        exports: Path | None = None,
        studio: Path | None = None,
        sources: Path | None = None,
    ) -> MediaRootRegistry:
        provided = {
            "originals": originals,
            "proxies": proxies,
            "finals": finals,
            "uploads": uploads,
            "thumbnails": thumbnails,
            "exports": exports,
            "studio": studio,
            "sources": sources,
        }
        bindings: dict[str, RootBinding] = {}
        for key, path in provided.items():
            if path is None:
                continue
            kind, access, _ = ROOT_KEYS[key]
            bindings[key] = RootBinding(key=key, kind=kind, access=access, path=Path(path))
        return cls(bindings)

    @classmethod
    def from_settings(cls, settings: Settings) -> MediaRootRegistry:
        return cls.from_paths(
            originals=settings.media_originals_path,
            proxies=settings.media_proxies_path,
            finals=settings.media_finals_path,
            uploads=settings.media_uploads_path,
            thumbnails=settings.media_thumbnails_path,
            exports=settings.media_exports_path,
            studio=settings.media_studio_path,
            sources=settings.media_sources_path,
        )

    def get(self, key: str) -> RootBinding | None:
        return self._bindings.get(key)

    def keys(self) -> list[str]:
        return list(ROOT_KEYS)

    @property
    def originals(self) -> RootBinding | None:
        return self._bindings.get("originals")

    @property
    def proxies(self) -> RootBinding | None:
        return self._bindings.get("proxies")

    @property
    def finals(self) -> RootBinding | None:
        return self._bindings.get("finals")

    @property
    def uploads(self) -> RootBinding | None:
        return self._bindings.get("uploads")

    @property
    def thumbnails(self) -> RootBinding | None:
        return self._bindings.get("thumbnails")

    # -- unified resolver (fast track F1) ------------------------------------------------
    def binding_for(self, variant: MediaFileVariant) -> RootBinding | None:
        """Binding of the root a stored variant belongs to, whatever its kind: a legacy final
        under `finals`, an uploaded final under `uploads`, footage under `originals`, …"""
        return self._bindings.get(variant.root.key)

    def resolve_variant(self, variant: MediaFileVariant) -> Path:
        """Absolute path of a stored variant through its root's traversal guard. Raises
        `MediaRootNotConfiguredError` when that root has no path in this process, and
        `InvalidMediaPathError` when the stored relative path would escape it. Every reader
        of media bytes (previews, thumbnails, exports, publishing, duplicate confirmation)
        goes through here, so both storage roots are served by one code path."""
        binding = self.binding_for(variant)
        if binding is None:
            raise MediaRootNotConfiguredError(
                f"Media root '{variant.root.key}' has no path configured in this process"
            )
        return binding.resolve(variant.relative_path)

    @property
    def exports(self) -> RootBinding | None:
        return self._bindings.get("exports")

    @property
    def studio(self) -> RootBinding | None:
        return self._bindings.get("studio")

    def ensure_db_roots(self, session: Session, organization_id: uuid.UUID) -> dict[str, MediaRoot]:
        """Make sure a `media_roots` row exists for every known key (configured or not), except
        the optional roots."""

        def load() -> dict[str, MediaRoot]:
            return {
                root.key: root
                for root in session.scalars(
                    select(MediaRoot).where(MediaRoot.organization_id == organization_id)
                )
            }

        existing = load()
        missing = [
            key
            for key in ROOT_KEYS
            # No row for an optional root until it is configured: older code can still run.
            if key not in existing and not (key in OPTIONAL_ROOT_KEYS and self.get(key) is None)
        ]
        if not missing:
            return existing
        for key in missing:
            kind, access, name = ROOT_KEYS[key]
            # Two processes may do this at once, the first time: the second finds the row.
            session.execute(
                insert(MediaRoot)
                .values(
                    organization_id=organization_id,
                    key=key,
                    kind=kind,
                    access=access,
                    name=name,
                    scan_enabled=kind in SCANNABLE_KINDS,
                )
                .on_conflict_do_nothing(index_elements=["organization_id", "key"])
            )
        existing = load()
        return existing
