"""Placing spoken lines on the timeline (S1.2, ADR 0021). Numbers in, numbers and argv out.

Each line was spoken in the source during a slot. Its Vietnamese may run longer. A line that
does not fit its slot is sped up, by at most `MAX_SPEED`. If that is not enough it takes the
silence around it: it may begin a little before its slot (`MAX_EARLY_MS`) when nothing is
being said there, and run past its slot; the lines after it then begin later, and catch up at
the next silence. No line begins more than `MAX_LATE_MS` after its own slot or runs past the
end of the video: what would is reported as not fitting, never cut and never sped up further.
The decisions are plain arithmetic, so the same lines always give the same track.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from affilio.core.config import Settings
from affilio.modules.studio.render import RenderError, _path

MAX_SPEED = 1.3  # owner's bound (2026-12-10)
GAP_MS = 80  # silence aimed for before the next line; a line may use it, never more
# Owner, 2026-12-15: "it can take the space before and the space after". How far a line
# may begin before its slot, and how late a line pushed by the ones before it may begin.
MAX_EARLY_MS = 800
MAX_LATE_MS = 1500
SAMPLE_RATE = 48_000
MAX_LINES = 400  # clips one ffmpeg command mixes; more are mixed in parts (`MIX_PART`)
MIX_PART = 100


@dataclass(frozen=True, slots=True)
class Slot:
    """Where a line was spoken in the source, on the output's timeline."""

    start_ms: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class Placement:
    start_ms: int
    speed: float  # 1.0 = as spoken; never above MAX_SPEED
    length_ms: int  # after the speed change
    fits: bool  # False: even sped up it runs into the next line or past the end
    borrowed_ms: int  # how much longer than its own slot it is
    shift_ms: int = 0  # where it begins against its slot: before (< 0) or after (> 0)


def fit(
    slots: list[Slot],
    spoken_ms: list[int],
    total_ms: int,
    *,
    max_speed: float = MAX_SPEED,
    max_early_ms: int = MAX_EARLY_MS,
    max_late_ms: int = MAX_LATE_MS,
    skip: frozenset[int] | set[int] = frozenset(),
) -> list[Placement]:
    """Decide speed and place for every line. `spoken_ms[i]` is how long line i's audio is.
    Lines whose numbers (from 1) are in `skip` are not spoken: they keep their slot and take
    no room from the others."""
    if len(slots) != len(spoken_ms):
        raise ValueError("one duration per line")
    for index, (slot, spoken) in enumerate(zip(slots, spoken_ms, strict=True)):
        if slot.end_ms <= slot.start_ms or spoken <= 0:
            raise ValueError(f"line {index + 1} has no length")
    voiced = [index for index in range(len(slots)) if index + 1 not in skip]
    following = dict(pairwise(voiced))
    out: dict[int, Placement] = {}
    bad: set[int] = set()
    run: list[int] = []  # the lines packed one against the next, up to this one
    previous_end = 0
    for index in voiced:
        slot, spoken = slots[index], spoken_ms[index]
        own = slot.end_ms - slot.start_ms
        # Rounded up: rounded down, a line sped up to fill its slot came out 1 ms too long
        # and was taken for one that does not fit (production, 2026-12-10).
        speed = 1.0 if spoken <= own else min(max_speed, math.ceil(spoken / own * 1000) / 1000)
        length = round(spoken / speed)
        # Until the next spoken line starts (or the video ends). The scripts are written for
        # `GAP_MS` less; a line a few hundredths of a second over is not worth losing a dub.
        limit = slots[following[index]].start_ms if index in following else total_ms
        earliest = max(previous_end, slot.start_ms - max_early_ms, 0)
        # At its own moment when it ends before the next line; earlier when that alone lets
        # it end in time; and after the line before it when that one is still being said.
        start = max(earliest, min(slot.start_ms, limit - length))
        run = [*run, index] if previous_end and start == previous_end else [index]
        fits = start - slot.start_ms <= max_late_ms and start + length <= total_ms
        if not fits:
            # The lines to blame are the long ones of the run, not the one they pushed.
            long = [
                k
                for k in run
                if out.get(k) is None or out[k].borrowed_ms > 0
                if k != index or length > own
            ]
            bad.update(long or [index])
        out[index] = Placement(
            start_ms=start,
            speed=speed,
            length_ms=length,
            fits=True,
            borrowed_ms=max(0, length - own),
            shift_ms=start - slot.start_ms,
        )
        previous_end = start + length
    placed: list[Placement] = []
    for index, slot in enumerate(slots):
        if index in out:
            item = out[index]
            if index in bad:
                item = Placement(
                    item.start_ms,
                    item.speed,
                    item.length_ms,
                    False,
                    item.borrowed_ms,
                    item.shift_ms,
                )
            placed.append(item)
        else:  # not spoken: its subtitle shows for as long as the source said it
            placed.append(Placement(slot.start_ms, 1.0, slot.end_ms - slot.start_ms, True, 0, 0))
    return placed


def overruns(placed: list[Placement]) -> list[int]:
    """Numbers (from 1) of the lines that need shorter words."""
    return [number for number, item in enumerate(placed, start=1) if not item.fits]


def mix_args(
    settings: Settings,
    clips: list[Path],
    placed: list[Placement],
    total_ms: int,
    target: Path,
) -> list[str]:
    """The ffmpeg command that lays the spoken lines on one mono track as long as the video.
    No line: a silent track, so a render never has to treat "nothing was said" differently."""
    if len(clips) != len(placed) or len(clips) > MAX_LINES:
        raise RenderError("voice_lines_refused", f"between 0 and {MAX_LINES} lines, one clip each")
    if target.suffix != ".wav":
        raise RenderError("path_refused", "the voice track is a .wav file")
    seconds = f"{total_ms // 1000}.{total_ms % 1000:03d}"
    args = [settings.media_ffmpeg_path, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]
    if not clips:
        args += ["-f", "lavfi", "-t", seconds, "-i", f"anullsrc=r={SAMPLE_RATE}:cl=mono"]
    else:
        for clip in clips:
            args += ["-i", _path(clip, "voice line")]
        steps = []
        for index, item in enumerate(placed):
            tempo = f"atempo={item.speed:.3f}," if item.speed != 1.0 else ""
            steps.append(
                f"[{index}:a:0]aresample={SAMPLE_RATE},aformat=channel_layouts=mono,{tempo}"
                f"adelay={item.start_ms}:all=1[l{index}]"
            )
        joined = "".join(f"[l{index}]" for index in range(len(placed)))
        steps.append(
            f"{joined}amix=inputs={len(placed)}:normalize=0:duration=longest,"
            f"apad,atrim=0:{seconds}[a]"
        )
        args += ["-filter_complex", ";".join(steps), "-map", "[a]"]
    args += ["-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le"]
    args += ["-fflags", "+bitexact", "-flags:a", "+bitexact", "-f", "wav", _path(target, "output")]
    return args
