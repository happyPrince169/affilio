"""Deterministic mapping between source frames and CFR working-copy frames (F0).

Every number here is an integer or a Fraction. A source frame `i` with timestamp `pts[i]` (in
`time_base` units) lands on working frame

    k(i) = round_half_up((pts[i] - pts[0]) * time_base * rate)

which is the rule ffmpeg's `fps` filter applies to the same numbers, so the map describes the
file that was actually written. Working frame `n` shows the last source frame with k <= n.
When k(i) == i for every frame the source is CFR and the map is the identity.
"""

from __future__ import annotations

import json
import subprocess
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from typing import Any

MAP_VERSION = 1
STANDARD_RATES = tuple(
    Fraction(n, d)
    for n, d in (
        (12, 1),
        (15, 1),
        (24000, 1001),
        (24, 1),
        (25, 1),
        (30000, 1001),
        (30, 1),
        (48, 1),
        (50, 1),
        (60000, 1001),
        (60, 1),
        (100, 1),
        (120000, 1001),
        (120, 1),
    )
)
MAX_RATE = Fraction(240)
MIN_RATE = Fraction(1)


class TimingError(Exception):
    pass


def round_half_up(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def _positions(pts: Sequence[int], time_base: Fraction, rate: Fraction) -> tuple[int, ...]:
    step = time_base * rate
    num, den = step.numerator, step.denominator
    first = pts[0]
    return tuple((2 * (p - first) * num + den) // (2 * den) for p in pts)


@dataclass(frozen=True)
class FrameMap:
    rate: Fraction
    time_base: Fraction
    pts: tuple[int, ...]
    # Start of the video relative to the start of the container (seconds): audio is shifted by
    # the same amount so it stays in sync with working frame 0.
    start_offset: Fraction = Fraction(0)

    @cached_property
    def positions(self) -> tuple[int, ...]:
        return _positions(self.pts, self.time_base, self.rate)

    @property
    def is_cfr(self) -> bool:
        return self.positions == tuple(range(len(self.pts)))

    @property
    def frame_count(self) -> int:
        return self.positions[-1] + 1

    @property
    def duration(self) -> Fraction:
        return Fraction(self.frame_count) / self.rate

    def source_frame(self, working_frame: int) -> int:
        """Source frame shown at a working frame (clamped to the clip)."""
        if working_frame < 0:
            return 0
        return max(0, bisect_right(self.positions, working_frame) - 1)

    def source_range(self, in_frame: int, out_frame: int) -> tuple[int, int]:
        """Half-open source range behind a half-open working range."""
        return self.source_frame(in_frame), self.source_frame(out_frame - 1) + 1

    def working_frame(self, source_frame: int) -> int:
        return self.positions[source_frame]

    def source_seconds(self, source_frame: int) -> Fraction:
        """Exact source timestamp, from the first video frame."""
        return (self.pts[source_frame] - self.pts[0]) * self.time_base

    def seconds(self, working_frame: int) -> Fraction:
        return Fraction(working_frame) / self.rate

    def to_json(self) -> dict[str, Any]:
        runs: list[list[int]] = []
        for a, b in pairwise(self.pts):
            delta = b - a
            if runs and runs[-1][0] == delta:
                runs[-1][1] += 1
            else:
                runs.append([delta, 1])
        return {
            "version": MAP_VERSION,
            "type": "identity" if self.is_cfr else "resampled",
            "rate": [self.rate.numerator, self.rate.denominator],
            "time_base": [self.time_base.numerator, self.time_base.denominator],
            "start_offset": [self.start_offset.numerator, self.start_offset.denominator],
            "first_pts": self.pts[0],
            "pts_runs": runs,  # [delta, how many times] between consecutive source frames
            "source_frames": len(self.pts),
            "frames": self.frame_count,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> FrameMap:
        if data.get("version") != MAP_VERSION:
            raise TimingError("Unknown frame map version")
        pts = [int(data["first_pts"])]
        for delta, count in data["pts_runs"]:
            for _ in range(count):
                pts.append(pts[-1] + delta)
        return cls(
            rate=Fraction(*data["rate"]),
            time_base=Fraction(*data["time_base"]),
            pts=tuple(pts),
            start_offset=Fraction(*data["start_offset"]),
        )


def choose_rate(
    pts: Sequence[int], time_base: Fraction, nominal: Sequence[Fraction]
) -> tuple[Fraction, bool]:
    """(working rate, source is CFR). CFR sources keep their own rate exactly; VFR sources get
    the standard rate closest to their typical frame interval."""
    if len(pts) == 1:
        usable = [r for r in nominal if MIN_RATE <= r <= MAX_RATE]
        return (usable[0] if usable else Fraction(30)), True
    identity = tuple(range(len(pts)))
    # Broken recordings repeat a timestamp: the later frame wins, as in ffmpeg.
    deltas = sorted(b - a for a, b in pairwise(pts) if b > a)
    if not deltas:
        raise TimingError("All video frames share one timestamp")
    typical = 1 / (deltas[len(deltas) // 2] * time_base)
    for rate in (*nominal, *(r for r in STANDARD_RATES if abs(r / typical - 1) < 0.005)):
        if MIN_RATE <= rate <= MAX_RATE and _positions(pts, time_base, rate) == identity:
            return rate, True
    return min(STANDARD_RATES, key=lambda r: abs(r / typical - 1)), False


def build_frame_map(
    pts: Sequence[int],
    time_base: Fraction,
    *,
    nominal: Sequence[Fraction] = (),
    start_offset: Fraction = Fraction(0),
) -> FrameMap:
    if not pts:
        raise TimingError("The video has no frames")
    ordered = sorted(pts)
    rate, _ = choose_rate(ordered, time_base, nominal)
    return FrameMap(rate, time_base, tuple(ordered), start_offset)


# ---------------------------------------------------------------- reading the source


@dataclass(frozen=True)
class SourceAnalysis:
    frame_map: FrameMap
    width: int  # displayed size: rotated, square pixels
    height: int
    has_audio: bool
    recorded_at: str | None
    color: dict[str, str | None]


def _fraction(value: str | None) -> Fraction | None:
    try:
        return Fraction(value or "")
    except (ValueError, ZeroDivisionError):
        return None


def _ffprobe(ffprobe: str, args: list[str], path: Path, timeout: float) -> bytes:
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [ffprobe, "-v", "error", *args, str(path)],
            capture_output=True,
            timeout=timeout,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimingError("ffprobe timed out") from exc
    if done.returncode != 0:
        raise TimingError((done.stderr.decode("utf-8", "replace").strip() or "ffprobe")[:400])
    return done.stdout


def packet_timestamps(ffprobe: str, path: Path, timeout: float) -> list[int]:
    """Presentation timestamps of every displayed video packet (container only, no decode)."""
    out = _ffprobe(
        ffprobe,
        ["-select_streams", "v:0", "-show_entries", "packet=pts,flags", "-of", "csv=p=0"],
        path,
        timeout,
    )
    values: list[int] = []
    for line in out.decode("ascii", "replace").splitlines():
        fields = line.strip().rstrip(",").split(",")
        if not fields[0]:
            continue
        if fields[0] == "N/A":
            raise TimingError("A video packet has no timestamp")
        # 'D' marks packets an edit list discards: decoded, never shown.
        if len(fields) > 1 and "D" in fields[1]:
            continue
        values.append(int(fields[0]))
    return sorted(values)


def analyze_source(ffprobe: str, path: Path, timeout: float) -> SourceAnalysis:
    data = json.loads(
        _ffprobe(ffprobe, ["-show_format", "-show_streams", "-print_format", "json"], path, timeout)
    )
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise TimingError("No video stream")
    time_base = _fraction(video.get("time_base"))
    if not time_base:
        raise TimingError("The video stream has no time base")
    pts = packet_timestamps(ffprobe, path, timeout)
    if not pts:
        raise TimingError("The video has no frames")
    nominal = [
        r
        for r in (_fraction(video.get("r_frame_rate")), _fraction(video.get("avg_frame_rate")))
        if r
    ]
    format_start = _fraction((data.get("format") or {}).get("start_time")) or Fraction(0)
    frame_map = build_frame_map(
        pts, time_base, nominal=nominal, start_offset=pts[0] * time_base - format_start
    )
    sar = _fraction((video.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or Fraction(1)
    width, height = round(int(video["width"]) * sar), int(video["height"])
    rotation = 0
    for side in video.get("side_data_list") or []:
        rotation = int(float(side.get("rotation") or rotation))
    if "rotate" in (video.get("tags") or {}):
        rotation = int(float(video["tags"]["rotate"]))
    if rotation % 180:
        width, height = height, width
    tags = {
        k.lower(): v
        for k, v in {
            **(video.get("tags") or {}),
            **((data.get("format") or {}).get("tags") or {}),
        }.items()
    }
    return SourceAnalysis(
        frame_map=frame_map,
        width=width,
        height=height,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        recorded_at=tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time"),
        color={k: video.get(k) for k in ("color_transfer", "color_primaries", "color_space")},
    )


def working_size(width: int, height: int, long_edge: int) -> tuple[int, int]:
    """Whole frame, never cropped or enlarged; even dimensions."""
    scale = min(Fraction(1), Fraction(long_edge, max(width, height)))
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)
