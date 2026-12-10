"""Getting media to the machine that processes it, and results back (dedicated worker).

A dedicated worker reads the NAS through authenticated network mounts and works on a local SSD:
inputs are copied and verified, outputs are finished locally, copied under a temporary name,
read back, and renamed. Without a scratch folder everything happens in place, as on the NAS.

Nothing here opens a file under the originals or proxies roots for writing.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from affilio.core.config import Settings
from affilio.modules.media.roots import MediaRootRegistry

CHUNK = 4 * 1024 * 1024
NETWORK_FILESYSTEMS = frozenset({"cifs", "smb3", "nfs", "nfs4"})
MARKER = ".affilio-studio-root"
_JOB_DIR = re.compile(r"^studio-job-([0-9a-f]{32})$")
Beat = Callable[[], None]


class TransferError(Exception):
    """A copy did not arrive intact. Always worth another try."""


# ------------------------------------------------------------------------------- mounts


@dataclass(frozen=True, slots=True)
class Mount:
    point: str
    filesystem: str
    read_only: bool


def _unescape(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def parse_mountinfo(lines: Iterable[str]) -> list[Mount]:
    mounts = []
    for line in lines:
        left, separator, right = line.rstrip("\n").partition(" - ")
        fields, source = left.split(" "), right.split(" ")
        if not separator or len(fields) < 6 or len(source) < 3:
            continue
        options = {*fields[5].split(","), *source[2].split(",")}
        mounts.append(Mount(_unescape(fields[4]), source[0], "ro" in options))
    return mounts


def current_mounts() -> list[Mount]:
    with Path("/proc/self/mountinfo").open() as handle:
        return parse_mountinfo(handle)


def mount_of(path: Path, mounts: list[Mount]) -> Mount | None:
    """The mount a path lives on (the last, deepest one)."""
    target, best = os.path.realpath(path), None
    for mount in mounts:
        inside = mount.point == "/" or target == mount.point or target.startswith(f"{mount.point}/")
        if inside and (best is None or len(mount.point) >= len(best.point)):
            best = mount
    return best


def problem(
    settings: Settings, registry: MediaRootRegistry, *, mounts: list[Mount] | None = None
) -> str | None:
    """Why this machine must not start (or must suspend) work on the shared storage. A dropped
    mount leaves an ordinary empty folder behind: never mistake it for the storage."""
    originals, studio = registry.originals, registry.studio
    # Something to read and the Studio folder to write: footage (originals), Reup sources, or
    # both. A machine that only localizes and renders mounts no footage at all.
    if studio is None or (originals is None and registry.get("sources") is None):
        return "roots_not_configured"
    if not settings.studio_dedicated:
        return None
    try:
        mounts = current_mounts() if mounts is None else mounts
        for binding in (originals, registry.proxies, registry.get("sources"), studio):
            if binding is None:
                continue
            mount = mount_of(binding.path, mounts)
            if mount is None or mount.filesystem not in NETWORK_FILESYSTEMS:
                return f"{binding.key}_not_mounted"
            if binding is not studio and not mount.read_only:
                return f"{binding.key}_mounted_writable"
            if not binding.availability().readable:
                return f"{binding.key}_not_readable"
        if not (studio.path / MARKER).is_file():
            return "studio_marker_missing"
        if not os.access(studio.path, os.W_OK):
            return "studio_not_writable"
    except OSError:
        return "storage_error"
    return None


def scratch_problem(settings: Settings, *, mounts: list[Mount] | None = None) -> str | None:
    scratch = settings.studio_scratch_path
    if scratch is None:
        return "scratch_not_configured" if settings.studio_dedicated else None
    try:
        scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        mount = mount_of(scratch, current_mounts() if mounts is None else mounts)
    except OSError:
        return "scratch_not_writable"
    if mount is not None and mount.filesystem in NETWORK_FILESYSTEMS:
        return "scratch_is_remote"
    if not os.access(scratch, os.W_OK):
        return "scratch_not_writable"
    if shutil.disk_usage(scratch).free < settings.studio_min_free_bytes:
        return "scratch_full"
    return None


# ------------------------------------------------------------------------------ copying


def sha256(path: Path, beat: Beat) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            digest.update(chunk)
            beat()
    return digest.hexdigest()


def _copy(source: Path, target: Path, beat: Beat) -> str:
    """Copy and flush to disk; the SHA-256 of what was read."""
    digest = hashlib.sha256()
    with source.open("rb") as reader, target.open("xb") as writer:
        while chunk := reader.read(CHUNK):
            digest.update(chunk)
            writer.write(chunk)
            beat()
        writer.flush()
        os.fsync(writer.fileno())
        # Make a read-back come from the disk or the server, not from this machine's cache.
        if hasattr(os, "posix_fadvise"):
            os.posix_fadvise(writer.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
    return digest.hexdigest()


class Scratch:
    """One job's private folder on the local disk."""

    def __init__(self, base: Path, job_id: uuid.UUID) -> None:
        self.folder = base / f"studio-job-{job_id.hex}"
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)

    def fetch(
        self, source: Path, identity: dict[str, Any], expected: str | None, beat: Beat
    ) -> tuple[Path, str, bool]:
        """(local copy, SHA-256, copied now). A complete earlier copy of the same file is used
        again after it was hashed again; a partial one is thrown away."""
        target = self.folder / f"input{source.suffix.lower()}"
        note = self.folder / "input.json"
        try:
            known = json.loads(note.read_text())
        except (OSError, ValueError):
            known = {}
        if (
            known.get("identity") == identity
            and target.is_file()
            and target.stat().st_size == identity["size"]
            and (expected is None or expected == known.get("sha256"))
            and sha256(target, beat) == known.get("sha256")
        ):
            return target, known["sha256"], False
        note.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        free = shutil.disk_usage(self.folder).free
        if free < identity["size"] * 1.3:
            raise TransferError("Not enough local scratch space for this file")
        part = target.with_name(f"{target.name}.part")
        part.unlink(missing_ok=True)
        digest = _copy(source, part, beat)
        if part.stat().st_size != identity["size"]:
            raise TransferError("The copied file has the wrong size")
        if sha256(part, beat) != digest or (expected is not None and digest != expected):
            raise TransferError("The copied file does not match its checksum")
        os.replace(part, target)
        note.write_text(json.dumps({"identity": identity, "sha256": digest}))
        return target, digest, True

    def remove(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


def sweep(base: Path, keep: Callable[[uuid.UUID], bool]) -> int:
    """Remove scratch folders of jobs this machine no longer works on. Touches nothing but
    this module's own `studio-job-…` folders."""
    removed = 0
    for entry in base.iterdir() if base.is_dir() else ():
        match = _JOB_DIR.match(entry.name)
        if match and entry.is_dir() and not entry.is_symlink() and not keep(uuid.UUID(match[1])):
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
    return removed


def publish(
    local: Path, target: Path, digest: str, *, token: str, still_ours: Beat, beat: Beat
) -> None:
    """Put a finished file on the storage under its final name, complete or not at all.

    `target` names its content, so a file of that name is either ours or identical: nothing
    is ever overwritten with something else."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and sha256(target, beat) == digest:
        return
    tmp = target.with_name(f".{target.name}.{token}.tmp")
    tmp.unlink(missing_ok=True)
    try:
        _copy(local, tmp, beat)
        if sha256(tmp, beat) != digest:
            raise TransferError("The published file does not match its checksum")
        still_ours()
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    if target.stat().st_size != local.stat().st_size:
        raise TransferError("The published file has the wrong size")
