"""Retention routes (L1 step 2, ADR 0025). Admin-only, organization-scoped, read-only: they
list what is due to leave the NAS and change nothing. Paths are relative to their root."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse

from affilio.api.deps import CurrentOrganization, DbSession, RequireAdmin, SettingsDep
from affilio.modules.retention import service
from affilio.modules.retention.schemas import CandidateClass, CandidatesPage

router = APIRouter(prefix="/retention", tags=["retention"])


@router.get(
    "/candidates",
    response_model=CandidatesPage,
    summary="Files due to leave the NAS, with totals and what is held back",
)
def read_candidates(
    session: DbSession,
    organization: CurrentOrganization,
    settings: SettingsDep,
    _admin: RequireAdmin,
    kind: CandidateClass | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=service.MAX_PAGE_SIZE)] = 50,
) -> CandidatesPage:
    return service.list_candidates(
        session, organization.id, settings, kind=kind, page=page, page_size=page_size
    )


@router.get(
    "/candidates/export",
    summary="The candidates as a list of root-relative paths (text)",
    response_class=StreamingResponse,
)
def export_candidates(
    organization: CurrentOrganization,
    settings: SettingsDep,
    _admin: RequireAdmin,
    kind: CandidateClass | None = None,
) -> StreamingResponse:
    return StreamingResponse(
        service.export_lines(organization.id, settings, kind=kind),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="affilio-candidates.tsv"'},
    )
