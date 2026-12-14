"""AI job routes (AI1, ADR 0029). Admin-only, organization-scoped. They show which provider
and model does each job and let an admin pick another one the server lists. No key and no
address is ever returned."""

from __future__ import annotations

from fastapi import APIRouter

from affilio.api.deps import CurrentOrganization, DbSession, RequireAdmin, SettingsDep
from affilio.core.audit import record_audit
from affilio.modules.ai import service
from affilio.modules.ai.schemas import AiJobChoiceUpdate, AiJobName, AiJobs

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/jobs", response_model=AiJobs, summary="Each AI job and the model that does it")
def read_jobs(
    session: DbSession,
    organization: CurrentOrganization,
    settings: SettingsDep,
    _admin: RequireAdmin,
) -> AiJobs:
    return AiJobs(jobs=service.list_jobs(session, settings, organization.id))


@router.put(
    "/jobs/{job}", response_model=AiJobs, summary="Choose the model of one AI job (or reset it)"
)
def update_job(
    job: AiJobName,
    body: AiJobChoiceUpdate,
    session: DbSession,
    organization: CurrentOrganization,
    settings: SettingsDep,
    identity: RequireAdmin,
) -> AiJobs:
    user_id = identity.user.id if identity.user is not None else None
    before, after = service.set_choice(
        session, settings, organization.id, job, body.choice, user_id
    )
    if before != after:
        record_audit(
            session,
            organization_id=organization.id,
            identity=identity,
            action="ai.job_choice_changed",
            entity_type="organization",
            entity_id=organization.id,
            data={"job": job, "before": before, "after": after},
        )
    session.commit()
    return AiJobs(jobs=service.list_jobs(session, settings, organization.id))
