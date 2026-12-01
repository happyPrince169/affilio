"""The ffmpeg commands Studio runs: working copy, shot boundaries, slate frames.

The original is only ever an input. One H.264 working copy then serves the browser preview,
shot detection and slate reading, so the 4K source is decoded once.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from fractions import Fraction
from pathlib import Path

from affilio.core.config import Settings
from affilio.modules.studio.timing import FrameMap, SourceAnalysis, working_size

WORKING_RECIPE = "studio-wc-v1"
DETECT_LONG_EDGE = 320
SLATE_LONG_EDGE = 1280
# Integer timestamps: ffmpeg prints `pts_time` with six significant digits only.
_PTS_RE = re.compile(rb"\bpts:(\d+)")
Beat = Callable[[], None]


class FfmpegError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def rate_text(rate: Fraction) -> str:
    return f"{rate.numerator}/{rate.denominator}"


def working_copy_args(
    settings: Settings, analysis: SourceAnalysis, source: Path, target: Path
) -> list[str]:
    fmap = analysis.frame_map
    width, height = working_size(analysis.width, analysis.height, settings.studio_working_long_edge)
    rate = rate_text(fmap.rate)
    offset = fmap.start_offset
    args = [
        settings.media_ffmpeg_path,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-threads",
        str(settings.studio_threads),
        "-i",
        str(source),
        "-map",
        "0:v:0",
        # The cloned tail only keeps `fps` from swallowing a short last frame; -frames:v cuts it.
        "-filter:v",
        f"setpts=PTS-STARTPTS,tpad=stop=8:stop_mode=clone,fps={rate}:round=near,scale={width}:{height}:flags=bicubic,setsar=1",
        "-frames:v",
        str(fmap.frame_count),
        "-c:v",
        "libx264",
        "-preset",
        settings.studio_working_preset,
        "-crf",
        str(settings.studio_working_crf),
        "-pix_fmt",
        "yuv420p",
        # No B-frames and a key frame every second: exact, cheap seeking.
        "-bf",
        "0",
        "-g",
        str(max(1, round(fmap.rate))),
        "-threads",
        str(settings.studio_threads),
    ]
    if analysis.has_audio:
        # Same shift as the picture, gaps filled: sample 0 belongs to working frame 0.
        args += [
            "-map",
            "0:a?",
            "-filter:a",
            f"asetpts=PTS-({offset.numerator}/{offset.denominator})/TB,"
            "aresample=48000:async=1:first_pts=0",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
        ]
    args += [
        "-t",
        f"{float(fmap.duration):.6f}",
        "-video_track_timescale",
        str(_timescale(fmap.rate)),
        "-map_metadata",
        "-1",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(target),
    ]
    return args


def _timescale(rate: Fraction) -> int:
    """A timescale in which every frame starts on an integer."""
    scale = rate.numerator
    while scale < 10_000:
        scale *= 10
    return scale


def _preexec(settings: Settings):
    nice = settings.studio_nice
    return (lambda: os.nice(nice)) if nice and os.name == "posix" else None


def run_ffmpeg(args: list[str], *, settings: Settings, timeout: float, beat: Beat) -> bytes:
    """Run to completion, calling `beat` while waiting (it raises to abort). Returns stderr."""
    with tempfile.TemporaryFile() as stderr:
        process = subprocess.Popen(  # noqa: S603 - fixed argv, no shell
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr,
            preexec_fn=_preexec(settings),
        )
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    process.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    beat()
                    if time.monotonic() > deadline:
                        raise FfmpegError(
                            "timeout", f"ffmpeg ran longer than {timeout:.0f}s"
                        ) from None
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        stderr.seek(0)
        output = stderr.read()
    if process.returncode != 0:
        raise FfmpegError(
            "ffmpeg_failed", output.decode("utf-8", "replace").strip()[-500:] or "ffmpeg failed"
        )
    return output


def count_packets(settings: Settings, path: Path) -> int:
    done = subprocess.run(  # noqa: S603
        [
            settings.media_ffprobe_path,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_packets",
            "-show_entries",
            "stream=nb_read_packets",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        timeout=600,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    try:
        return int(done.stdout.strip().rstrip(b",") or b"0")
    except ValueError:
        return 0


def detect_cuts(
    settings: Settings, path: Path, fmap: FrameMap, *, timeout: float, beat: Beat
) -> list[int]:
    """Working frames that start a new picture, by ffmpeg's scene score."""
    # `metadata=print` writes one line block per selected frame to stderr at info level.
    output = run_ffmpeg(
        [
            settings.media_ffmpeg_path,
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-loglevel",
            "info",
            "-threads",
            str(settings.studio_threads),
            "-i",
            str(path),
            "-an",
            "-vf",
            f"scale='if(gt(iw,ih),{DETECT_LONG_EDGE},-2)':'if(gt(iw,ih),-2,{DETECT_LONG_EDGE})',"
            f"select='gt(scene,{settings.studio_scene_threshold})',metadata=print",
            "-f",
            "null",
            "-",
        ],
        settings=settings,
        timeout=timeout,
        beat=beat,
    )
    ticks = _timescale(fmap.rate)  # the working copy's own timescale
    frames = {round(int(m) * fmap.rate / ticks) for m in _PTS_RE.findall(output)}
    return sorted(f for f in frames if 0 < f < fmap.frame_count)


def sample_gray(
    settings: Settings,
    path: Path,
    fmap: FrameMap,
    size: tuple[int, int],
    *,
    timeout: float,
    beat: Beat,
) -> Iterator[tuple[int, bytes, int, int]]:
    """Every `slate_step`-th working frame as 8-bit gray."""
    step = slate_step(settings, fmap)
    width, height = working_size(*size, SLATE_LONG_EDGE)
    process = subprocess.Popen(  # noqa: S603
        [
            settings.media_ffmpeg_path,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            str(settings.studio_threads),
            "-i",
            str(path),
            "-an",
            "-vf",
            f"select='not(mod(n,{step}))',scale={width}:{height}",
            "-vsync",
            "0",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        preexec_fn=_preexec(settings),
    )
    if process.stdout is None:  # pragma: no cover - PIPE always gives a stream
        raise FfmpegError("ffmpeg_failed", "no output stream")
    deadline = time.monotonic() + timeout
    index = 0
    try:
        while True:
            frame = process.stdout.read(width * height)
            if len(frame) < width * height:
                break
            yield index * step, frame, width, height
            index += 1
            beat()
            if time.monotonic() > deadline:
                raise FfmpegError("timeout", f"slate reading ran longer than {timeout:.0f}s")
        if process.wait() != 0:
            raise FfmpegError("ffmpeg_failed", "The working copy could not be decoded for slates")
    finally:
        process.stdout.close()
        if process.poll() is None:
            process.kill()
            process.wait()


def slate_step(settings: Settings, fmap: FrameMap) -> int:
    return max(1, round(float(fmap.rate) / settings.studio_slate_samples_per_second))


def merge_cuts(cuts: list[int], *, frame_count: int, min_frames: int, keep: set[int]) -> list[int]:
    """Boundaries [0, …, frame_count] with no automatic shot shorter than `min_frames`. Frames
    in `keep` (take and slate edges) always stay boundaries."""
    result = [0]
    for frame in sorted({*cuts, *keep}):
        if not 0 < frame < frame_count:
            continue
        if frame in keep:
            while len(result) > 1 and result[-1] not in keep and frame - result[-1] < min_frames:
                result.pop()
            if frame > result[-1]:
                result.append(frame)
        elif frame - result[-1] >= min_frames:
            result.append(frame)
    while len(result) > 1 and result[-1] not in keep and frame_count - result[-1] < min_frames:
        result.pop()
    return [*result, frame_count]
