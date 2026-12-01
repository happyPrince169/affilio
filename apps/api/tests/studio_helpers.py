"""Synthetic footage for Studio tests: grey-coded frames, VFR timing, QR slates, cuts."""

from __future__ import annotations

import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

import zxingcpp

from affilio.core.config import Settings
from affilio.modules.media.roots import MediaRootRegistry
from tests.media_helpers import FFMPEG, MediaDirs, build_settings

GREY_STEP = 3
GREY_BASE = 20


def ffmpeg(*args: str) -> None:
    subprocess.run(  # noqa: S603
        [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
        timeout=120,
    )


def grey_video(path: Path, *, frames: int, pts_expr: str = "N/30/TB", audio: bool = False) -> Path:
    """Frame i is a flat grey of GREY_BASE + i*GREY_STEP, shown at `pts_expr`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tone = (
        ["-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "pcm_s16le"] if audio else []
    )
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=black:s=64x64:r=30:d=10,"
        f"geq=lum='{GREY_BASE}+N*{GREY_STEP}':cb=128:cr=128,settb=1/90000,setpts='{pts_expr}'",
        *tone,
        "-frames:v",
        str(frames),
        "-vsync",
        "0",
        "-enc_time_base",
        "1:90000",
        "-video_track_timescale",
        "90000",
        "-c:v",
        "libx264",
        "-qp",
        "1",
        "-bf",
        "2",
        "-pix_fmt",
        "yuv420p",
        str(path),
    )
    return path


def grey_levels(path: Path, size: int = 64) -> list[int]:
    """Index of the grey shown on every frame of a video."""
    raw = subprocess.run(  # noqa: S603
        [
            *(FFMPEG, "-v", "error", "-i", str(path), "-vsync", "0", "-an"),
            *("-pix_fmt", "yuv420p", "-f", "rawvideo", "-"),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout
    frame = size * size * 3 // 2
    levels = []
    for start in range(0, len(raw), frame):
        luma = raw[start : start + size * size]
        levels.append(round((sum(luma) / len(luma) - GREY_BASE) / GREY_STEP))
    return levels


def slate_image(path: Path, payload: str, width: int = 640, height: int = 360) -> Path:
    image = memoryview(
        zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode).to_image(scale=6)
    )
    rows, cols = image.shape[0], image.shape[1]
    data = image.tobytes()
    canvas = bytearray(b"\xff" * (width * height))
    top, left = (height - rows) // 2, (width - cols) // 2
    for row in range(rows):
        start = (top + row) * width + left
        canvas[start : start + cols] = data[row * cols : (row + 1) * cols]
    path.write_bytes(f"P5 {width} {height} 255\n".encode() + bytes(canvas))
    return path


def slated_video(path: Path, parts: list[tuple[str, float]], tmp: Path) -> Path:
    """`parts`: (slate payload or "" for footage, seconds) one after another at 30 fps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    inputs: list[str] = []
    for index, (payload, seconds) in enumerate(parts):
        if payload:
            image = slate_image(tmp / f"slate{index}.pgm", payload)
            inputs += ["-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", str(image)]
        else:
            source = f"testsrc2=size=640x360:rate=30:duration={seconds}"
            inputs += ["-f", "lavfi", "-i", source]
    chains = "".join(f"[{i}:v]format=yuv420p,setsar=1,fps=30[v{i}];" for i in range(len(parts)))
    joined = "".join(f"[v{i}]" for i in range(len(parts)))
    ffmpeg(
        *inputs,
        "-filter_complex",
        f"{chains}{joined}concat=n={len(parts)}:v=1:a=0[out]",
        "-map",
        "[out]",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(path),
    )
    return path


def cut_video(path: Path) -> Path:
    """Three flat, very different pictures of one second each: cuts at frames 30 and 60."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(
        *[
            a
            for c in ("red", "white", "blue")
            for a in ("-f", "lavfi", "-i", f"color={c}:s=320x180:r=30:d=1")
        ],
        "-filter_complex",
        "[0:v][1:v][2:v]concat=n=3:v=1:a=0[out]",
        "-map",
        "[out]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(path),
    )
    return path


@dataclass
class StudioEnv:
    dirs: MediaDirs
    studio: Path
    settings: Settings

    @property
    def registry(self) -> MediaRootRegistry:
        return MediaRootRegistry.from_settings(self.settings)


def make_env(dirs: MediaDirs, **overrides: object) -> StudioEnv:
    studio = dirs.originals.parent / "studio"
    studio.mkdir(exist_ok=True)
    settings = build_settings(
        dirs,
        **{
            "media_studio_path": studio,
            "studio_settle_seconds": 0,
            "studio_min_free_bytes": 0,
            "studio_working_preset": "ultrafast",
            "studio_nice": 0,
            "studio_max_load_per_cpu": 1000.0,
            "studio_min_available_memory_mb": 0,
            "studio_yield_to_exports": False,
            **overrides,
        },
    )
    return StudioEnv(dirs, studio, settings)


def make_worker(env: StudioEnv, factory, *, host: str | None = None, **overrides: object):
    """A worker process of its own machine (several can live in one test)."""
    from affilio.worker.studio import StudioWorker

    name = host or f"test-{uuid.uuid4().hex[:8]}"
    settings = env.settings.model_copy(update={"studio_host_name": name, **overrides})
    return StudioWorker(settings, registry=env.registry, session_factory=factory)
