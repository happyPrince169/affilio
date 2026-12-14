"""What localization asks of the outside: recognise speech, write the Vietnamese, speak it
(S1.2, ADR 0021). Each is a small interface with more than one possible implementation; tests
use their own. Nothing here knows about the database or the queue.

The local implementations (Whisper, VieNeu-TTS) live in `providers_local` and import their
heavy libraries only when used, so the API and the NAS's own worker never need them.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from affilio.core.config import Settings
from affilio.modules.studio.screen_text import KINDS, Found, Place

ADAPTER_VERSION = 1  # part of every artifact key: raise it when an adapter's output changes
SCRIPT_FORMAT = 2  # part of a script's key: 2 says where the source's captions are
# Phrases one video may have: about four hours of speech. Past that the rest is not voiced.
MAX_PHRASES = 6000
# Phrases one request to the writer may carry (and the server takes): a long video's script
# is written in parts of at most `SCRIPT_PART`.
MAX_ASK_PHRASES = 400
SCRIPT_PART = 200
MAX_BUDGET = 2000  # characters one line may be given; the server refuses more
# What one script request costs in tokens, by its phrases. Measured on production
# (2026-12-10 to 2026-12-14, the first request of eight videos of 25 to 193 phrases):
# input 3,879-13,945, output 628-4,113. A straight line through them is within a quarter
# of every one.
ESTIMATE_INPUT_TOKENS = (3300, 55)  # per request, per phrase
ESTIMATE_OUTPUT_TOKENS = (150, 21)
# A whole video against its first pass, rewrites of long lines included: the same eight
# came to 1.0-3.1 times. An estimate, said as one.
ESTIMATE_REWRITE_FACTOR = 2.5
ESTIMATE_LOOK_MICRO_USD = 11_000  # sorting the text on screen: 7,278-11,868 measured
APPROVAL_HEADROOM = 1.5  # an approved estimate allows this much: it is an estimate
TRANSCRIPT_VERSION = 2  # part of a transcript's key: 2 keeps every phrase of a long video
# Vietnamese spoken by the chosen voice measured 16-21 characters a second (2026-12-10). The
# script is asked to stay under what fits the slot at the top speed-up, with this pace.
CHARS_PER_SECOND = 17.0
MAX_FRAME_BYTES = 1_500_000
NO_CONTENT_TYPE = "none"


class ProviderError(Exception):
    """A provider could not do its work. `retry`: worth asking again later."""

    def __init__(self, code: str, message: str, *, retry: bool) -> None:
        super().__init__(message)
        self.code, self.message, self.retry = code, message, retry


# ------------------------------------------------------------------------- recognition


@dataclass(frozen=True, slots=True)
class Phrase:
    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True, slots=True)
class Transcript:
    language: str | None  # ISO 639-1 as the recogniser names it; None when nothing was said
    phrases: tuple[Phrase, ...]
    speech_ms: int  # how much of the audio the voice detector took for speech
    duration_ms: int

    def to_json(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "speech_ms": self.speech_ms,
            "duration_ms": self.duration_ms,
            "phrases": [[p.start_ms, p.end_ms, p.text] for p in self.phrases],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Transcript:
        return cls(
            language=data.get("language"),
            phrases=tuple(Phrase(int(a), int(b), str(t)) for a, b, t in data["phrases"]),
            speech_ms=int(data["speech_ms"]),
            duration_ms=int(data["duration_ms"]),
        )


class Transcriber(Protocol):
    name: str
    model: str

    def transcribe(self, audio: Path) -> Transcript:
        """`audio` is 16 kHz mono WAV. Phrases are in order and do not overlap."""


def tidy_phrases(
    phrases: list[Phrase], speech: list[tuple[int, int]], duration_ms: int
) -> tuple[Phrase, ...]:
    """Make recognised phrases safe to build on, whatever the recogniser returned: each one
    inside the speech the voice detector found, no longer than its text can take, in order,
    not overlapping. Measured need: 15-28 % of phrases started before the speech, and some
    were stretched over many seconds (docs/milestones/S1.2)."""
    out: list[Phrase] = []
    floor = 0
    for phrase in sorted(phrases, key=lambda p: (p.start_ms, p.end_ms)):
        text = " ".join(phrase.text.split())
        if not text:
            continue
        start, end = max(phrase.start_ms, floor), min(phrase.end_ms, duration_ms)
        # Keep to the speech the detector found: not before the first stretch it touches, not
        # after the last. A phrase spoken across a short pause keeps the pause.
        touched = [(a, b) for a, b in speech if min(end, b) - max(start, a) > 0]
        if touched:
            start, end = max(start, touched[0][0]), min(end, touched[-1][1])
        longest = max(600, round(len(text) * 450))  # nobody speaks slower than ~2 characters/s
        end = min(end, start + longest)
        if end - start < 200:
            end = min(duration_ms, start + 200)
        if end <= start:
            continue
        out.append(Phrase(start, end, text))
        floor = end
    return tuple(out[:MAX_PHRASES])


_VIETNAMESE = set("ăâđêôơưàảãáạằẳẵắặầẩẫấậèẻẽéẹềểễếệìỉĩíịòỏõóọồổỗốộờởỡớợùủũúụừửữứựỳỷỹýỵ")


def language_of(text: str) -> str | None:
    """What the words themselves say they are: `zh`, `vi`, or unknown. The recogniser writes
    what it hears in the language it hears, and its own language field is not available
    together with word timestamps."""
    letters = [ch for ch in text.lower() if ch.isalpha()]
    if not letters:
        return None
    han = sum("\u4e00" <= ch <= "\u9fff" for ch in letters)
    if han / len(letters) >= 0.3:
        return "zh"
    if sum(ch in _VIETNAMESE for ch in letters) / len(letters) >= 0.08:
        return "vi"
    return None


# ------------------------------------------------------------------------------ script


@dataclass(frozen=True, slots=True)
class ScriptRequest:
    phrases: tuple[Phrase, ...]
    budgets: tuple[int, ...]  # most characters each line may have
    title: str | None = None
    description: str | None = None
    hashtags: tuple[str, ...] = ()
    frames_jpeg: tuple[bytes, ...] = ()
    shorten: tuple[int, ...] = ()  # numbers of lines that ran long and must come back shorter
    # The organization's content types, by name: the writer says which one the video is.
    # Empty: it is not asked.
    content_types: tuple[str, ...] = ()
    previous: tuple[str, ...] = ()  # with `shorten`: the lines as written before
    # Whose work this is (localization id, worker id, attempt): a worker on another machine
    # shows it to the server, which writes the script with its own key (ADR 0022).
    job: tuple[str, str, int] | None = None


@dataclass(frozen=True, slots=True)
class Script:
    lines: tuple[str, ...]  # one per phrase, in order
    omitted: tuple[str, ...] = ()  # claims left out, for the reviewer
    notes: tuple[str, ...] = ()
    screen_text: str = "unknown"  # none | subtitles | overlay | unknown
    # What kind of video it is: a name from the request's `content_types`, or None.
    content_type: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "lines": list(self.lines),
            "omitted": list(self.omitted),
            "notes": list(self.notes),
            "screen_text": self.screen_text,
            "content_type": self.content_type,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Script:
        return cls(
            lines=tuple(str(x) for x in data["lines"]),
            omitted=tuple(str(x) for x in data.get("omitted", [])),
            notes=tuple(str(x) for x in data.get("notes", [])),
            screen_text=str(data.get("screen_text", "unknown")),
            content_type=str(data["content_type"])[:120] if data.get("content_type") else None,
            input_tokens=int(data.get("input_tokens", 0)),
            output_tokens=int(data.get("output_tokens", 0)),
        )


# ------------------------------------------------------------ text burned into the picture

LOOK_VERSION = 2  # part of a look's key: raise it when the question or the answer changes
MAX_LOOK_FRAMES = 4  # shown to the writer beside the list of places


class Reader(Protocol):
    """Finds text in pictures (OCR). Runs where the frames are: on the worker."""

    name: str
    model: str

    def read(self, frames: list[Path]) -> list[list[Found]]:
        """What text is where in each frame, in the frames' order. Positions are percent of
        the frame's width and height."""


@dataclass(frozen=True, slots=True)
class LookRequest:
    """The places where Chinese text was found, for a writer to say what each one is."""

    places: tuple[Place, ...]
    frames_jpeg: tuple[bytes, ...] = ()
    job: tuple[str, str, int] | None = None  # as `ScriptRequest.job`


@dataclass(frozen=True, slots=True)
class Look:
    kinds: tuple[str, ...] = ()  # one per place: captions | text | keep
    input_tokens: int = 0
    output_tokens: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "kinds": list(self.kinds),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Look:
        return cls(
            kinds=tuple(str(kind) for kind in data.get("kinds", [])),
            input_tokens=int(data.get("input_tokens", 0)),
            output_tokens=int(data.get("output_tokens", 0)),
        )


def check_look(look: Look, request: LookRequest) -> list[str]:
    if len(look.kinds) != len(request.places):
        return [f"{len(look.kinds)} kinds for {len(request.places)} places"]
    return [f"place {n}: {kind!r}" for n, kind in enumerate(look.kinds, 1) if kind not in KINDS]


LOOK_PROMPT = """You get a numbered list of places in one short Chinese video where Chinese \
text was found by OCR in sampled frames, and a few of those frames. For each place: where it \
is (left, top, right, bottom, in percent of the frame), in how many of the sampled frames it \
held text, and samples of the text seen there.

A Vietnamese version of the video is being made, and Chinese text laid over the picture will \
be blurred. Say what each place is:

- "captions": captions of what is being said. They change as the speech goes on.
- "text": other text laid over the picture by whoever made the video: titles, headings, \
labels, notes, disclaimers, stickers.
- "keep": text that must not be blurred. A logo, a watermark, the name or handle of a channel, \
account, studio or platform, a credit; and text that belongs to the scene itself (signs, \
packaging, clothing, screens, documents being filmed).

When a place names who made or published the video, it is "keep". Answer with exactly one \
kind for every place, in the list's order."""


def look_schema(count: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "kinds": {
                "type": "array",
                "items": {"type": "string", "enum": list(KINDS)},
                "description": f"Exactly {count} kinds, one per place, in order.",
            }
        },
        "required": ["kinds"],
        "additionalProperties": False,
    }


def look_content(request: LookRequest) -> list[dict]:
    content: list[dict] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(frame).decode(),
            },
        }
        for frame in request.frames_jpeg[:MAX_LOOK_FRAMES]
        if len(frame) <= MAX_FRAME_BYTES
    ]
    places = [{"n": n, **place.to_json()} for n, place in enumerate(request.places, 1)]
    content.append({"type": "text", "text": json.dumps({"places": places}, ensure_ascii=False)})
    return content


class ScriptWriter(Protocol):
    name: str
    model: str

    def write(self, request: ScriptRequest) -> Script: ...

    def look(self, request: LookRequest) -> Look: ...


def budget_for(phrase: Phrase, room_ms: int, max_speed: float) -> int:
    """Most characters a line may have to be spoken in its slot, sped up at most, using the
    silence that follows if there is some."""
    seconds = max(phrase.end_ms - phrase.start_ms, room_ms) / 1000
    # A last phrase followed by half an hour of music has all that silence as its room: the
    # budget stays what a request may carry (seen on production, 2026-12-14).
    return min(MAX_BUDGET, max(6, int(seconds * CHARS_PER_SECOND * max_speed)))


def estimate_request_micro_usd(phrases: int, input_price: float, output_price: float) -> int:
    """What one request for `phrases` lines is expected to cost."""
    tokens_in = ESTIMATE_INPUT_TOKENS[0] + ESTIMATE_INPUT_TOKENS[1] * phrases
    tokens_out = ESTIMATE_OUTPUT_TOKENS[0] + ESTIMATE_OUTPUT_TOKENS[1] * phrases
    return round(tokens_in * input_price + tokens_out * output_price)


def estimate_script_micro_usd(
    phrases: int, input_price: float, output_price: float, *, look: bool
) -> int:
    """What the script of a whole video is expected to cost: every part once, the
    rewrites that usually follow, and sorting the text on screen if that is done."""
    first_pass = sum(
        estimate_request_micro_usd(min(SCRIPT_PART, phrases - a), input_price, output_price)
        for a in range(0, phrases, SCRIPT_PART)
    )
    return round(first_pass * ESTIMATE_REWRITE_FACTOR) + (ESTIMATE_LOOK_MICRO_USD if look else 0)


def named_type(script: Script, request: ScriptRequest) -> str | None:
    """The content type the writer named, when it is one it was offered."""
    return script.content_type if script.content_type in request.content_types else None


def check_script(script: Script, request: ScriptRequest) -> list[str]:
    """Why a script may not be used. The same rules for a model's and a person's."""
    problems = []
    if len(script.lines) != len(request.phrases):
        problems.append(f"{len(script.lines)} lines for {len(request.phrases)} phrases")
        return problems
    for number, (line, budget) in enumerate(zip(script.lines, request.budgets, strict=True), 1):
        text = line.strip()
        if not text:
            problems.append(f"line {number} is empty")
        elif len(text) > max(budget * 2, 200):
            problems.append(f"line {number} is far too long")
        elif any("一" <= ch <= "鿿" for ch in text):
            problems.append(f"line {number} still has Chinese in it")
        elif number in request.shorten and len(text) >= len(request.previous[number - 1].strip()):
            problems.append(f"line {number} was not made shorter")
    return problems


SYSTEM_PROMPT = """You write the Vietnamese voice-over for short Chinese videos that a \
Vietnamese shop will repost.

You get the phrases spoken in the video, numbered, each with the most characters its \
Vietnamese line may have (it must be spoken in the same time), plus what the platform's page \
says about the video and sometimes a few frames.

Write one natural spoken Vietnamese line per phrase, in order, the way a Vietnamese creator \
would say it, not word for word. Rules that are never broken:
- One line for every phrase, the same count, never merged or split.
- Stay within each line's character limit. Shorter is fine.
- Add no fact that is not in the phrases: no specification, price, discount, guarantee, \
medical or performance claim. Do not convert prices or currencies; leave them out and list \
what you left out in "omitted".
- No Chinese characters, no brand or shop names from the source, no usernames.
- If a phrase is only a sound, a name being called or cannot be understood, write a short \
neutral line that fits what is happening.

"screen_text": whether the frames show Chinese text: "none", "subtitles" (captions of the \
speech), "overlay" (titles, stickers, text over the product), or "unknown" without frames.
"notes": anything a reviewer should know, in English, briefly; usually empty."""

SHORTEN_NOTE = """Some lines were too long to speak in time. Rewrite ONLY the numbered lines \
in "shorten": say the same thing in fewer words, as close to the meaning as the limit allows, \
dropping filler before dropping content. Each must fit its max_characters, which was measured \
from how long the line took to speak. Return every other line exactly as it was in "previous"."""


def script_user_content(request: ScriptRequest) -> list[dict]:
    facts: dict[str, Any] = {
        "video": {
            "title": request.title,
            "description": request.description,
            "hashtags": list(request.hashtags),
        },
        "phrases": [
            {
                "n": number,
                "seconds": round((p.end_ms - p.start_ms) / 1000, 2),
                "chinese": p.text,
                "max_characters": budget,
            }
            for number, (p, budget) in enumerate(
                zip(request.phrases, request.budgets, strict=True), 1
            )
        ],
    }
    if request.content_types and not request.shorten:
        facts["content_types"] = list(request.content_types)
    if request.shorten:
        facts["shorten"] = list(request.shorten)
        facts["previous"] = list(request.previous)
    content: list[dict] = [
        {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(frame).decode(),
            },
        }
        for frame in request.frames_jpeg
        if len(frame) <= MAX_FRAME_BYTES
    ]
    text = json.dumps(facts, ensure_ascii=False, indent=1)
    if request.shorten:
        text += "\n\n" + SHORTEN_NOTE
    content.append({"type": "text", "text": text})
    return content


def script_schema(count: int, content_types: tuple[str, ...] = ()) -> dict:
    schema = _script_schema(count)
    if content_types:
        schema["properties"]["content_type"] = {
            "type": "string",
            "enum": [*content_types, NO_CONTENT_TYPE],
            "description": "What kind of video this mostly is, from the list; "
            f"{NO_CONTENT_TYPE!r} when none fits.",
        }
        schema["required"].append("content_type")
    return schema


def _script_schema(count: int) -> dict:
    return {
        "type": "object",
        "properties": {
            # The API's structured output does not take a fixed length for an array (refused
            # with 400 on 2026-12-10); the count is said in words and checked by `check_script`.
            "lines": {
                "type": "array",
                "items": {"type": "string"},
                "description": f"Exactly {count} lines, one per phrase, in order.",
            },
            "omitted": {"type": "array", "items": {"type": "string"}},
            "notes": {"type": "array", "items": {"type": "string"}},
            "screen_text": {"type": "string", "enum": ["none", "subtitles", "overlay", "unknown"]},
        },
        "required": [
            "lines",
            "omitted",
            "notes",
            "screen_text",
        ],
        "additionalProperties": False,
    }


def parse_script(text: str) -> Script:
    try:
        data = json.loads(text)
        return Script.from_json(data)
    except (ValueError, KeyError, TypeError) as exc:
        raise ProviderError("script_unreadable", f"not a script: {exc}", retry=True) from None


class ClaudeScriptWriter:
    """Claude through the Anthropic API, as `studio.categorize` and the caption writer do."""

    name = "anthropic"
    CALL_TIMEOUT_SECONDS = 120.0

    def __init__(self, settings: Settings) -> None:
        import anthropic

        if settings.anthropic_api_key is None:
            raise ProviderError("not_configured", "ANTHROPIC_API_KEY is not set", retry=False)
        self._client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key.get_secret_value(),
            timeout=self.CALL_TIMEOUT_SECONDS,
            max_retries=1,
        )
        self.model = settings.studio_script_model

    def write(self, request: ScriptRequest) -> Script:
        import anthropic

        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=16_000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=SYSTEM_PROMPT,
                output_config={
                    "effort": "low",
                    "format": {
                        "type": "json_schema",
                        "schema": script_schema(
                            len(request.phrases),
                            () if request.shorten else request.content_types,
                        ),
                    },
                },
                messages=[{"role": "user", "content": script_user_content(request)}],
            )
        except anthropic.APIStatusError as exc:
            retry = exc.status_code >= 500 or exc.status_code in (408, 409, 429)
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise ProviderError("script_failed", message, retry=retry) from exc
        except anthropic.APIError as exc:
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise ProviderError("script_failed", message, retry=True) from exc
        if response.stop_reason == "refusal":
            raise ProviderError("script_declined", "the model declined", retry=False)
        text = next((b.text for b in response.content if b.type == "text"), "")
        script = parse_script(text)
        usage = response.usage
        return Script(
            lines=script.lines,
            omitted=script.omitted,
            notes=script.notes,
            screen_text=script.screen_text,
            content_type=script.content_type,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
        )

    def look(self, request: LookRequest) -> Look:
        import anthropic

        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=2_000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=LOOK_PROMPT,
                output_config={
                    "effort": "low",
                    "format": {"type": "json_schema", "schema": look_schema(len(request.places))},
                },
                messages=[{"role": "user", "content": look_content(request)}],
            )
        except anthropic.APIStatusError as exc:
            retry = exc.status_code >= 500 or exc.status_code in (408, 409, 429)
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise ProviderError("look_failed", message, retry=retry) from exc
        except anthropic.APIError as exc:
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise ProviderError("look_failed", message, retry=True) from exc
        if response.stop_reason == "refusal":
            raise ProviderError("look_declined", "the model declined", retry=False)
        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            kinds = tuple(str(kind) for kind in json.loads(text)["kinds"])
        except (ValueError, KeyError, TypeError):
            raise ProviderError("look_unreadable", "not a list of kinds", retry=True) from None
        usage = response.usage
        return Look(
            kinds=kinds,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
        )


class ApiScriptWriter:
    """The script asked of the server by a worker on another machine: the Anthropic key stays
    on the server (ADR 0022). `post` is `httpx.Client.post` or anything with its shape."""

    name = "affilio-api"

    def __init__(self, settings: Settings, post: Any) -> None:
        key = settings.studio_api_key
        if not settings.studio_api_url or key is None:
            raise ProviderError("not_configured", "STUDIO_API_URL / STUDIO_API_KEY", retry=False)
        self.url = (
            settings.studio_api_url.rstrip("/")
            + settings.api_v1_prefix
            + "/studio/localizations/{}/script"
        )
        self._key, self._post = key.get_secret_value(), post
        self.model = settings.studio_script_model

    def write(self, request: ScriptRequest) -> Script:
        if request.job is None:
            raise ProviderError(
                "not_configured", "the request does not say whose it is", retry=False
            )
        row_id, worker_id, attempt = request.job
        body = {
            "worker_id": worker_id,
            "attempt": attempt,
            "phrases": [[ph.start_ms, ph.end_ms, ph.text] for ph in request.phrases],
            "budgets": list(request.budgets),
            "title": request.title,
            "description": request.description,
            "hashtags": list(request.hashtags),
            "frames_jpeg": [base64.b64encode(f).decode() for f in request.frames_jpeg],
            "shorten": list(request.shorten),
            "previous": list(request.previous),
        }
        return Script.from_json(self._ask(self.url.format(row_id), body))

    def look(self, request: LookRequest) -> Look:
        if request.job is None:
            raise ProviderError(
                "not_configured", "the request does not say whose it is", retry=False
            )
        row_id, worker_id, attempt = request.job
        body = {
            "worker_id": worker_id,
            "attempt": attempt,
            "places": [place.to_json() for place in request.places],
            "frames_jpeg": [base64.b64encode(f).decode() for f in request.frames_jpeg],
        }
        url = self.url.format(row_id).removesuffix("/script") + "/look"
        return Look.from_json(self._ask(url, body))

    def _ask(self, url: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            answer = self._post(url, json=body, headers={"Authorization": f"Bearer {self._key}"})
        except Exception as exc:  # the network, whatever the client calls it
            message = f"AFFILIO did not answer ({exc.__class__.__name__})"
            raise ProviderError("script_unavailable", message, retry=True) from None
        if answer.status_code == 200:
            return answer.json()
        try:
            error = answer.json().get("error") or {}
        except (ValueError, AttributeError):
            error = {}
        if not isinstance(error, dict):
            error = {}
        # `details` is an object when the server refuses the work, and a list of fields when
        # the request itself is malformed (422): then the first field says what was wrong.
        details = error.get("details")
        refusal = details if isinstance(details, dict) else {}
        code = str(refusal.get("code") or error.get("code") or "script_failed")
        retry = answer.status_code >= 500 or answer.status_code in (408, 429)
        retry = retry or bool(refusal.get("retry"))
        message = str(error.get("message") or f"AFFILIO answered {answer.status_code}")
        if isinstance(details, list) and details and isinstance(details[0], dict):
            where = ".".join(str(part) for part in details[0].get("loc") or ())
            message = f"{message}: {where} {details[0].get('msg') or ''}".strip()
        raise ProviderError(code[:64], message[:500], retry=retry)


# ------------------------------------------------------------------------------- voice


class Speaker(Protocol):
    name: str
    model: str

    def speak(self, text: str, voice: str, target: Path) -> None:
        """Write `text` spoken by the preset `voice` to `target` (WAV). Never clones a voice."""


# ----------------------------------------------------------------------------- choosing


@dataclass(slots=True)
class Providers:
    transcriber: Transcriber
    writer: ScriptWriter
    speaker: Speaker
    reader: Reader | None = None  # without one, no text in the picture is looked for
    extra: dict[str, Any] = field(default_factory=dict)


def configured(settings: Settings) -> bool:
    """Can this process localize? It needs all three."""
    remote = bool(settings.studio_api_url and settings.studio_api_key)
    return bool(
        settings.studio_transcriber
        and settings.studio_speaker
        and (settings.anthropic_api_key or remote)
    )


def from_settings(settings: Settings, post: Any = None) -> Providers:
    """The providers of this process. With the server's address and key set (a worker on
    another machine) the script is asked of the server, whatever else is configured."""
    from affilio.modules.studio import providers_local

    if not configured(settings):
        raise ProviderError("not_configured", "localization providers are not set", retry=False)
    remote = bool(settings.studio_api_url and settings.studio_api_key)
    if remote and post is None:
        import httpx

        post = httpx.Client(timeout=180.0).post
    return Providers(
        transcriber=providers_local.WhisperTranscriber(settings),
        writer=ApiScriptWriter(settings, post) if remote else ClaudeScriptWriter(settings),
        speaker=providers_local.VieneuSpeaker(settings),
        reader=providers_local.RapidOcrReader(),
    )
