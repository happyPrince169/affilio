"""The ffmpeg command of one Studio edit, built from a recipe (ADR 0020). Nothing is run here.

Everything a recipe can influence reaches ffmpeg as a number or a name this module chose. The
only free text in the command is three paths, and they are argv entries of their own or, for
the subtitle file, checked against a narrow alphabet before they enter the filter text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from affilio.core.config import Settings
from affilio.modules.media.export_profile import has_audio
from affilio.modules.media.probe import ProbeResult
from affilio.modules.studio.recipes import (
    ENGINE,
    PREVIEW,
    OutputProfile,
    Recipe,
    RecipeError,
    SubtitleTrack,
    recipe_id,
)

# Loudness: the target comes from the recipe; peak and range are the engine's.
TRUE_PEAK_DB = -1.5
LOUDNESS_RANGE = 11
MIN_SOURCE_EDGE = 240
BLUR_RADIUS = 28  # at 1920 high; with BLUR_POWER passes no letter can be read
BLUR_POWER = 3
BLUR_SIGMA = (16.0, 44.0)  # at 1920 high; 0.3 of a rectangle's height between these
# A path that needs no escaping inside a filter description. Studio names these files itself.
_FILTER_SAFE = re.compile(r"^/[A-Za-z0-9_./-]+$")


class RenderError(RecipeError):
    pass


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """What the plan needs to know about the source, as it is shown (rotation applied)."""

    width: int
    height: int
    duration_ms: int
    audio: bool

    @classmethod
    def from_probe(cls, probe: ProbeResult) -> SourceInfo:
        if not probe.width or not probe.height or not probe.duration_seconds:
            raise RenderError("source_unreadable", "the source has no picture size or duration")
        width, height = probe.width, probe.height
        if (probe.rotation or 0) % 180 == 90:
            width, height = height, width
        return cls(width, height, int(probe.duration_seconds * 1000), has_audio(probe))


@dataclass(frozen=True, slots=True)
class RenderPlan:
    recipe_id: str
    profile: OutputProfile
    duration_ms: int
    audio: bool
    video_filter: str
    args: tuple[str, ...]

    def describe(self) -> dict[str, object]:
        """What is recorded with a render. Paths are shown as placeholders."""
        return {
            "engine": ENGINE,
            "recipe_id": self.recipe_id,
            "profile": self.profile.key,
            "duration_ms": self.duration_ms,
            "audio": self.audio,
            "args": list(self.args[1:]),
        }


def _even(value: float) -> int:
    return max(2, int(value) // 2 * 2)


def _seconds(ms: int) -> str:
    return f"{ms // 1000}.{ms % 1000:03d}"


def _path(path: Path, what: str) -> str:
    # Absolute, so it can never be read as an option; no `..`, so it is the file it names.
    if not path.is_absolute() or ".." in path.parts:
        raise RenderError("path_refused", f"the {what} path must be absolute and plain")
    return str(path)


def _filter_path(path: Path, what: str) -> str:
    text = _path(path, what)
    if not _FILTER_SAFE.match(text):
        raise RenderError(
            "path_refused", f"the {what} path may hold letters, digits and . _ - / only"
        )
    return text


def _audio(
    recipe: Recipe, original: bool, voiced: bool, speed: float
) -> tuple[list[str], list[str]]:
    """Which sound the output gets, as (the mapping, the simple filter): the source's, the
    voice track's, both mixed, or none. A mix is one filter graph: ffmpeg refuses a simple
    filter on a stream that comes out of a graph."""
    if not (original or voiced):
        return ["-an"], []
    voice = getattr(recipe.audio, "voice", None)
    gain = voice.gain_db if voiced and voice is not None else 0.0
    under = getattr(recipe.audio, "original_gain_db", 0.0)
    chain: list[str] = []
    if voiced and not original:
        if gain:
            chain.append(f"volume={gain:.1f}dB")
        chain.append("apad")  # the voice track may end before the picture does
    if speed != 1.0:
        chain.append(f"atempo={speed:.3f}")
    if recipe.audio.loudness_lufs is not None:
        target = f"{recipe.audio.loudness_lufs:.1f}"
        chain.append(f"loudnorm=I={target}:TP={TRUE_PEAK_DB}:LRA={LOUDNESS_RANGE}")
    if original and voiced:
        quiet = f"[0:a:0]volume={under:.1f}dB[o];" if under else ""
        first = "[o]" if under else "[0:a:0]"
        graph = (
            f"{quiet}[1:a:0]volume={gain:.1f}dB[v];"
            f"{first}[v]amix=inputs=2:duration=first:normalize=0"
            + "".join(f",{step}" for step in chain)
            + "[a]"
        )
        return ["-filter_complex", graph, "-map", "[a]"], []
    return ["-map", "1:a:0" if voiced else "0:a:0"], chain


def video_filter(
    recipe: Recipe,
    source: SourceInfo,
    profile: OutputProfile,
    *,
    subtitles: Path | None = None,
    fonts_dir: Path | None = None,
) -> str:
    w, h = profile.width, profile.height
    steps: list[str] = []
    if recipe.crop.mode == "rect":
        rect = recipe.crop.rect
        assert rect is not None  # noqa: S101 - the schema guarantees it
        cw, ch = _even(source.width * rect.width), _even(source.height * rect.height)
        cx = min(int(source.width * rect.x), source.width - cw)
        cy = min(int(source.height * rect.y), source.height - ch)
        steps.append(f"crop={cw}:{ch}:{cx}:{cy}")
    if recipe.crop.mode == "fit":
        steps += [
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=lanczos",
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black",
        ]
    else:
        steps += [
            f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos",
            f"crop={w}:{h}",
        ]
    steps += ["setsar=1", f"fps={profile.fps}"]
    blur = getattr(recipe, "blur", None)
    if blur is not None:
        # The strip is cut out, blurred and laid back where it was, for the whole video.
        y = int(h * blur.top_pct / 100) // 2 * 2
        strip = min(_even(h * (blur.bottom_pct - blur.top_pct) / 100), h - y)
        luma = max(2, min(BLUR_RADIUS * h // 1920, strip // 4))
        steps.append(
            f"split[m][s];[s]crop={w}:{strip}:0:{y},"
            f"boxblur={luma}:{BLUR_POWER}:{max(1, luma // 2)}:{BLUR_POWER}[b];[m][b]overlay=0:{y}"
        )
    for index, rect in enumerate(getattr(recipe, "blur_rects", ())):
        # Each rectangle is cut out, blurred until no stroke is left and laid back in place.
        x = int(w * rect.left_pct / 100) // 2 * 2
        y = int(h * rect.top_pct / 100) // 2 * 2
        rw = min(_even(w * (rect.right_pct - rect.left_pct) / 100), w - x)
        rh = min(_even(h * (rect.bottom_pct - rect.top_pct) / 100), h - y)
        sigma = max(BLUR_SIGMA[0], min(BLUR_SIGMA[1], rh * 0.3)) * h / 1920
        # Only while text is there: the times are the source's, and nothing has changed
        # the clock yet at this point of the chain.
        when = "+".join(f"between(t,{a / 1000:.3f},{b / 1000:.3f})" for a, b in rect.spans)
        steps.append(
            f"split[m{index}][s{index}];[s{index}]crop={rw}:{rh}:{x}:{y},"
            f"gblur=sigma={sigma:.1f}:steps=2[b{index}];[m{index}][b{index}]overlay={x}:{y}"
            + (f":enable='{when}'" if when else "")
        )
    if subtitles is not None:
        # After scaling: the .ass file is laid out in output pixels.
        ass = f"ass=filename={_filter_path(subtitles, 'subtitle')}"
        if fonts_dir is not None:
            ass += f":fontsdir={_filter_path(fonts_dir, 'fonts')}"
        steps.append(ass)
    speed = getattr(recipe, "speed", 1.0)
    if speed != 1.0:
        # Last, so the subtitles keep the source's times; then the profile's frame rate again.
        steps += [f"setpts=PTS/{speed:.3f}", f"fps={profile.fps}"]
    steps.append("format=yuv420p")
    return ",".join(steps)


def plan(
    recipe: Recipe,
    source: SourceInfo,
    *,
    settings: Settings,
    source_path: Path,
    target_path: Path,
    subtitles_path: Path | None = None,
    track: SubtitleTrack | None = None,
    fonts_dir: Path | None = None,
    voice_path: Path | None = None,
    preview: bool = False,
) -> RenderPlan:
    """The exact command for this recipe and source. Raises `RenderError` when it cannot be."""
    profile = PREVIEW if preview else recipe.profile
    if min(source.width, source.height) < MIN_SOURCE_EDGE:
        raise RenderError("source_too_small", "the source picture is too small to edit")
    start = recipe.trim.start_ms
    end = min(recipe.trim.end_ms or source.duration_ms, source.duration_ms)
    if end - start < 1000:
        raise RenderError("trim_outside_source", "the trim leaves less than one second")
    duration = end - start
    speed = getattr(recipe, "speed", 1.0)
    out_duration = round(duration / speed)  # what the output lasts
    if target_path.suffix != ".mp4":
        raise RenderError("path_refused", "the output is an .mp4 file")
    with_subtitles = recipe.subtitles.enabled and subtitles_path is not None
    if with_subtitles and track is not None and track.cues and track.cues[-1].start_ms >= duration:
        raise RenderError("cue_after_end", "a subtitle starts after the video ends")
    original = source.audio and recipe.audio.original == "keep"
    voice = getattr(recipe.audio, "voice", None)
    voiced = voice is not None and voice.mode == "track"
    if voiced and voice_path is None:
        raise RenderError("voice_missing", "the recipe needs a voice track and none was given")
    audio = original or voiced
    audio_map, audio_filters = _audio(recipe, original, voiced, speed)
    vf = video_filter(
        recipe,
        source,
        profile,
        subtitles=subtitles_path if with_subtitles else None,
        fonts_dir=fonts_dir if with_subtitles else None,
    )
    gop = 2 * profile.fps
    threads = str(settings.studio_threads)
    args = [
        settings.media_ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        threads,
        "-ss",
        _seconds(start),
        "-t",
        _seconds(duration),
        "-i",
        _path(source_path, "source"),
        # The voice track is as long as the source and in its time: a trimmed render takes
        # the same stretch of it as of the picture (C1: a part of a long version).
        *(
            [
                *(
                    ["-ss", _seconds(start), "-t", _seconds(duration)]
                    if start or recipe.trim.end_ms
                    else []
                ),
                "-i",
                _path(voice_path, "voice"),
            ]
            if voiced and voice_path is not None
            else []
        ),
        "-map",
        "0:v:0",
        *audio_map,
        "-sn",
        "-dn",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-preset",
        profile.preset,
        "-crf",
        str(profile.crf),
        "-maxrate",
        f"{profile.max_bitrate_kbps}k",
        "-bufsize",
        f"{2 * profile.max_bitrate_kbps}k",
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(gop),
        "-keyint_min",
        str(gop),
        "-sc_threshold",
        "0",
        "-threads",
        threads,
    ]
    if audio:
        if audio_filters:
            args += ["-af", ",".join(audio_filters)]
        args += ["-c:a", "aac", "-b:a", f"{profile.audio_bitrate_kbps}k", "-ar", "48000"]
        args += ["-ac", "2"]
    if voiced or speed != 1.0:
        args += ["-t", _seconds(out_duration)]  # padded or mixed sound ends with the picture
    # bitexact: no encoder version or date in the file, so equal inputs give equal bytes with
    # one ffmpeg build. The source's own tags are left as ffmpeg carries them.
    args += ["-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"]
    args += ["-movflags", "+faststart", "-f", "mp4", _path(target_path, "output")]
    return RenderPlan(recipe_id(recipe), profile, out_duration, audio, vf, tuple(args))
