"""What Settings → AI models shows and sends. No key, no address."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

AiJobName = Literal["caption", "source_category", "page_choice", "script", "screen_text", "cut"]


class AiChoice(BaseModel):
    key: str  # provider:model
    provider: str
    model: str
    # USD per million tokens, as the provider lists them.
    input_usd_per_million: float
    output_usd_per_million: float
    images: bool


class AiJob(BaseModel):
    job: AiJobName
    # The choice that answers now, and whether the organization chose it or it is the default.
    current: AiChoice | None  # None when the server has no key at all
    is_default: bool
    default_key: str | None
    # Chosen earlier, no longer listed by the server: the default answers instead.
    unavailable_key: str | None = None
    choices: list[AiChoice]
    # False while the job's choice cannot be changed here, with the reason in `fixed_reason`.
    switchable: bool = True
    fixed_reason: str | None = None


class AiJobs(BaseModel):
    jobs: list[AiJob]


class AiJobChoiceUpdate(BaseModel):
    # A key from the job's `choices`, or null to go back to the server's default.
    choice: str | None = Field(default=None, max_length=128)
