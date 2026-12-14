"""Retention API schemas. Mirrored in packages/shared-types/src/retention.ts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

CandidateClass = Literal["original_published", "original_unused", "source_used", "source_unused"]
HeldReason = Literal[
    "removal_requested",
    "client_footage",
    "work_in_progress",
    "project_open",
    "job_open",
    "final_in_review",
    "final_not_published",
    "final_never_published",
    "not_due",
]


class RetentionModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Candidate(RetentionModel):
    variant_id: uuid.UUID
    asset_id: uuid.UUID
    title: str
    root_key: str
    relative_path: str  # relative to its root; never an absolute path
    size_bytes: int
    kind: CandidateClass
    reference_at: datetime  # what the window counts from
    due_at: datetime


class ClassTotal(RetentionModel):
    kind: CandidateClass
    window_days: int
    files: int
    size_bytes: int


class HeldTotal(RetentionModel):
    reason: HeldReason
    files: int
    size_bytes: int


class CandidateSummary(RetentionModel):
    files: int
    size_bytes: int
    by_class: list[ClassTotal]  # every class, also the empty ones
    held: list[HeldTotal]  # only the reasons that occur


class CandidatesPage(RetentionModel):
    generated_at: datetime
    summary: CandidateSummary
    items: list[Candidate]
    page: int
    page_size: int
    total: int
    total_pages: int
