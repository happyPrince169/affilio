"""Frame mapping, slates and shot boundaries (no database)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import pytest

from affilio.modules.studio import slate, video
from affilio.modules.studio.timing import (
    FrameMap,
    TimingError,
    analyze_source,
    build_frame_map,
    working_size,
)
from tests.media_helpers import FFPROBE, build_settings, make_dirs, requires_ffmpeg
from tests.studio_helpers import cut_video, ffmpeg, grey_levels, grey_video, slate_image

TB = Fraction(1, 90000)
NTSC = Fraction(30000, 1001)


def test_cfr_maps_frame_to_frame_without_drift() -> None:
    # One hour of 29.97 fps: the last frame still maps exactly.
    pts = [i * 3003 for i in range(107_892)]
    fmap = build_frame_map(pts, TB, nominal=[NTSC])
    assert fmap.is_cfr and fmap.rate == NTSC
    assert fmap.frame_count == len(pts)
    assert fmap.source_frame(107_891) == 107_891
    assert fmap.seconds(107_892) == Fraction(107_892) / NTSC
    assert FrameMap.from_json(fmap.to_json()) == fmap
    assert len(fmap.to_json()["pts_runs"]) == 1  # compact


def test_vfr_keeps_the_last_frame_shown_and_survives_storage() -> None:
    pts = [0, 3000, 6000, 15000, 18000, 18100, 24000]  # a gap, then two frames close together
    fmap = build_frame_map(pts, TB, nominal=[Fraction(60)])
    assert not fmap.is_cfr and fmap.rate == 30
    assert fmap.positions == (0, 1, 2, 5, 6, 6, 8)
    assert [fmap.source_frame(n) for n in range(9)] == [0, 1, 2, 2, 2, 3, 5, 5, 6]
    assert fmap.source_range(2, 5) == (2, 3)
    assert fmap.source_seconds(3) == Fraction(1, 6)
    again = FrameMap.from_json(fmap.to_json())
    assert again == fmap and again.positions == fmap.positions


def test_bad_timestamps_are_refused() -> None:
    with pytest.raises(TimingError):
        build_frame_map([], TB)
    with pytest.raises(TimingError):
        build_frame_map([3000, 3000], TB)
    assert build_frame_map([0, 3000, 3000, 6000], TB).source_frame(1) == 2


def test_working_size_keeps_the_whole_frame() -> None:
    assert working_size(3840, 2160, 1920) == (1920, 1080)
    assert working_size(2160, 3840, 1920) == (1080, 1920)  # vertical stays vertical
    assert working_size(1280, 720, 1920) == (1280, 720)  # never enlarged
    assert working_size(4096, 1716, 1920) == (1920, 804)  # any shape, never cropped


def _convert(tmp_path: Path, source: Path):
    settings = build_settings(make_dirs(tmp_path / "roots"), studio_nice=0)
    analysis = analyze_source(FFPROBE, source, 60)
    target = tmp_path / "working.mp4"
    video.run_ffmpeg(
        video.working_copy_args(settings, analysis, source, target),
        settings=settings,
        timeout=120,
        beat=lambda: None,
    )
    assert video.count_packets(settings, target) == analysis.frame_map.frame_count
    return settings, analysis, target


@requires_ffmpeg
@pytest.mark.parametrize(
    ("name", "pts_expr", "cfr"),
    [
        ("cfr30", "N/30/TB", True),
        ("cfr25", "N/25/TB", True),
        ("ntsc", "N*1001/30000/TB", True),
        ("gaps", "(N+floor(N/5)*2)/30/TB", False),
        ("burst", "if(lt(N,40),N/30,40/30+(N-40)/60)/TB", False),
        ("phone", "(N/30+0.006*mod(N*7,5))/TB", False),  # jitter, frames close together
        ("tiny", "(N/30+0.002*mod(N*7,5))/TB", True),  # jitter far below one frame
    ],
)
def test_working_copy_shows_exactly_the_frames_the_map_says(
    tmp_path: Path, name: str, pts_expr: str, cfr: bool
) -> None:
    source = grey_video(tmp_path / f"{name}.mov", frames=60, pts_expr=pts_expr)
    before = source.read_bytes()
    _, analysis, target = _convert(tmp_path, source)
    fmap = analysis.frame_map
    assert fmap.is_cfr is cfr
    expected = [fmap.source_frame(n) for n in range(fmap.frame_count)]
    assert grey_levels(target) == expected
    assert analyze_source(FFPROBE, target, 60).frame_map.is_cfr  # the result itself is CFR
    assert source.read_bytes() == before


@requires_ffmpeg
def test_audio_is_kept_and_aligned(tmp_path: Path) -> None:
    source = grey_video(tmp_path / "sound.mov", frames=60, audio=True)
    _, analysis, target = _convert(tmp_path, source)
    assert analysis.has_audio
    out = analyze_source(FFPROBE, target, 60)
    assert out.has_audio and out.frame_map.start_offset == 0


@requires_ffmpeg
def test_late_video_start_does_not_shift_sound_against_picture(tmp_path: Path) -> None:
    """Sound starts 0.5 s before the picture: the copy begins with the picture, so the click
    at 1.0 s of the source must be heard 0.5 s into the copy."""
    import subprocess

    from tests.media_helpers import FFMPEG

    source = tmp_path / "late.mkv"
    ffmpeg(
        "-itsoffset", "0.5", "-f", "lavfi", "-i", "testsrc=s=64x64:r=30:d=2",
        "-f", "lavfi", "-i", "aevalsrc='if(between(t,1,1.02),0.9,0)':d=2.5:s=48000",
        "-c:v", "libx264", "-bf", "0", "-c:a", "pcm_s16le", str(source),
    )  # fmt: skip
    _, analysis, target = _convert(tmp_path, source)
    assert abs(float(analysis.frame_map.start_offset) - 0.5) < 0.002
    raw = subprocess.run(  # noqa: S603
        [FFMPEG, "-v", "error", "-i", str(target), "-ac", "1", "-ar", "48000", "-f", "s16le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout  # fmt: skip
    samples = memoryview(raw).cast("h")
    first = next(i for i, v in enumerate(samples) if abs(v) > 8000)
    assert abs(first / 48000 - 0.5) < 0.03


@requires_ffmpeg
def test_cut_detection_finds_exact_frames(tmp_path: Path) -> None:
    source = cut_video(tmp_path / "cuts.mp4")
    settings, analysis, target = _convert(tmp_path, source)
    found = video.detect_cuts(settings, target, analysis.frame_map, timeout=60, beat=lambda: None)
    assert found == [30, 60]


def test_boundaries_merge_short_shots_but_keep_take_edges() -> None:
    assert video.merge_cuts([5, 40, 44, 90], frame_count=100, min_frames=15, keep=set()) == [
        0,
        40,
        100,
    ]
    assert video.merge_cuts([36], frame_count=100, min_frames=15, keep={42, 97}) == [0, 42, 97, 100]


# ------------------------------------------------------------------------------ slates


def test_slate_round_trip_and_reading(tmp_path: Path) -> None:
    shoot, look = uuid.uuid4(), uuid.uuid4()
    payload = slate.encode(shoot, look)
    assert slate.decode(payload) == slate.SlatePayload(shoot, look)
    assert slate.decode(slate.encode(shoot, None)) == slate.SlatePayload(shoot, None)
    for bad in ("", "hello", "AFS1:x:-", "AFS2:" + str(shoot) + ":-", "https://example.com"):
        assert slate.decode(bad) is None
    image = slate_image(tmp_path / "s.pgm", payload).read_bytes()[-640 * 360 :]
    assert slate.read_gray(image, 640, 360) == [payload]
    other = slate_image(tmp_path / "o.pgm", "https://example.com").read_bytes()[-640 * 360 :]
    assert slate.read_gray(other, 640, 360) == []  # a product's own QR code is not a slate
    assert "<svg" in slate.svg(payload)


def test_takes_lie_between_slates() -> None:
    found = slate.runs([(0, "a"), (15, "a"), (30, "a"), (300, "b")], max_gap=90)
    assert [(r.payload, r.first, r.last) for r in found] == [("a", 0, 30), ("b", 300, 300)]
    spans, notes = slate.take_spans(found, frame_count=600, step=15, min_frames=15)
    assert spans == [slate.TakeSpan("a", 45, 286), slate.TakeSpan("b", 315, 600)]
    assert notes == []
    # The same slate held up again later starts another take.
    again = slate.runs([(0, "a"), (200, "a")], max_gap=90)
    assert len(again) == 2
    _, notes = slate.take_spans(
        slate.runs([(200, "a"), (590, "b")], max_gap=90), frame_count=600, step=15, min_frames=15
    )
    assert len(notes) == 2  # footage before the first slate, and a tail slate


def test_take_order_uses_time_then_names_and_keeps_manual_numbers() -> None:
    def at(hour: int | None, name: str, manual: int | None = None) -> slate.Orderable:
        stamp = datetime(2026, 12, 1, hour, tzinfo=UTC) if hour is not None else None
        return slate.Orderable(stamp, name, 0, manual or 0, manual is not None)

    assert slate.order_takes([at(11, "C2.MP4"), at(9, "C9.MP4")]) == [
        (2, "timestamp"),
        (1, "timestamp"),
    ]
    # One clip without a camera time: file names decide, and it is shown as less reliable.
    assert slate.order_takes([at(None, "C10.MP4"), at(9, "C9.MP4")]) == [
        (2, "sequence"),
        (1, "sequence"),
    ]
    assert slate.order_takes([at(9, "a", manual=2), at(8, "b"), at(10, "c")]) == [
        (2, "manual"),
        (1, "timestamp"),
        (3, "timestamp"),
    ]
