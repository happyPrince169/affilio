"""Editing recipes: what a Studio edit does to a source, as data (ADR 0020).

A recipe is a small JSON document. It chooses bounded parameters of an engine whose behaviour is
fixed in this repository; it never carries code, file paths, commands or filter text. A stored
recipe is immutable and named by the SHA-256 of its canonical JSON, so the same recipe, the same
inputs and the same engine give the same edit. A change is a new recipe.

No database, no files, no network here.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SCHEMA_VERSION = 1
ENGINE = "translate-reel@1"
ENGINE_V2 = "translate-reel@2"
ENGINE_V3 = "translate-reel@3"
ENGINE_V4 = "translate-reel@4"
MAX_RECIPE_BYTES = 16 * 1024
# Sized for a video of up to three hours (owner, 2026-12-14: long videos are voiced whole).
# Until then a track ended at ten minutes, 2,000 cues and 512 KiB.
MAX_TRACK_BYTES = 4 * 1024 * 1024
MAX_CUES = 20_000
MAX_CUE_CHARS = 200
MAX_DURATION_MS = 3 * 60 * 60 * 1000

RecipeErrorCode = Literal[
    "recipe_invalid", "recipe_too_large", "unsupported_version", "unsupported_engine"
]


class RecipeError(ValueError):
    """A recipe or subtitle track that may not be used. `problems` lists every reason."""

    def __init__(self, code: str, message: str, problems: list[str] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.problems = problems or [message]


# ------------------------------------------------------------------------- output profiles


@dataclass(frozen=True, slots=True)
class OutputProfile:
    """Where the engine's fixed encoding lives. A recipe names a profile, never its numbers."""

    key: str
    width: int
    height: int
    fps: int
    crf: int
    preset: str
    max_bitrate_kbps: int
    audio_bitrate_kbps: int


# The same picture and sound as the publishing export `reels-h264-v1` (media/exports.py), so the
# exporter finds nothing to do with a Studio render.
PROFILES: dict[str, OutputProfile] = {
    "reels-1080x1920-h264-v1": OutputProfile(
        key="reels-1080x1920-h264-v1",
        width=1080,
        height=1920,
        fps=30,
        crf=20,
        preset="medium",
        max_bitrate_kbps=12_000,
        audio_bitrate_kbps=160,
    ),
}
# A quick look before the real render. Never handed off as a final.
PREVIEW = OutputProfile(
    key="preview-540x960-h264-v1",
    width=540,
    height=960,
    fps=30,
    crf=30,
    preset="ultrafast",
    max_bitrate_kbps=2_500,
    audio_bitrate_kbps=96,
)

# Font families the engine may ask libass for. The image that renders must carry them (S1.1);
# libass silently substitutes a missing family, so the render step checks before it starts.
FontFamily = Literal["Be Vietnam Pro", "Noto Sans", "DejaVu Sans"]

# ------------------------------------------------------------------------------- the schema

_Frozen = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
Colour = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
Fraction01 = Annotated[float, Field(ge=0.0, le=1.0)]
Fraction100 = Annotated[float, Field(ge=0.0, le=100.0)]
MAX_BLUR_RECTS = 12
MAX_BLUR_SPANS = 40
Ms = Annotated[int, Field(ge=0, le=MAX_DURATION_MS)]


class CropRect(BaseModel):
    """A part of the source picture, as fractions of its width and height (after rotation)."""

    model_config = _Frozen

    x: Fraction01
    y: Fraction01
    width: Annotated[float, Field(ge=0.2, le=1.0)]
    height: Annotated[float, Field(ge=0.2, le=1.0)]

    @model_validator(mode="after")
    def _inside(self) -> CropRect:
        if self.x + self.width > 1.0 + 1e-9 or self.y + self.height > 1.0 + 1e-9:
            raise ValueError("the crop rectangle leaves the picture")
        return self


class Crop(BaseModel):
    """Composition only. `fit` keeps the whole picture (bars); `fill` covers the frame around
    the centre; `rect` covers it with a chosen part. There is no blur, cover or removal tool."""

    model_config = _Frozen

    mode: Literal["fit", "fill", "rect"] = "fill"
    rect: CropRect | None = None

    @model_validator(mode="after")
    def _rect_only_with_rect(self) -> Crop:
        if (self.mode == "rect") != (self.rect is not None):
            raise ValueError("`rect` is required with mode rect and not allowed otherwise")
        return self


class Trim(BaseModel):
    model_config = _Frozen

    start_ms: Annotated[int, Field(ge=0, le=MAX_DURATION_MS)] = 0
    end_ms: Annotated[int, Field(gt=0, le=MAX_DURATION_MS)] | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Trim:
        if self.end_ms is not None and self.end_ms - self.start_ms < 1000:
            raise ValueError("a trim keeps at least one second")
        return self


class SafeArea(BaseModel):
    """Margins subtitles stay out of, in percent of the frame. The floors keep text clear of
    the Reels interface whatever a recipe asks for."""

    model_config = _Frozen

    top_pct: Annotated[float, Field(ge=8.0, le=40.0)] = 14.0
    bottom_pct: Annotated[float, Field(ge=12.0, le=45.0)] = 20.0
    side_pct: Annotated[float, Field(ge=4.0, le=20.0)] = 6.0


class SubtitleStyle(BaseModel):
    model_config = _Frozen

    enabled: bool = True
    font: FontFamily = "Be Vietnam Pro"
    size_pct: Annotated[float, Field(ge=2.5, le=7.0)] = 3.6  # of the frame height
    bold: bool = True
    colour: Colour = "#FFFFFF"
    outline_colour: Colour = "#000000"
    outline_pct: Annotated[float, Field(ge=0.0, le=12.0)] = 6.0  # of the font size
    background: Literal["none", "box"] = "none"  # box: a plate behind the text itself only
    position: Literal["top", "middle", "bottom"] = "bottom"
    safe_area: SafeArea = SafeArea()
    max_chars_per_line: Annotated[int, Field(ge=10, le=42)] = 22
    max_lines: Annotated[int, Field(ge=1, le=3)] = 2


class Audio(BaseModel):
    model_config = _Frozen

    original: Literal["keep", "mute"] = "keep"
    # Integrated loudness target for kept sound; None leaves the level alone.
    loudness_lufs: Annotated[float, Field(ge=-23.0, le=-12.0)] | None = -14.0


class Recipe(BaseModel):
    """Schema version 1. Unknown fields are refused, so a typo cannot pass as a default."""

    model_config = _Frozen

    schema_version: Literal[1]
    engine: Literal["translate-reel@1"]
    output: Literal["reels-1080x1920-h264-v1"] = "reels-1080x1920-h264-v1"
    crop: Crop = Crop()
    trim: Trim = Trim()
    subtitles: SubtitleStyle = SubtitleStyle()
    audio: Audio = Audio()

    @property
    def profile(self) -> OutputProfile:
        return PROFILES[self.output]

    @model_validator(mode="after")
    def _text_fits(self) -> Recipe:
        problem = line_width_problem(self.subtitles, self.profile)
        if problem:
            raise ValueError(problem)
        return self


class Voice(BaseModel):
    """A voice track made for this edit (S1.2). `track`: the render needs one and uses it."""

    model_config = _Frozen

    mode: Literal["none", "track"] = "none"
    gain_db: Annotated[float, Field(ge=-12.0, le=6.0)] = 0.0


class AudioV2(Audio):
    voice: Voice = Voice()


class RecipeV2(Recipe):
    """Schema version 2: version 1 plus a voice track. With `original: mute` the voice is the
    only sound; with `keep` it is mixed over the original."""

    schema_version: Literal[2]  # type: ignore[assignment]
    engine: Literal["translate-reel@2"]  # type: ignore[assignment]
    audio: AudioV2 = AudioV2()


class SubtitleStyleV3(SubtitleStyle):
    """Version 3: a plate of its own colour, and a place chosen by height. The plate is opaque,
    so text placed over captions burned into the source hides them (owner, ADR 0023)."""

    size_pct: Annotated[float, Field(ge=2.5, le=7.0)] = 4.6
    max_chars_per_line: Annotated[int, Field(ge=10, le=42)] = 18
    box_colour: Colour = "#000000"  # used with `background: box`
    # Middle of the text, in percent of the frame height from the top. None: `position`.
    # A chosen height is not held to the safe area's top and bottom, only to the picture.
    centre_pct: Annotated[float, Field(ge=5.0, le=95.0)] | None = None


class BlurBand(BaseModel):
    """A strip across the whole frame, blurred for the whole video: where the source has
    captions of its speech burned in (ADR 0023). Percent of the frame height from the top."""

    model_config = _Frozen

    top_pct: Annotated[float, Field(ge=0.0, le=97.0)]
    bottom_pct: Annotated[float, Field(ge=3.0, le=100.0)]

    @model_validator(mode="after")
    def _a_strip(self) -> BlurBand:
        if not 3.0 <= self.bottom_pct - self.top_pct <= 35.0:
            raise ValueError("a blurred strip is 3 to 35 percent of the frame high")
        return self


class AudioV3(AudioV2):
    # How loud the source's own sound stays under a voice track. 0: as it is.
    original_gain_db: Annotated[float, Field(ge=-30.0, le=0.0)] = 0.0


class RecipeV3(RecipeV2):
    """Schema version 3: version 2 plus the output's speed, a quieter original under the voice,
    a blurred strip over the source's captions and the version 3 subtitle style. `speed`
    changes picture and sound together, after everything else; subtitle and voice times stay
    those of the source."""

    schema_version: Literal[3]  # type: ignore[assignment]
    engine: Literal["translate-reel@3"]  # type: ignore[assignment]
    subtitles: SubtitleStyleV3 = SubtitleStyleV3()
    audio: AudioV3 = AudioV3()
    speed: Annotated[float, Field(ge=0.75, le=1.5)] = 1.0
    blur: BlurBand | None = None


class BlurRect(BaseModel):
    """A rectangle of the output frame, blurred for the whole video: where the source has text
    burned in (ADR 0023). Percent of the frame's width and height, from its top left."""

    model_config = _Frozen

    left_pct: Fraction100
    top_pct: Fraction100
    right_pct: Fraction100
    bottom_pct: Fraction100
    # When, in milliseconds of the source (before `speed`), as [start, end] in order. Empty:
    # for the whole video.
    spans: Annotated[tuple[tuple[Ms, Ms], ...], Field(max_length=MAX_BLUR_SPANS)] = ()

    @model_validator(mode="after")
    def _a_rectangle(self) -> BlurRect:
        if self.right_pct - self.left_pct < 2.0 or self.bottom_pct - self.top_pct < 2.0:
            raise ValueError("a blurred rectangle is at least 2 percent wide and high")
        before = -1
        for start, end in self.spans:
            if start <= before or end - start < 100:
                raise ValueError("blur times are in order, apart, and at least 0.1 s long")
            before = end
        return self


class RecipeV4(RecipeV3):
    """Schema version 4: version 3 plus rectangles to blur, each where it is and no wider."""

    schema_version: Literal[4]  # type: ignore[assignment]
    engine: Literal["translate-reel@4"]  # type: ignore[assignment]
    blur_rects: Annotated[tuple[BlurRect, ...], Field(max_length=MAX_BLUR_RECTS)] = ()


# Every version that can be loaded. A stored recipe keeps the version it was written in: it
# is never rewritten, and its `recipe_id` never changes.
VERSIONS: dict[int, tuple[str, type[Recipe]]] = {
    1: (ENGINE, Recipe),
    2: (ENGINE_V2, RecipeV2),
    3: (ENGINE_V3, RecipeV3),
    4: (ENGINE_V4, RecipeV4),
}


# An average Latin glyph with Vietnamese marks is near half an em wide; 0.56 leaves headroom
# for bold. A real measurement needs the font file and belongs to the render check (S1.1).
EM_WIDTH = 0.56


def font_size_px(style: SubtitleStyle, profile: OutputProfile) -> int:
    return round(profile.height * style.size_pct / 100)


def line_width_problem(style: SubtitleStyle, profile: OutputProfile) -> str | None:
    usable = profile.width * (1 - 2 * style.safe_area.side_pct / 100)
    needed = style.max_chars_per_line * font_size_px(style, profile) * EM_WIDTH
    if needed > usable:
        fits = int(usable / (font_size_px(style, profile) * EM_WIDTH))
        return (
            f"{style.max_chars_per_line} characters at {style.size_pct}% do not fit between "
            f"the side margins (about {fits} do)"
        )
    return None


# --------------------------------------------------------------------- loading and identity


def _problems(exc: ValidationError) -> list[str]:
    out = []
    for error in exc.errors(include_url=False, include_input=False):
        where = ".".join(str(part) for part in error["loc"]) or "recipe"
        out.append(f"{where}: {error['msg']}")
    return out


def _parse(data: Any, limit: int, what: str) -> Any:
    if isinstance(data, str | bytes):
        raw = data.encode() if isinstance(data, str) else data
        if len(raw) > limit:
            raise RecipeError("recipe_too_large", f"the {what} is larger than {limit} bytes")
        try:
            return json.loads(raw.decode("utf-8"), parse_constant=_no_constants)
        except (ValueError, UnicodeDecodeError) as exc:
            raise RecipeError("recipe_invalid", f"the {what} is not JSON: {exc}") from None
    return data


def _no_constants(name: str) -> float:
    raise ValueError(f"{name} is not a number a recipe may hold")


def _strict_json(data: Any) -> str:
    # Validated as JSON so that strictness means JSON's types: no "1" for 1, no 1 for true.
    try:
        return json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RecipeError("recipe_invalid", f"not JSON data: {exc}") from None


def load_recipe(data: Any) -> Recipe:
    """Validate a recipe given as JSON text or a decoded object. Raises `RecipeError`.

    The version and engine are looked at first, so an unknown one is named as such instead of
    being reported as a list of unexpected fields. Each version is loaded by its own model;
    stored recipes are never upgraded.
    """
    data = _parse(data, MAX_RECIPE_BYTES, "recipe")
    if not isinstance(data, dict):
        raise RecipeError("recipe_invalid", "a recipe is a JSON object")
    version = data.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise RecipeError("recipe_invalid", "schema_version: an integer is required")
    if version not in VERSIONS:
        raise RecipeError(
            "unsupported_version", f"recipe schema version {version} is not supported"
        )
    engine, model = VERSIONS[version]
    if data.get("engine") != engine:
        raise RecipeError("unsupported_engine", "the recipe names an engine that does not exist")
    try:
        return model.model_validate_json(_strict_json(data), strict=True)
    except ValidationError as exc:
        problems = _problems(exc)
        raise RecipeError("recipe_invalid", "; ".join(problems), problems) from None


def canonical_json(model: BaseModel) -> str:
    """Every field written out, keys sorted, no spaces: the text a recipe is stored as."""
    return json.dumps(
        model.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def recipe_id(recipe: Recipe) -> str:
    """Name of a recipe: equal ids mean equal behaviour, defaults included."""
    return hashlib.sha256(canonical_json(recipe).encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------- subtitle track

# Format characters that reorder or hide text, and every control character.
_UNSAFE = re.compile(r"[\u0000-\u0009\u000b-\u001f\u007f-\u009f‎‏‪-‮⁦-⁩]")


class Cue(BaseModel):
    """One subtitle, timed on the output (after the trim)."""

    model_config = _Frozen

    start_ms: Annotated[int, Field(ge=0, le=MAX_DURATION_MS)]
    end_ms: Annotated[int, Field(gt=0, le=MAX_DURATION_MS)]
    text: Annotated[str, Field(min_length=1, max_length=MAX_CUE_CHARS)]

    @model_validator(mode="after")
    def _clean(self) -> Cue:
        if self.end_ms - self.start_ms < 100:
            raise ValueError("a cue lasts at least 0.1 s")
        if _UNSAFE.search(self.text):
            raise ValueError("control characters are not allowed in subtitle text")
        if not self.text.strip():
            raise ValueError("the text is empty")
        return self


class SubtitleTrack(BaseModel):
    """Content, not recipe: the words of one edit. Stored and versioned beside the recipe."""

    model_config = _Frozen

    language: Annotated[str, Field(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]
    cues: Annotated[tuple[Cue, ...], Field(max_length=MAX_CUES)]

    @model_validator(mode="after")
    def _in_order(self) -> SubtitleTrack:
        for before, after in zip(self.cues, self.cues[1:], strict=False):
            if after.start_ms < before.end_ms:
                raise ValueError(f"cues overlap or are out of order at {after.start_ms} ms")
        return self


def normalise_text(text: str) -> str:
    """NFC, so a Vietnamese letter typed as base + marks is one glyph for wrapping and fonts."""
    lines = (" ".join(line.split()) for line in unicodedata.normalize("NFC", text).split("\n"))
    return "\n".join(line for line in lines if line)


def load_track(data: Any) -> SubtitleTrack:
    data = _parse(data, MAX_TRACK_BYTES, "subtitle track")
    try:
        track = SubtitleTrack.model_validate_json(_strict_json(data), strict=True)
    except ValidationError as exc:
        problems = _problems(exc)
        raise RecipeError("recipe_invalid", "; ".join(problems), problems) from None
    cues = tuple(c.model_copy(update={"text": normalise_text(c.text)}) for c in track.cues)
    return track.model_copy(update={"cues": cues})
