"""Lineage and usage confirmation of finals made from external sources (Reup R0A-1).

`problem` is the only question publishing and export code asks. It reads the database every
time and refuses whatever it cannot make sense of:

- no lineage: an ordinary final, nothing to ask (all finals before Reup);
- a client workspace anywhere in the chain: not publishable in R0;
- a third-party or unknown source: a person must have confirmed this exact lineage.

A confirmation belongs to one final and one lineage fingerprint (source ids and their classes).
Adding, removing or reclassifying a source changes the fingerprint and so needs a new one;
retries, other Pages and later exports do not. It records what an operator stated about checks
made outside AFFILIO and proves nothing about permission.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from affilio.core.audit import record_audit
from affilio.core.enums import (
    HandoffStatus,
    LineageMethod,
    MediaAssetKind,
    MediaVariantKind,
    SourceClass,
    UsageContext,
    WorkspaceType,
)
from affilio.core.errors import AppError, NotFoundError
from affilio.modules.identity.models import Workspace
from affilio.modules.identity.workspaces import client_workspace_ids
from affilio.modules.media.models import (
    MediaAsset,
    MediaFileVariant,
    MediaFinalSource,
    MediaUpload,
    MediaUsageConfirmation,
)

STATEMENT = "I confirm that I have verified the necessary usage permissions outside AFFILIO."
NEEDS_CONFIRMATION = frozenset({SourceClass.THIRD_PARTY, SourceClass.UNKNOWN})
_PREFETCH = "usage_problems"


class UsageBlockedError(AppError):
    status_code = 409
    code = "usage_blocked"


class LineageInvalidError(AppError):
    status_code = 422
    code = "lineage_invalid"


class LineageChangedError(AppError):
    status_code = 409
    code = "lineage_changed"


@dataclass(frozen=True, slots=True)
class Problem:
    code: str
    message: str


REQUIRED = Problem(
    "usage_confirmation_required",
    "An operator must confirm that usage of this video's sources was verified outside AFFILIO",
)
RESTRICTED = Problem(
    "usage_restricted", "This video or its source material cannot be published from AFFILIO"
)
INCONSISTENT = Problem(
    "usage_lineage_inconsistent", "This video's source records are inconsistent; correct them first"
)


@dataclass(frozen=True, slots=True)
class SourceRef:
    asset_id: uuid.UUID
    kind: MediaAssetKind
    source_class: SourceClass | None
    workspace_id: uuid.UUID | None
    workspace_type: WorkspaceType | None
    method: LineageMethod


def fingerprint(final_id: uuid.UUID, sources: Iterable[SourceRef]) -> str:
    parts = sorted(f"{s.asset_id}:{s.source_class or '-'}" for s in sources)
    return hashlib.sha256("|".join(["lineage-v1", str(final_id), *parts]).encode()).hexdigest()


def lineages(session: Session, final_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list[SourceRef]]:
    result: dict[uuid.UUID, list[SourceRef]] = {}
    rows = session.execute(
        select(
            MediaFinalSource.final_asset_id,
            MediaAsset.id,
            MediaAsset.asset_kind,
            MediaAsset.source_class,
            MediaAsset.workspace_id,
            Workspace.type,
            MediaFinalSource.method,
        )
        .join(MediaAsset, MediaAsset.id == MediaFinalSource.source_asset_id)
        .outerjoin(Workspace, Workspace.id == MediaAsset.workspace_id)
        .where(MediaFinalSource.final_asset_id.in_(list(final_ids)))
    )
    for row in rows:
        result.setdefault(row[0], []).append(SourceRef(*row[1:]))
    return result


def lineage(session: Session, final_id: uuid.UUID) -> list[SourceRef]:
    return sorted(lineages(session, [final_id]).get(final_id, []), key=lambda s: str(s.asset_id))


def needs_confirmation(sources: Iterable[SourceRef]) -> bool:
    return any(s.source_class in NEEDS_CONFIRMATION for s in sources)


def problems(session: Session, final_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Problem | None]:
    """The obstacle of each final, None when there is none. Always from the database."""
    ids = list(dict.fromkeys(final_ids))
    if not ids:
        return {}
    chains = lineages(session, ids)
    own = {
        row[0]: row[1]
        for row in session.execute(
            select(MediaAsset.id, Workspace.type)
            .outerjoin(Workspace, Workspace.id == MediaAsset.workspace_id)
            .where(MediaAsset.id.in_(ids))
        )
    }
    prints = {i: fingerprint(i, chain) for i, chain in chains.items() if needs_confirmation(chain)}
    confirmed: set[tuple[uuid.UUID, str]] = set()
    if prints:
        confirmed = {
            (row[0], row[1])
            for row in session.execute(
                select(
                    MediaUsageConfirmation.final_asset_id,
                    MediaUsageConfirmation.lineage_fingerprint,
                ).where(
                    MediaUsageConfirmation.final_asset_id.in_(list(prints)),
                    MediaUsageConfirmation.confirmed_by_user_id.is_not(None),
                )
            )
        }

    def check(final_id: uuid.UUID) -> Problem | None:
        if final_id not in own:
            return INCONSISTENT  # the final itself is gone
        chain = chains.get(final_id, [])
        types = {own[final_id], *(s.workspace_type for s in chain)}
        if WorkspaceType.CLIENT in types:
            return RESTRICTED
        if any(
            s.kind != MediaAssetKind.SOURCE
            or s.source_class not in set(SourceClass)
            or s.workspace_id is None
            for s in chain
        ):
            return INCONSISTENT
        if len({s.workspace_id for s in chain}) > 1:
            return INCONSISTENT
        if final_id in prints and (final_id, prints[final_id]) not in confirmed:
            return REQUIRED
        return None

    return {i: check(i) for i in ids}


def problem(session: Session, final_id: uuid.UUID) -> Problem | None:
    return problems(session, [final_id])[final_id]


def require(session: Session, final_id: uuid.UUID) -> None:
    found = problem(session, final_id)
    if found is not None:
        raise UsageBlockedError(
            found.message, code=found.code, details={"media_asset_id": str(final_id)}
        )


@contextmanager
def prefetched(session: Session, final_ids: Iterable[uuid.UUID]) -> Iterator[None]:
    """For rendering lists only: one query for all rows instead of one per row."""
    session.info[_PREFETCH] = problems(session, final_ids)
    try:
        yield
    finally:
        session.info.pop(_PREFETCH, None)


def problem_for_display(session: Session, final_id: uuid.UUID) -> Problem | None:
    known = session.info.get(_PREFETCH, {})
    return known[final_id] if final_id in known else problem(session, final_id)


# ----------------------------------------------------------------------------- changes


def lock_final(session: Session, final_id: uuid.UUID, *, share: bool = False) -> MediaAsset:
    asset = session.scalar(
        select(MediaAsset)
        .where(MediaAsset.id == final_id)
        .with_for_update(of=MediaAsset, read=share)
    )
    if asset is None or asset.asset_kind != MediaAssetKind.FINAL:
        raise NotFoundError("Final video not found")
    return asset


def check_sources(
    session: Session, organization_id: uuid.UUID, source_ids: Iterable[uuid.UUID]
) -> list[MediaAsset]:
    """The sources, all of one workspace. The caller has checked access to that workspace."""
    ids = list(dict.fromkeys(source_ids))
    found = list(
        session.scalars(
            select(MediaAsset).where(
                MediaAsset.organization_id == organization_id,
                MediaAsset.id.in_(ids),
                MediaAsset.asset_kind == MediaAssetKind.SOURCE,
            )
        )
    )
    if len(found) != len(ids):
        raise NotFoundError("Source not found")
    if len({s.workspace_id for s in found}) > 1:
        raise LineageInvalidError("All sources of a video must belong to one workspace")
    return found


def set_sources(
    session: Session,
    final: MediaAsset,
    source_ids: Iterable[uuid.UUID],
    *,
    user_id: uuid.UUID | None,
    identity=None,
    reason: str | None = None,
) -> bool:
    """Make these the final's sources (byte matches always stay). Returns whether the lineage
    changed. Taking a declared source away needs a reason. The caller holds the final's row
    lock and checked access."""
    sources = check_sources(session, final.organization_id, source_ids)
    existing = {
        row.source_asset_id: row
        for row in session.scalars(
            select(MediaFinalSource).where(MediaFinalSource.final_asset_id == final.id)
        )
    }
    wanted = {s.id for s in sources}
    # Recorded by the system (equal bytes, a Studio render): not an operator's to take away.
    kept = {i for i, row in existing.items() if row.method != LineageMethod.DECLARED}
    everything = check_sources(session, final.organization_id, wanted | kept)
    if final.workspace_id is not None and not everything:
        raise LineageInvalidError("A client's video keeps at least one source")
    client = session.scalar(
        select(Workspace).where(
            Workspace.id.in_({s.workspace_id for s in everything}),
            Workspace.type == WorkspaceType.CLIENT,
        )
    )
    if final.workspace_id is not None and any(
        s.workspace_id != final.workspace_id for s in everything
    ):
        raise LineageInvalidError("The video and its sources belong to different workspaces")
    if client is not None and final.workspace_id is None:
        if final.published_count or final.handoff_status == HandoffStatus.APPROVED:
            raise LineageInvalidError("An approved or published video cannot become a client's")
        final.workspace_id = client.id
        # Its upload is compared with the client's videos from now on, not with the library's.
        try:
            with session.begin_nested():
                session.execute(
                    update(MediaUpload)
                    .where(MediaUpload.media_asset_id == final.id)
                    .values(dedupe_scope=client.id)
                )
        except IntegrityError:
            raise LineageInvalidError("This video is already in that workspace") from None
    before = sorted(str(i) for i in existing)
    removed = set(existing) - wanted - kept
    if removed and not (reason and len(reason.strip()) >= 3):
        raise LineageInvalidError("Say briefly why a source is removed")
    for source_id in wanted - set(existing):
        session.add(
            MediaFinalSource(
                organization_id=final.organization_id,
                final_asset_id=final.id,
                source_asset_id=source_id,
                method=LineageMethod.DECLARED,
                recorded_by_user_id=user_id,
            )
        )
    for source_id in removed:
        session.delete(existing[source_id])
    session.flush()
    after = sorted(str(i) for i in wanted | kept)
    if before == after:
        return False
    record_audit(
        session,
        organization_id=final.organization_id,
        identity=identity,
        action="reup.lineage_changed",
        entity_type="media_asset",
        entity_id=final.id,
        data={
            "before": before,
            "after": after,
            "user_id": str(user_id) if user_id else None,
            "reason": reason if removed else None,
        },
    )
    return True


def client_scope(session: Session, source_ids: Iterable[str]) -> uuid.UUID | None:
    """The client workspace these sources belong to, if any."""
    ids = [uuid.UUID(str(i)) for i in source_ids]
    if not ids:
        return None
    return session.scalar(
        select(Workspace.id)
        .join(MediaAsset, MediaAsset.workspace_id == Workspace.id)
        .where(MediaAsset.id.in_(ids), Workspace.type == WorkspaceType.CLIENT)
        .limit(1)
    )


def scope_condition(scope: uuid.UUID | None):
    """Finals an upload may be compared with: the ordinary library, or one client's videos."""
    if scope is not None:
        return MediaAsset.workspace_id == scope
    return or_(
        MediaAsset.workspace_id.is_(None),
        MediaAsset.workspace_id.not_in(client_workspace_ids()),
    )


def _record_match(session: Session, final: MediaAsset, source: MediaAsset) -> None:
    if session.scalar(
        select(MediaFinalSource.id).where(
            MediaFinalSource.final_asset_id == final.id,
            MediaFinalSource.source_asset_id == source.id,
        )
    ):
        return
    session.add(
        MediaFinalSource(
            organization_id=final.organization_id,
            final_asset_id=final.id,
            source_asset_id=source.id,
            method=LineageMethod.CONTENT_MATCH,
        )
    )
    record_audit(
        session,
        organization_id=final.organization_id,
        identity=None,
        action="reup.lineage_matched",
        entity_type="media_asset",
        entity_id=final.id,
        data={"source_asset_id": str(source.id)},
    )


def record_render(session: Session, final: MediaAsset, source: MediaAsset) -> None:
    """Studio rendered `final` from `source` (S1.1): lineage the system knows, so nobody has to
    declare it and nobody can take it away. A client's source makes it the client's video."""
    foreign = source.organization_id != final.organization_id
    if source.asset_kind != MediaAssetKind.SOURCE or foreign:
        raise LineageInvalidError("A render's source is a source of the same organization")
    if session.scalar(
        select(MediaFinalSource.id).where(
            MediaFinalSource.final_asset_id == final.id,
            MediaFinalSource.source_asset_id == source.id,
        )
    ):
        return
    scope = client_scope(session, [str(source.id)])
    if scope is not None:
        final.workspace_id = scope
    session.add(
        MediaFinalSource(
            organization_id=final.organization_id,
            final_asset_id=final.id,
            source_asset_id=source.id,
            method=LineageMethod.RENDER,
        )
    )
    record_audit(
        session,
        organization_id=final.organization_id,
        identity=None,
        action="reup.lineage_rendered",
        entity_type="media_asset",
        entity_id=final.id,
        data={"source_asset_id": str(source.id)},
    )
    session.flush()


def link_matching_sources(
    session: Session, final: MediaAsset, *, size: int, fingerprint: str | None
) -> None:
    """A final with the same size and sampled content as a source was made from it, whatever
    its uploader said. One match is enough: its own workspace first, then an internal one, so
    another workspace's copy of the same public video does not decide about this one."""
    if not fingerprint:
        return
    rows = session.execute(
        select(MediaAsset, Workspace.type)
        .join(MediaFileVariant, MediaFileVariant.asset_id == MediaAsset.id)
        .join(Workspace, Workspace.id == MediaAsset.workspace_id)
        .where(
            MediaAsset.organization_id == final.organization_id,
            MediaAsset.asset_kind == MediaAssetKind.SOURCE,
            MediaFileVariant.kind == MediaVariantKind.ORIGINAL,
            MediaFileVariant.file_size == size,
            MediaFileVariant.fingerprint == fingerprint,
        )
    ).all()
    if not rows:
        _copy_client_lineage(session, final, size=size, fingerprint=fingerprint)
        return
    source, _ = min(
        rows,
        key=lambda r: (
            r[0].workspace_id != final.workspace_id,
            r[1] != WorkspaceType.INTERNAL,
            str(r[0].id),
        ),
    )
    _record_match(session, final, source)


def _copy_client_lineage(
    session: Session, final: MediaAsset, *, size: int, fingerprint: str
) -> None:
    """Same bytes as a client's finished video: it has that video's sources, so it cannot be
    published from here. Registered like any other video; nobody is told why."""
    twin = session.scalar(
        select(MediaAsset.id)
        .join(MediaFileVariant, MediaFileVariant.asset_id == MediaAsset.id)
        .where(
            MediaAsset.organization_id == final.organization_id,
            MediaAsset.id != final.id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
            MediaAsset.workspace_id.in_(client_workspace_ids()),
            MediaFileVariant.kind == MediaVariantKind.FINAL,
            MediaFileVariant.file_size == size,
            MediaFileVariant.fingerprint == fingerprint,
        )
        .limit(1)
    )
    if twin is None:
        return
    for ref in lineage(session, twin):
        source = session.get(MediaAsset, ref.asset_id)
        if source is not None:
            _record_match(session, final, source)


def link_matching_finals(
    session: Session, source: MediaAsset, *, size: int, fingerprint: str
) -> None:
    """The other direction, when the source is registered after the final. A client's source
    never reaches into videos the shop already approved."""
    internal = (
        session.scalar(select(Workspace.type).where(Workspace.id == source.workspace_id))
        == WorkspaceType.INTERNAL
    )
    finals = session.scalars(
        select(MediaAsset)
        .join(MediaFileVariant, MediaFileVariant.asset_id == MediaAsset.id)
        .where(
            MediaAsset.organization_id == source.organization_id,
            MediaAsset.asset_kind == MediaAssetKind.FINAL,
            MediaFileVariant.kind == MediaVariantKind.FINAL,
            MediaFileVariant.file_size == size,
            MediaFileVariant.fingerprint == fingerprint,
        )
    ).all()
    for final in finals:
        if final.workspace_id not in (None, source.workspace_id):
            continue
        if lineage(session, final.id):
            continue
        if internal or final.handoff_status != HandoffStatus.APPROVED:
            _record_match(session, final, source)


def confirm(
    session: Session,
    final: MediaAsset,
    *,
    expected_fingerprint: str,
    usage_context: UsageContext,
    note: str | None,
    user_id: uuid.UUID,
    identity,
) -> tuple[MediaUsageConfirmation, bool]:
    """Record the operator's statement for the lineage they saw. Repeating it for the same
    lineage returns the first record. The caller holds the final's row lock."""
    chain = lineage(session, final.id)
    current = fingerprint(final.id, chain)
    if current != expected_fingerprint:
        raise LineageChangedError("The sources changed since the page loaded; check them again")
    found = problem(session, final.id)
    if found is not None and found is not REQUIRED:
        raise UsageBlockedError(found.message, code=found.code)
    existing = session.scalar(
        select(MediaUsageConfirmation)
        .where(
            MediaUsageConfirmation.final_asset_id == final.id,
            MediaUsageConfirmation.lineage_fingerprint == current,
        )
        .order_by(MediaUsageConfirmation.confirmed_at)
        .limit(1)
    )
    if existing is not None:
        return existing, False
    if not needs_confirmation(chain):
        raise LineageInvalidError("None of this video's sources needs a confirmation")
    row = MediaUsageConfirmation(
        organization_id=final.organization_id,
        final_asset_id=final.id,
        lineage_fingerprint=current,
        sources=[
            {"id": str(s.asset_id), "class": s.source_class.value if s.source_class else ""}
            for s in chain
        ],
        usage_context=usage_context,
        note=note,
        confirmed_by_user_id=user_id,
        confirmed_at=session.scalar(select(func.clock_timestamp())),
    )
    session.add(row)
    session.flush()
    record_audit(
        session,
        organization_id=final.organization_id,
        identity=identity,
        action="reup.usage_confirmed",
        entity_type="media_asset",
        entity_id=final.id,
        data={
            "lineage_fingerprint": current,
            "usage_context": usage_context.value,
            "statement": STATEMENT,
        },
    )
    return row, True


def latest_confirmation(
    session: Session, final_id: uuid.UUID, lineage_fingerprint: str
) -> MediaUsageConfirmation | None:
    return session.scalar(
        select(MediaUsageConfirmation)
        .where(
            MediaUsageConfirmation.final_asset_id == final_id,
            MediaUsageConfirmation.lineage_fingerprint == lineage_fingerprint,
        )
        .order_by(MediaUsageConfirmation.confirmed_at)
        .limit(1)
    )
