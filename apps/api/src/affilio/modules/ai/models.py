"""An organization's choice of provider and model for one AI job."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from affilio.core import llm
from affilio.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

JOBS_SQL = ", ".join(f"'{job}'" for job in llm.JOBS)


class AiJobChoice(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row per organization and job that chose something. No row: the server's default.
    `choice` is `provider:model`; it is honoured only while the server still lists it."""

    __tablename__ = "ai_job_choices"
    __table_args__ = (
        UniqueConstraint("organization_id", "job", name="uq_ai_job_choices_organization_id_job"),
        CheckConstraint(f"job IN ({JOBS_SQL})", name="job"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job: Mapped[str] = mapped_column(String(32), nullable=False)
    choice: Mapped[str] = mapped_column(String(128), nullable=False)
    changed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
