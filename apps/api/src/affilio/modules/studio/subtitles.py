"""ASS subtitles from a subtitle track and a recipe's style (ADR 0020). Text in, text out.

The file is laid out for one output profile: `PlayRes` equals the output frame, so every number
below is an output pixel. Line breaks are decided here, not by the renderer, so the same track
and style always give the same file. Subtitle text can never carry ASS override codes.
"""

from __future__ import annotations

from affilio.modules.studio.recipes import (
    OutputProfile,
    RecipeError,
    SubtitleStyle,
    SubtitleTrack,
    font_size_px,
    normalise_text,
)

STYLE_NAME = "Sub"
_ALIGNMENT = {"bottom": 2, "middle": 5, "top": 8}
# Keeps a backslash from starting \N, \n or \h; it has no width and never breaks a line.
_WORD_JOINER = "⁠"
LINE_HEIGHT = 1.25  # of the font size: how tall one line of text is taken to be
FRAME_MARGIN = 0.04  # of the frame height: a placed block never comes nearer the edge
PLATE_PADDING = 0.22  # of the font size: how far a version 3 plate reaches past the text


class SubtitleLayoutError(RecipeError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("subtitles_do_not_fit", "; ".join(problems), problems)


def escape(text: str) -> str:
    """Make text literal for libass: no override block can open, no escape can form."""
    return text.replace("\\", "\\" + _WORD_JOINER).replace("{", "\\{").replace("}", "\\}")


def wrap(text: str, max_chars: int) -> list[str]:
    """Greedy word wrap. Lines the writer made are kept; a word is never cut."""
    lines: list[str] = []
    for paragraph in normalise_text(text).split("\n"):
        current = ""
        for word in paragraph.split(" "):
            if not current:
                current = word
            elif len(current) + 1 + len(word) <= max_chars:
                current += " " + word
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    return lines


def layout_problems(track: SubtitleTrack, style: SubtitleStyle) -> list[str]:
    """Cues that would leave the safe area. Checked before anything is rendered."""
    problems = []
    for number, cue in enumerate(track.cues, start=1):
        lines = wrap(cue.text, style.max_chars_per_line)
        if len(lines) > style.max_lines:
            problems.append(f"cue {number}: {len(lines)} lines, {style.max_lines} allowed")
        longest = max((len(line) for line in lines), default=0)
        if longest > style.max_chars_per_line:
            problems.append(f"cue {number}: a word of {longest} characters is longer than a line")
    return problems


def timestamp(ms: int) -> str:
    """ASS time, H:MM:SS.cc. Centiseconds are cut, never rounded up into the next cue."""
    cs = ms // 10
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _colour(rgb: str, alpha: int = 0) -> str:
    r, g, b = rgb[1:3], rgb[3:5], rgb[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def build_ass(track: SubtitleTrack, style: SubtitleStyle, profile: OutputProfile) -> str:
    """The whole .ass file. Raises `SubtitleLayoutError` when a cue does not fit."""
    problems = layout_problems(track, style)
    if problems:
        raise SubtitleLayoutError(problems)
    size = font_size_px(style, profile)
    outline = round(size * style.outline_pct / 100, 1)
    side = round(profile.width * style.safe_area.side_pct / 100)
    vertical = {
        "bottom": round(profile.height * style.safe_area.bottom_pct / 100),
        "top": round(profile.height * style.safe_area.top_pct / 100),
        "middle": 0,
    }[style.position]
    box = style.background == "box"
    plate = getattr(style, "box_colour", None) if box else None  # version 3: its own colour
    centre = getattr(style, "centre_pct", None)
    place = ""
    if centre is not None:
        # A chosen height is where the source's own captions are, which may be lower than the
        # safe area: the tallest block a cue may be is kept inside the picture, no more.
        half = style.max_lines * size * LINE_HEIGHT / 2
        low = profile.height * FRAME_MARGIN + half
        high = profile.height * (1 - FRAME_MARGIN) - half
        y = round(min(max(profile.height * centre / 100, low), max(low, high)))
        place = f"{{\\an5\\pos({profile.width // 2},{y})}}"
    if plate is not None:
        outline = round(size * PLATE_PADDING, 1)
    fields = [
        STYLE_NAME,
        style.font,
        str(size),
        _colour(style.colour),
        _colour(style.colour),
        _colour(plate, 0) if plate else _colour(style.outline_colour, 0x60 if box else 0),
        _colour("#000000", 0x80),
        "-1" if style.bold else "0",
        "0",  # italic
        "0",  # underline
        "0",  # strike-out
        "100",
        "100",
        "0",  # spacing
        "0",  # angle
        "3" if box else "1",
        f"{outline:g}",
        "0",  # shadow
        str(_ALIGNMENT[style.position]),
        str(side),
        str(side),
        str(vertical),
        "1",
    ]
    out = [
        "[Script Info]",
        "; AFFILIO Studio, translate-reel@1",
        "ScriptType: v4.00+",
        f"PlayResX: {profile.width}",
        f"PlayResY: {profile.height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "YCbCr Matrix: TV.709",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: " + ",".join(fields),
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for cue in track.cues:
        text = "\\N".join(escape(line) for line in wrap(cue.text, style.max_chars_per_line))
        out.append(
            f"Dialogue: 0,{timestamp(cue.start_ms)},{timestamp(cue.end_ms)},{STYLE_NAME},,"
            f"0,0,0,,{place}{text}"
        )
    return "\n".join(out) + "\n"
