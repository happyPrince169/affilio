"""Reading and setting an organization's choice per AI job.

`choice_for` is what the jobs call. It never fails for a stale row: a choice the server no
longer lists gives the default, and the job's line in Settings says so.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.core import llm
from affilio.core.config import Settings
from affilio.core.errors import AppError, NotFoundError
from affilio.modules.ai.models import AiJobChoice
from affilio.modules.ai.schemas import AiChoice, AiJob

# The script and the look are asked for by a worker on another machine, which estimates and
# records their cost at its own settings' prices. Until that exchange carries the model and
# its prices, they stay on the server's default.
FIXED: dict[str, str] = {
    "script": "worker_prices",
    "screen_text": "worker_prices",
}


class AiChoiceRefused(AppError):  # noqa: N818
    status_code = 409
    code = "ai_choice_refused"


def _row(session: Session, organization_id: uuid.UUID, job: str) -> AiJobChoice | None:
    return session.scalar(
        select(AiJobChoice).where(
            AiJobChoice.organization_id == organization_id, AiJobChoice.job == job
        )
    )


def choice_for(
    session: Session, settings: Settings, organization_id: uuid.UUID, job: str
) -> llm.Choice:
    """The provider and model that do `job` for this organization."""
    default = llm.default_choice(settings, job)
    if job in FIXED:
        return default
    row = _row(session, organization_id, job)
    if row is None:
        return default
    allowed = {c.key: c for c in llm.choices_for(settings, job)}
    return allowed.get(row.choice, default)


def _shown(choice: llm.Choice) -> AiChoice:
    return AiChoice(
        key=choice.key,
        provider=choice.provider,
        model=choice.model,
        input_usd_per_million=choice.input_micro_usd_per_token,
        output_usd_per_million=choice.output_micro_usd_per_token,
        images=choice.images,
    )


def list_jobs(session: Session, settings: Settings, organization_id: uuid.UUID) -> list[AiJob]:
    rows = {
        row.job: row
        for row in session.scalars(
            select(AiJobChoice).where(AiJobChoice.organization_id == organization_id)
        )
    }
    jobs: list[AiJob] = []
    for job in llm.JOBS:
        allowed = llm.choices_for(settings, job)
        by_key = {c.key: c for c in allowed}
        default = llm.default_choice(settings, job)
        fixed = FIXED.get(job)
        row = None if fixed else rows.get(job)
        chosen = by_key.get(row.choice) if row is not None else None
        current = chosen or by_key.get(default.key)
        jobs.append(
            AiJob(
                job=job,  # type: ignore[arg-type]
                current=_shown(current) if current is not None else None,
                is_default=chosen is None,
                default_key=default.key if default.key in by_key else None,
                unavailable_key=row.choice if row is not None and chosen is None else None,
                choices=[_shown(c) for c in allowed],
                switchable=fixed is None,
                fixed_reason=fixed,
            )
        )
    return jobs


def set_choice(
    session: Session,
    settings: Settings,
    organization_id: uuid.UUID,
    job: str,
    choice: str | None,
    user_id: uuid.UUID | None,
) -> tuple[str | None, str | None]:
    """Set (or with None clear) the choice of `job`. Returns (before, after) for the audit."""
    if job not in llm.JOBS:
        raise NotFoundError("no such AI job")
    if job in FIXED:
        raise AiChoiceRefused(
            "this job's model cannot be changed here yet", details={"code": FIXED[job]}
        )
    row = _row(session, organization_id, job)
    before = row.choice if row is not None else None
    if choice is None:
        if row is not None:
            session.delete(row)
        return before, None
    if choice not in {c.key for c in llm.choices_for(settings, job)}:
        raise AiChoiceRefused(
            "the server does not offer this model for this job", details={"code": "not_listed"}
        )
    if row is None:
        row = AiJobChoice(organization_id=organization_id, job=job, choice=choice)
        session.add(row)
    row.choice = choice
    row.changed_by_user_id = user_id
    from datetime import UTC, datetime

    row.changed_at = datetime.now(UTC)
    return before, choice
