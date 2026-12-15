"""The one place that talks to a language-model provider (AI1, ADR 0029).

A job says what it needs: a system text, content, a JSON schema for the answer, a size. It
does not name a provider. Which provider and model answer is a `Choice`: the server lists
the choices it has a key and prices for (`choices`), and an organization picks one per job
(`affilio.modules.ai`).

Content is a text, or a list of blocks `{"type": "text", "text": ...}` and
`{"type": "image", "source": {"type": "base64", "media_type": ..., "data": ...}}`. That is
the shape the jobs already build; an adapter for another provider translates it.

No key and no price leaves this module through an endpoint.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from affilio.core.config import Settings

# The things AFFILIO asks a language model to do. A new job is added here and to the CHECK
# constraint of `ai_job_choices`.
JOBS: tuple[str, ...] = (
    "caption",
    "source_category",
    "page_choice",
    "script",
    "screen_text",
    "cut",
)
# Jobs whose content carries images: they are offered only choices that take them.
JOBS_WITH_IMAGES = frozenset({"caption", "source_category", "page_choice", "script", "screen_text"})
# Providers this build has an adapter for.
PROVIDERS: tuple[str, ...] = ("anthropic",)


@dataclass(frozen=True, slots=True)
class Choice:
    """A provider and model the server allows, with what a token costs there."""

    provider: str
    model: str
    input_micro_usd_per_token: float
    output_micro_usd_per_token: float
    images: bool = True

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.model}"

    def cost_micro_usd(self, input_tokens: int, output_tokens: int) -> int:
        return round(
            input_tokens * self.input_micro_usd_per_token
            + output_tokens * self.output_micro_usd_per_token
        )


@dataclass(frozen=True, slots=True)
class LlmRequest:
    system: str
    content: Any  # a text or a list of blocks, see the module's docstring
    schema: dict[str, Any]
    max_tokens: int
    effort: str = "low"


@dataclass(frozen=True, slots=True)
class LlmAnswer:
    text: str  # the JSON the model wrote, unparsed: each job reads its own answer
    input_tokens: int
    output_tokens: int
    provider: str
    model: str
    cut_short: bool = False  # the answer stopped at `max_tokens`


class LlmError(Exception):
    """A request that gave no answer. `code` is one of `not_configured`, `failed`,
    `declined`; `retry` says whether asking again may help."""

    def __init__(self, code: str, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


class AnthropicLlm:
    """Claude through the Anthropic API: an answer by schema, the provider's own fallback
    when a model declines."""

    provider = "anthropic"

    def __init__(self, settings: Settings, *, timeout: float, max_retries: int) -> None:
        import anthropic

        if settings.anthropic_api_key is None:
            raise LlmError("not_configured", "ANTHROPIC_API_KEY is not set", retry=False)
        self.client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=timeout,
            max_retries=max_retries,
        )

    def ask(self, model: str, request: LlmRequest) -> LlmAnswer:
        import anthropic

        try:
            response = self.client.beta.messages.create(
                model=model,
                max_tokens=request.max_tokens,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=request.system,
                output_config={
                    "effort": request.effort,
                    "format": {"type": "json_schema", "schema": request.schema},
                },
                messages=[{"role": "user", "content": request.content}],
            )
        except anthropic.APIStatusError as exc:
            retry = exc.status_code >= 500 or exc.status_code in (408, 409, 429)
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise LlmError("failed", message, retry=retry) from exc
        except anthropic.APIError as exc:
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise LlmError("failed", message, retry=True) from exc
        if response.stop_reason == "refusal":
            raise LlmError("declined", "the model declined", retry=False)
        usage = getattr(response, "usage", None)
        return LlmAnswer(
            text=next((b.text for b in response.content if b.type == "text"), ""),
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            provider=self.provider,
            model=model,
            cut_short=response.stop_reason == "max_tokens",
        )


def client_for(settings: Settings, choice: Choice, *, timeout: float, max_retries: int):
    """The adapter that answers for `choice`."""
    if choice.provider == "anthropic":
        return AnthropicLlm(settings, timeout=timeout, max_retries=max_retries)
    raise LlmError("not_configured", f"no adapter for {choice.provider}", retry=False)


# ------------------------------------------------------------------------------ choices


def _has_key(settings: Settings, provider: str) -> bool:
    return provider == "anthropic" and settings.anthropic_api_key is not None


def default_choice(settings: Settings, job: str) -> Choice:
    """What does `job` when an organization chose nothing: the models named in settings."""
    if job in ("caption", "source_category", "page_choice"):
        return Choice(
            "anthropic",
            settings.ai_caption_model,
            settings.ai_caption_input_micro_usd_per_token,
            settings.ai_caption_output_micro_usd_per_token,
        )
    return Choice(
        "anthropic",
        settings.studio_script_model,
        settings.studio_script_input_micro_usd_per_token,
        settings.studio_script_output_micro_usd_per_token,
    )


def parse_choices(text: str) -> list[Choice]:
    """`AI_CHOICES`: `provider:model@in/out[!text]`, separated by commas. `in` and `out` are
    USD per million tokens; `!text` marks a model that takes no images. A malformed entry is
    an error at start-up, never a silent guess at a price."""
    found: list[Choice] = []
    for raw in text.split(","):
        entry = raw.strip()
        if not entry:
            continue
        images = not entry.endswith("!text")
        entry = entry.removesuffix("!text")
        try:
            name, prices = entry.rsplit("@", 1)
            provider, model = name.split(":", 1)
            price_in, price_out = (float(part) for part in prices.split("/"))
        except ValueError:
            raise ValueError(f"AI_CHOICES: cannot read {raw.strip()!r}") from None
        if not provider or not model or price_in < 0 or price_out < 0:
            raise ValueError(f"AI_CHOICES: cannot read {raw.strip()!r}")
        found.append(Choice(provider.strip(), model.strip(), price_in, price_out, images))
    return found


def choices(settings: Settings) -> dict[str, Choice]:
    """Every choice the server allows, by key: the defaults first, then `AI_CHOICES`. A
    provider without an adapter or without a key is not a choice."""
    listed: dict[str, Choice] = {}
    for choice in (
        *(default_choice(settings, job) for job in JOBS),
        *parse_choices(settings.ai_choices),
    ):
        if choice.provider in PROVIDERS and _has_key(settings, choice.provider):
            listed.setdefault(choice.key, choice)
    return listed


def choices_for(settings: Settings, job: str) -> list[Choice]:
    """The choices `job` may use: all of them, less those that take no images when it sends
    some."""
    needs_images = job in JOBS_WITH_IMAGES
    return [c for c in choices(settings).values() if c.images or not needs_images]
