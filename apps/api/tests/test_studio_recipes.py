"""Studio edit recipes, ASS subtitles and the render command (S1.0, no database, no network)."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import unicodedata
from itertools import pairwise
from pathlib import Path

import pytest

from affilio.modules.media.probe import FFprobe, ProbeResult
from affilio.modules.studio import recipes, render, subtitles, voice
from affilio.modules.studio.recipes import RecipeError, load_recipe, load_track, recipe_id
from tests.media_helpers import FFMPEG, FFPROBE, build_settings, make_dirs, requires_ffmpeg

GOLDEN = Path(__file__).parent / "golden" / "studio_recipes"
BASE = {"schema_version": 1, "engine": "translate-reel@1"}
SOURCE = render.SourceInfo(width=1920, height=1080, duration_ms=30_000, audio=True)


def golden(name: str, actual: str) -> None:
    """Compare with the stored file. `UPDATE_GOLDEN=1 uv run pytest …` rewrites it: read the
    diff before committing, because that file is the engine's promised behaviour."""
    path = GOLDEN / name
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.write_text(actual, encoding="utf-8")
    assert actual == path.read_text(encoding="utf-8"), f"{name} changed"


def recipe(**parts: object) -> recipes.Recipe:
    return load_recipe({**BASE, **parts})


def track() -> recipes.SubtitleTrack:
    return load_track((GOLDEN / "track_vi.json").read_bytes())


@pytest.fixture
def settings(tmp_path: Path):
    return build_settings(make_dirs(tmp_path), media_ffmpeg_path="ffmpeg", studio_threads=2)


def plan(settings, rec: recipes.Recipe, source: render.SourceInfo = SOURCE, **kwargs: object):
    values: dict = {
        "settings": settings,
        "source_path": Path("/media/sources/ws/clip.mp4"),
        "target_path": Path("/media/studio/ab/out.mp4"),
    }
    return render.plan(rec, source, **{**values, **kwargs})


def args_text(made: render.RenderPlan) -> str:
    return json.dumps(made.describe(), indent=2, ensure_ascii=False) + "\n"


# ----------------------------------------------------------------------------------- recipe


def test_default_recipe_is_written_out_in_full() -> None:
    made = recipe()
    golden("recipe_default.json", recipes.canonical_json(made) + "\n")
    assert recipe_id(made) == hashlib.sha256(recipes.canonical_json(made).encode()).hexdigest()


def test_identity_ignores_spelling_and_follows_meaning() -> None:
    plain = recipe()
    spelled = load_recipe(
        '{"engine":"translate-reel@1","subtitles":{"size_pct":3.6,"safe_area":{}},'
        '"audio":{"original":"keep"},"schema_version":1}'
    )
    assert recipe_id(spelled) == recipe_id(plain)
    assert recipe_id(recipe(audio={"original": "mute"})) != recipe_id(plain)
    # Reloading what was stored gives the same recipe.
    assert load_recipe(recipes.canonical_json(plain)) == plain


def test_a_recipe_cannot_be_changed_after_loading() -> None:
    made = recipe()
    with pytest.raises(Exception, match="frozen"):
        made.subtitles.size_pct = 7.0  # type: ignore[misc]


@pytest.mark.parametrize(
    ("data", "code"),
    [
        ({**BASE, "schema_version": 5}, "unsupported_version"),
        ({**BASE, "schema_version": 3}, "unsupported_engine"),  # version 3 has its own too
        ({**BASE, "schema_version": 2}, "unsupported_engine"),  # version 2 has its own engine
        ({"schema_version": 1, "engine": "translate-reel@2"}, "unsupported_engine"),
        ({**BASE, "schema_version": 0}, "unsupported_version"),
        ({**BASE, "schema_version": True}, "recipe_invalid"),
        ({**BASE, "schema_version": "1"}, "recipe_invalid"),
        ({"engine": "translate-reel@1"}, "recipe_invalid"),
        ({**BASE, "engine": "translate-reel@2"}, "unsupported_engine"),
        ({**BASE, "engine": "ffmpeg -i x"}, "unsupported_engine"),
        ([BASE], "recipe_invalid"),
        ("{not json", "recipe_invalid"),
        ('{"schema_version":1,"engine":"translate-reel@1","subtitles":{"size_pct":NaN}}', None),
        (json.dumps({**BASE, "x": "y" * recipes.MAX_RECIPE_BYTES}), "recipe_too_large"),
    ],
)
def test_wrong_documents_are_named(data: object, code: str | None) -> None:
    with pytest.raises(RecipeError) as caught:
        load_recipe(data)
    assert code is None or caught.value.code == code


@pytest.mark.parametrize(
    "parts",
    [
        {"filter": "drawbox"},  # unknown field
        {"ffmpeg_args": ["-vf", "delogo"]},
        {"output": "reels-1080x1920-h264-v1,delogo=x=1"},
        {"output": "4k"},
        {"crop": {"mode": "blur"}},
        {"crop": {"mode": "rect"}},  # no rectangle
        {"crop": {"mode": "fill", "rect": {"x": 0, "y": 0, "width": 1, "height": 1}}},
        {"crop": {"mode": "rect", "rect": {"x": 0.6, "y": 0, "width": 0.5, "height": 1}}},
        {"crop": {"mode": "rect", "rect": {"x": 0, "y": 0, "width": 0.05, "height": 1}}},
        {"crop": {"mode": "rect", "rect": {"x": "0", "y": 0, "width": 1, "height": 1}}},
        {"trim": {"start_ms": 5000, "end_ms": 5500}},
        {"trim": {"start_ms": -1}},
        {"trim": {"start_ms": 1.5}},
        {"subtitles": {"font": "Comic Sans"}},
        {"subtitles": {"font": "DejaVu Sans:fontsdir=/etc"}},
        {"subtitles": {"colour": "red"}},
        {"subtitles": {"colour": "#FFFFFF&H00"}},
        {"subtitles": {"size_pct": 12}},
        {"subtitles": {"size_pct": "4"}},
        {"subtitles": {"enabled": 1}},
        {"subtitles": {"max_lines": 6}},
        {"subtitles": {"safe_area": {"bottom_pct": 2}}},  # under the Reels buttons
        {"subtitles": {"safe_area": {"top_pct": 0}}},
        {"subtitles": {"size_pct": 7, "max_chars_per_line": 42}},  # cannot fit the width
        {"subtitles": {"style_override": "{\\pos(0,0)}"}},
        {"audio": {"original": "replace"}},
        {"audio": {"loudness_lufs": 0}},
        {"audio": {"filter": "volume=10"}},
    ],
)
def test_out_of_bounds_parameters_are_refused(parts: dict) -> None:
    with pytest.raises(RecipeError) as caught:
        recipe(**parts)
    assert caught.value.code == "recipe_invalid" and caught.value.problems


def test_every_problem_is_reported_with_its_place() -> None:
    with pytest.raises(RecipeError) as caught:
        recipe(subtitles={"size_pct": 99, "max_lines": 0}, audio={"original": "x"})
    places = " ".join(caught.value.problems)
    assert "subtitles.size_pct" in places and "subtitles.max_lines" in places
    assert "audio.original" in places and len(caught.value.problems) == 3


# -------------------------------------------------------------------------------- the track


@pytest.mark.parametrize(
    "cues",
    [
        [
            {"start_ms": 0, "end_ms": 2000, "text": "a"},
            {"start_ms": 1500, "end_ms": 3000, "text": "b"},
        ],
        [
            {"start_ms": 2000, "end_ms": 3000, "text": "a"},
            {"start_ms": 0, "end_ms": 1000, "text": "b"},
        ],
        [{"start_ms": 1000, "end_ms": 1000, "text": "a"}],
        [{"start_ms": 0, "end_ms": 50, "text": "a"}],
        [{"start_ms": 0, "end_ms": 2000, "text": ""}],
        [{"start_ms": 0, "end_ms": 2000, "text": "   "}],
        [{"start_ms": 0, "end_ms": 2000, "text": "a\x00b"}],
        [{"start_ms": 0, "end_ms": 2000, "text": "a\x1b[0m"}],
        [{"start_ms": 0, "end_ms": 2000, "text": "a‮b"}],  # right-to-left override
        [{"start_ms": 0, "end_ms": 2000, "text": "x" * 201}],
        [{"start_ms": "0", "end_ms": 2000, "text": "a"}],
        [{"start_ms": 0, "end_ms": 2000, "text": "a", "style": "Big"}],
    ],
)
def test_bad_tracks_are_refused(cues: list) -> None:
    with pytest.raises(RecipeError):
        load_track({"language": "vi", "cues": cues})


def test_track_language_and_size_are_checked() -> None:
    with pytest.raises(RecipeError):
        load_track({"language": "Vietnamese!", "cues": []})
    with pytest.raises(RecipeError) as caught:
        load_track(b" " * (recipes.MAX_TRACK_BYTES + 1))
    assert caught.value.code == "recipe_too_large"


def test_vietnamese_is_composed_before_anything_counts_it() -> None:
    typed = unicodedata.normalize("NFD", "Tiếng Việt  đủ dấu")  # base letters + marks
    assert len(typed) > len("Tiếng Việt  đủ dấu")
    loaded = load_track({"language": "vi", "cues": [{"start_ms": 0, "end_ms": 900, "text": typed}]})
    assert loaded.cues[0].text == "Tiếng Việt đủ dấu"
    assert unicodedata.is_normalized("NFC", loaded.cues[0].text)


# ------------------------------------------------------------------------------ subtitles


def test_ass_default_style() -> None:
    made = recipe()
    golden("subtitles_default.ass", subtitles.build_ass(track(), made.subtitles, made.profile))


def test_ass_box_on_top_and_preview_size() -> None:
    made = recipe(
        subtitles={
            "font": "Noto Sans",
            "position": "top",
            "background": "box",
            "bold": False,
            "colour": "#FFE600",
            "outline_colour": "#102030",
            "size_pct": 3.0,
            "max_chars_per_line": 26,
            "max_lines": 3,
            "safe_area": {"top_pct": 16, "bottom_pct": 24, "side_pct": 8},
        }
    )
    golden("subtitles_box_top.ass", subtitles.build_ass(track(), made.subtitles, made.profile))
    golden(
        "subtitles_box_top_preview.ass",
        subtitles.build_ass(track(), made.subtitles, recipes.PREVIEW),
    )


def test_subtitle_text_cannot_carry_ass_codes() -> None:
    hostile = "{\\pos(0,0)\\fs300}to\\N{\\an8}p\\h} {=0}"
    loaded = load_track(
        {"language": "vi", "cues": [{"start_ms": 0, "end_ms": 900, "text": hostile}]}
    )
    made = recipe(subtitles={"max_chars_per_line": 35, "size_pct": 2.5})
    line = subtitles.build_ass(loaded, made.subtitles, made.profile).splitlines()[-1]
    text = line.split(",", 9)[9]
    # Every brace is escaped, and every backslash is defused by the joiner that follows it.
    # The one \N left is the engine's own line break.
    assert text.count("\\N") == 1
    plain = text.replace("\\N", "").replace("\\{", "").replace("\\}", "")
    assert "{" not in plain and "}" not in plain
    assert plain.count("\\") == plain.count("\\\u2060") == 5
    # A line break in the text cannot add a second Dialogue line or a section.
    broken = load_track(
        {"language": "vi", "cues": [{"start_ms": 0, "end_ms": 900, "text": "a\n[Events]\nb"}]}
    )
    lines = subtitles.build_ass(broken, recipe(subtitles={"max_lines": 3}).subtitles, made.profile)
    assert lines.count("[Events]") == 2 and lines.count("\n[Events]\n") == 1
    assert lines.count("Dialogue:") == 1


def test_wrapping_is_greedy_and_keeps_the_writers_lines() -> None:
    assert subtitles.wrap("Sáng đó mình dậy trễ hai mươi phút", 22) == [
        "Sáng đó mình dậy trễ",
        "hai mươi phút",
    ]
    assert subtitles.wrap("một\nhai ba", 22) == ["một", "hai ba"]
    assert subtitles.wrap("  nhiều    khoảng   trắng ", 22) == ["nhiều khoảng trắng"]


def test_cues_that_do_not_fit_are_refused_before_rendering() -> None:
    long = {"start_ms": 0, "end_ms": 3000, "text": "chữ " * 30}
    word = {"start_ms": 4000, "end_ms": 6000, "text": "x" * 40}
    loaded = load_track({"language": "vi", "cues": [long, word]})
    made = recipe()
    with pytest.raises(subtitles.SubtitleLayoutError) as caught:
        subtitles.build_ass(loaded, made.subtitles, made.profile)
    assert caught.value.code == "subtitles_do_not_fit"
    assert [p.split(":")[0] for p in caught.value.problems] == ["cue 1", "cue 2"]


def test_timestamps_never_round_up() -> None:
    assert subtitles.timestamp(0) == "0:00:00.00"
    assert subtitles.timestamp(1999) == "0:00:01.99"
    assert subtitles.timestamp(59_999) == "0:00:59.99"
    assert subtitles.timestamp(3_661_230) == "1:01:01.23"


# --------------------------------------------------------------------------------- render


def test_render_fill_with_subtitles(settings) -> None:
    made = plan(
        settings,
        recipe(),
        subtitles_path=Path("/media/studio/ab/out.ass"),
        fonts_dir=Path("/app/fonts"),
        track=track().model_copy(update={"cues": track().cues[:4]}),
    )
    golden("render_fill_subtitles.json", args_text(made))


def test_render_rect_trim_mute(settings) -> None:
    rec = recipe(
        crop={"mode": "rect", "rect": {"x": 0.25, "y": 0.1, "width": 0.4, "height": 0.9}},
        trim={"start_ms": 1500, "end_ms": 21_750},
        audio={"original": "mute"},
        subtitles={"enabled": False},
    )
    made = plan(settings, rec, subtitles_path=Path("/media/studio/ab/out.ass"))
    golden("render_rect_trim_mute.json", args_text(made))
    assert "-an" in made.args and "ass=" not in made.video_filter


def test_render_fit_preview_without_normalising(settings) -> None:
    rec = recipe(crop={"mode": "fit"}, audio={"loudness_lufs": None})
    golden("render_fit_preview.json", args_text(plan(settings, rec, preview=True)))


def test_the_same_recipe_and_source_give_the_same_command(settings) -> None:
    first, second = plan(settings, recipe()), plan(settings, load_recipe(json.dumps(BASE)))
    assert first == second and first.recipe_id == recipe_id(recipe())


def test_rotated_and_silent_sources() -> None:
    probe = ProbeResult(duration_seconds=12.5, width=1920, height=1080, rotation=-90)
    info = render.SourceInfo.from_probe(probe)
    assert (info.width, info.height, info.duration_ms, info.audio) == (1080, 1920, 12_500, False)
    with pytest.raises(render.RenderError):
        render.SourceInfo.from_probe(ProbeResult(width=1920, height=1080))


def test_crop_stays_inside_an_odd_sized_picture() -> None:
    rec = recipe(crop={"mode": "rect", "rect": {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}})
    source = render.SourceInfo(width=853, height=481, duration_ms=5000, audio=False)
    first = render.video_filter(rec, source, rec.profile).split(",")[0]
    cw, ch, cx, cy = (int(n) for n in first.removeprefix("crop=").split(":"))
    assert cw % 2 == 0 and ch % 2 == 0 and cx + cw <= 853 and cy + ch <= 481


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"source_path": Path("clip.mp4")}, "path_refused"),
        ({"source_path": Path("-i")}, "path_refused"),
        ({"source_path": Path("/media/sources/../../etc/passwd")}, "path_refused"),
        ({"target_path": Path("out.mp4")}, "path_refused"),
        ({"target_path": Path("/media/studio/out.mkv")}, "path_refused"),
        ({"subtitles_path": Path("out.ass")}, "path_refused"),
        ({"subtitles_path": Path("/media/studio/a,delogo=x=1.ass")}, "path_refused"),
        ({"subtitles_path": Path("/media/studio/a:fontsdir=x.ass")}, "path_refused"),
        ({"subtitles_path": Path("/media/studio/it's.ass")}, "path_refused"),
        ({"subtitles_path": Path("/media/studio/a b.ass")}, "path_refused"),
        ({"subtitles_path": Path("/media/studio/a[0].ass")}, "path_refused"),
        (
            {"subtitles_path": Path("/media/studio/a.ass"), "fonts_dir": Path("/app/f;x")},
            "path_refused",
        ),
    ],
)
def test_paths_that_could_be_read_as_something_else_are_refused(settings, kwargs, code) -> None:
    with pytest.raises(render.RenderError) as caught:
        plan(settings, recipe(), **kwargs)
    assert caught.value.code == code


def test_plans_that_cannot_be_rendered_are_refused(settings) -> None:
    with pytest.raises(render.RenderError) as caught:
        plan(settings, recipe(trim={"start_ms": 29_500}))
    assert caught.value.code == "trim_outside_source"
    with pytest.raises(render.RenderError) as caught:
        plan(settings, recipe(), render.SourceInfo(160, 120, 30_000, True))
    assert caught.value.code == "source_too_small"
    with pytest.raises(render.RenderError) as caught:  # the last golden cue starts at nine minutes
        plan(settings, recipe(), subtitles_path=Path("/media/studio/a.ass"), track=track())
    assert caught.value.code == "cue_after_end"
    # A trim past the end is cut at the end.
    assert plan(settings, recipe(trim={"end_ms": 600_000})).duration_ms == 30_000


def test_nothing_in_a_command_comes_from_free_text(settings) -> None:
    """Whatever the recipe says, each argument is a known option, a number, a name the engine
    owns, or one of the three paths."""
    rec = recipe(
        crop={"mode": "rect", "rect": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5}},
        subtitles={"font": "DejaVu Sans", "colour": "#12ABef"},
    )
    made = plan(settings, rec, subtitles_path=Path("/media/studio/ab/out.ass"))
    assert not any(c in made.video_filter for c in "';[]\\\"")
    for arg in made.args:
        assert "\n" not in arg and "\x00" not in arg and "$" not in arg and "`" not in arg


# ---------------------------------------------------------------------- real ffmpeg, small


def _render(
    settings, tmp: Path, rec: recipes.Recipe, name: str, cues: recipes.SubtitleTrack | None
):
    source = tmp / "black.mp4"
    if not source.exists():
        subprocess.run(  # noqa: S603
            [
                FFMPEG,
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=black:s=640x360:r=30:d=2",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(source),
            ],
            check=True,
        )
    info = render.SourceInfo.from_probe(FFprobe(FFPROBE).probe(source))
    ass = None
    if cues is not None:
        ass = tmp / f"{name}.ass"
        ass.write_text(subtitles.build_ass(cues, rec.subtitles, recipes.PREVIEW), encoding="utf-8")
    target = tmp / f"{name}.mp4"
    made = render.plan(
        rec,
        info,
        settings=settings,
        source_path=source,
        target_path=target,
        subtitles_path=ass,
        track=cues,
        preview=True,
    )
    subprocess.run(list(made.args), check=True, stdin=subprocess.DEVNULL)  # noqa: S603
    return target


def _brightness(path: Path) -> tuple[float, float]:
    """Mean grey of the safe band where bottom subtitles sit, and of the margin under it."""
    raw = subprocess.run(  # noqa: S603
        [
            FFMPEG,
            "-loglevel",
            "error",
            "-ss",
            "1",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            "format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        check=True,
        capture_output=True,
    ).stdout
    width, height = recipes.PREVIEW.width, recipes.PREVIEW.height
    assert len(raw) == width * height
    rows = [raw[y * width : (y + 1) * width] for y in range(height)]
    edge = int(height * 0.80)  # the default bottom margin is 20 %

    def mean(part: list[bytes]) -> float:
        return sum(sum(row) for row in part) / (len(part) * width)

    return mean(rows[int(height * 0.6) : edge]), mean(rows[edge + 4 :])


@requires_ffmpeg
def test_a_real_render_shows_the_text_inside_the_safe_area(settings, tmp_path: Path) -> None:
    settings = settings.model_copy(update={"media_ffmpeg_path": FFMPEG})
    rec = recipe(subtitles={"font": "DejaVu Sans"})
    cues = load_track(
        {"language": "vi", "cues": [{"start_ms": 0, "end_ms": 1900, "text": "Phụ đề tiếng Việt"}]}
    )
    plain = _render(settings, tmp_path, rec, "plain", None)
    titled = _render(settings, tmp_path, rec, "titled", cues)
    probe = FFprobe(FFPROBE).probe(titled)
    assert (probe.width, probe.height, probe.pixel_format) == (540, 960, "yuv420p")
    assert probe.video_codec == "h264" and probe.audio_codec == "aac"
    assert probe.frame_rate == 30 and abs(probe.duration_seconds - 2.0) < 0.1
    band, margin = _brightness(titled)
    assert band > _brightness(plain)[0] + 1.0  # the text is there
    assert margin < 1.0  # and nothing is drawn under the safe line
    # The same plan again gives the same bytes (one ffmpeg build, same thread count).
    again = _render(settings, tmp_path, rec, "again", cues)
    assert again.read_bytes() == titled.read_bytes()


# ------------------------------------------------------------- version 2: a voice track (S1.2)

V2 = {"schema_version": 2, "engine": "translate-reel@2"}
VOICE = Path("/media/studio/ab/voice.wav")


def test_version_2_adds_a_voice_and_leaves_version_1_alone() -> None:
    dub = load_recipe({**V2, "audio": {"original": "mute", "voice": {"mode": "track"}}})
    golden("recipe_v2_dub.json", recipes.canonical_json(dub) + "\n")
    assert isinstance(dub, recipes.RecipeV2) and dub.audio.voice.mode == "track"
    # A stored version 1 recipe keeps its name and its meaning.
    old = recipe()
    assert type(old) is recipes.Recipe and not hasattr(old.audio, "voice")
    assert recipe_id(old) != recipe_id(load_recipe(V2))
    assert load_recipe(recipes.canonical_json(dub)) == dub
    for bad in (
        {**BASE, "audio": {"voice": {"mode": "track"}}},  # a voice in a version 1 recipe
        {**V2, "audio": {"voice": {"mode": "clone"}}},
        {**V2, "audio": {"voice": {"mode": "track", "gain_db": 30}}},
        {**V2, "audio": {"voice": {"mode": "track", "ref_audio": "/x.wav"}}},
    ):
        with pytest.raises(RecipeError):
            load_recipe(bad)


def test_render_with_a_voice_instead_of_the_original_sound(settings) -> None:
    dub = load_recipe({**V2, "audio": {"original": "mute", "voice": {"mode": "track"}}})
    made = plan(settings, dub, voice_path=VOICE)
    golden("render_v2_voice_only.json", args_text(made))
    assert made.audio and "1:a:0" in made.args and "0:a:0" not in made.args
    silent = render.SourceInfo(1920, 1080, 30_000, audio=False)
    assert (
        plan(settings, dub, silent, voice_path=VOICE).args == made.args
    )  # the source's sound is not needed
    with pytest.raises(render.RenderError) as caught:
        plan(settings, dub)
    assert caught.value.code == "voice_missing"
    with pytest.raises(render.RenderError):
        plan(settings, dub, voice_path=Path("voice.wav"))


def test_render_with_a_voice_over_the_original_sound(settings) -> None:
    over = load_recipe({**V2, "audio": {"voice": {"mode": "track", "gain_db": 3}}})
    golden("render_v2_voice_over.json", args_text(plan(settings, over, voice_path=VOICE)))
    none = load_recipe(V2)  # version 2 without a voice renders as version 1 does
    assert plan(settings, none).args == plan(settings, recipe()).args


V3 = {"schema_version": 3, "engine": "translate-reel@3"}
OVER = {"original": "keep", "original_gain_db": -14, "voice": {"mode": "track"}}
PLATE = {"background": "box", "colour": "#111111", "box_colour": "#FFD60A"}


def test_version_3_adds_speed_a_quiet_original_and_a_plate() -> None:
    made = load_recipe(
        {**V3, "speed": 1.1, "audio": OVER, "subtitles": {**PLATE, "centre_pct": 78}}
    )
    golden("recipe_v3_voice_over.json", recipes.canonical_json(made) + "\n")
    assert isinstance(made, recipes.RecipeV3)
    assert (made.subtitles.size_pct, made.subtitles.max_chars_per_line) == (4.6, 18)
    # Earlier versions keep their names and take none of the new fields.
    assert recipes.recipe_id(recipe()) == recipes.recipe_id(load_recipe(BASE))
    for old in (BASE, V2):
        with pytest.raises(RecipeError):
            load_recipe({**old, "speed": 1.1})
    for wrong in ({"speed": 2.0}, {"speed": 0.5}, {"audio": {"original_gain_db": 3}}):
        with pytest.raises(RecipeError):
            load_recipe({**V3, **wrong})
    with pytest.raises(RecipeError):
        load_recipe({**V3, "subtitles": {"centre_pct": 99}})


def test_render_of_a_voice_over_a_quiet_original_at_another_speed(settings) -> None:
    made = load_recipe({**V3, "speed": 1.25, "audio": OVER})
    done = plan(settings, made, voice_path=VOICE)
    golden("render_v3_voice_over_fast.json", args_text(done))
    args = list(done.args)
    # 30 s of source at 1.25: 24 s of output, and that is what the checks will expect.
    assert done.duration_ms == 24_000 and args[args.index("-t", 20) + 1] == "24.000"
    # The mix is one graph; ffmpeg refuses a simple filter after one.
    assert "-af" not in args and "atempo=1.250" in args[args.index("-filter_complex") + 1]
    assert "[0:a:0]volume=-14.0dB[o]" in args[args.index("-filter_complex") + 1]
    assert done.video_filter.endswith("setpts=PTS/1.250,fps=30,format=yuv420p")
    # Slower, without a voice: the source's sound at the same speed, by a simple filter.
    slow = plan(settings, load_recipe({**V3, "speed": 0.9}))
    assert slow.duration_ms == 33_333 and "-filter_complex" not in slow.args
    assert slow.args[slow.args.index("-af") + 1].startswith("atempo=0.900,loudnorm")
    # Speed 1 without a voice is the version 1 command, argument for argument.
    assert plan(settings, load_recipe(V3)).args == plan(settings, recipe()).args


def test_a_plate_of_its_own_colour_placed_by_height() -> None:
    wide = {**PLATE, "max_lines": 3}
    made = load_recipe({**V3, "subtitles": {**wide, "centre_pct": 78}})
    text = subtitles.build_ass(track(), made.subtitles, made.profile)
    golden("subtitles_v3_plate_placed.ass", text)
    style = next(line for line in text.splitlines() if line.startswith("Style: "))
    # Opaque plate in the recipe's colour (BGR), BorderStyle 3.
    assert "&H000AD6FF" in style and ",3," in style
    events = [line for line in text.splitlines() if line.startswith("Dialogue: ")]
    assert events and all("{\\an5\\pos(540,1498)}" in line for line in events)
    # Lower than the picture can hold three lines: moved up until the block is inside it.
    low = load_recipe({**V3, "subtitles": {**wide, "centre_pct": 95}})
    assert "\\pos(540,1678)" in subtitles.build_ass(track(), low.subtitles, low.profile)
    # No height given: placed by `position`, as before.
    plain = load_recipe({**V3, "subtitles": wide})
    assert "\\pos" not in subtitles.build_ass(track(), plain.subtitles, plain.profile)


def test_the_sources_captions_are_blurred_in_a_strip(settings) -> None:
    made = load_recipe({**V3, "blur": {"top_pct": 74.5, "bottom_pct": 87.5}})
    done = plan(settings, made, subtitles_path=Path("/media/studio/ab/out.ass"))
    golden("render_v3_blur_strip.json", args_text(done))
    # Cut out, blurred, laid back in place: after scaling, before the Vietnamese subtitles.
    strip = "split[m][s];[s]crop=1080:248:0:1430,boxblur=28:3:14:3[b];[m][b]overlay=0:1430"
    assert f"fps=30,{strip},ass=filename=" in done.video_filter
    # The same strip of the smaller preview picture.
    small = plan(settings, made, preview=True).video_filter
    assert "crop=540:124:0:714,boxblur=14:3:7:3[b];[m][b]overlay=0:714" in small
    assert "split" not in plan(settings, load_recipe(V3)).video_filter
    for wrong in ({"top_pct": 80, "bottom_pct": 81}, {"top_pct": 10, "bottom_pct": 90}):
        with pytest.raises(RecipeError):
            load_recipe({**V3, "blur": wrong})
    with pytest.raises(RecipeError):  # not a thing of earlier versions
        load_recipe({**V2, "blur": {"top_pct": 70, "bottom_pct": 80}})


V4 = {"schema_version": 4, "engine": "translate-reel@4"}


def test_version_4_blurs_rectangles_where_text_is(settings) -> None:
    rects = [
        {"left_pct": 13.5, "top_pct": 8.5, "right_pct": 86.5, "bottom_pct": 19.5},
        {
            "left_pct": 8.5,
            "top_pct": 68.5,
            "right_pct": 91.5,
            "bottom_pct": 79.5,
            "spans": [[1500, 6500], [9000, 12250]],
        },
    ]
    made = load_recipe({**V4, "blur_rects": rects})
    golden("recipe_v4_blur_rects.json", recipes.canonical_json(made) + "\n")
    done = plan(settings, made, subtitles_path=Path("/media/studio/ab/out.ass"))
    golden("render_v4_blur_rects.json", args_text(done))
    # Each is cut out, blurred and laid back, one after the other, before the subtitles.
    blur = "gblur=sigma=44.0:steps=2"
    first = f"split[m0][s0];[s0]crop=788:210:144:162,{blur}[b0];[m0][b0]overlay=144:162"
    # The second only while its text shows, by the source's clock.
    second = (
        f"split[m1][s1];[s1]crop=896:210:90:1314,{blur}[b1];[m1][b1]overlay=90:1314"
        ":enable='between(t,1.500,6.500)+between(t,9.000,12.250)'"
    )
    assert f"fps=30,{first},{second},ass=filename=" in done.video_filter
    small = plan(settings, made, preview=True).video_filter
    assert "crop=394:104:72:80,gblur=sigma=15.6:steps=2" in small  # the same place, half the size
    # Version 3 recipes keep their names and know nothing of rectangles.
    assert recipes.recipe_id(load_recipe(V3)) != recipes.recipe_id(load_recipe(V4))
    with pytest.raises(RecipeError):
        load_recipe({**V3, "blur_rects": rects})
    sliver = {"left_pct": 10, "top_pct": 10, "right_pct": 11, "bottom_pct": 50}
    backwards = {**rects[0], "spans": [[5000, 9000], [1000, 2000]]}
    brief = {**rects[0], "spans": [[5000, 5050]]}
    for wrong in ([sliver], rects * 7, [{**rects[0], "right_pct": 120}], [backwards], [brief]):
        with pytest.raises(RecipeError):
            load_recipe({**V4, "blur_rects": wrong})


def test_lines_are_sped_up_within_the_bound_and_never_cut() -> None:
    slots = [
        voice.Slot(0, 1200),
        voice.Slot(1500, 3000),
        voice.Slot(3100, 4000),
        voice.Slot(9000, 9500),
    ]
    placed = voice.fit(slots, [1000, 1800, 1500, 2000], total_ms=10_000)
    first, second, third, last = placed
    assert (first.speed, first.length_ms, first.fits, first.borrowed_ms) == (1.0, 1000, True, 0)
    # 1.8 s in a 1.5 s slot: sped up 1.2 times and exactly in place.
    assert (second.speed, second.length_ms, second.fits) == (1.2, 1500, True)
    # 1.5 s in 0.9 s: the bound, then the silence after it (5.9 s until the next line).
    assert (third.speed, third.length_ms, third.fits) == (1.3, 1154, True)
    assert third.borrowed_ms == 254
    # 2 s in 0.5 s with one second left of the video: it begins in the silence before its
    # slot and ends with the video (owner, 2026-12-15: a line may take the space around it).
    assert (last.speed, last.fits, last.shift_ms) == (1.3, True, -538)
    assert last.start_ms + last.length_ms == 10_000 and voice.overruns(placed) == []
    # Kept in its slot, it does not fit and says so.
    pinned = voice.fit(
        slots, [1000, 1800, 1500, 2000], total_ms=10_000, max_early_ms=0, max_late_ms=0
    )
    assert pinned[:3] == placed[:3] and not pinned[3].fits and voice.overruns(pinned) == [4]
    assert max(item.speed for item in placed) <= voice.MAX_SPEED == 1.3
    assert voice.fit(slots, [1000, 1800, 1500, 2000], total_ms=10_000) == placed
    # A line that runs past the next one's start pushes it later; it never overlaps it.
    tight = voice.fit([voice.Slot(0, 1000), voice.Slot(1100, 2000)], [1500, 500], total_ms=3000)
    assert tight[0].fits and tight[1].fits
    assert (tight[0].start_ms, tight[0].length_ms) == (0, 1154)
    assert (tight[1].start_ms, tight[1].shift_ms) == (1154, 54)
    # Kept in their slots, the first one does not fit.
    still = voice.fit(
        [voice.Slot(0, 1000), voice.Slot(1100, 2000)],
        [1500, 500],
        total_ms=3000,
        max_early_ms=0,
        max_late_ms=0,
    )
    assert not still[0].fits and still[1].fits
    # It may use the short silence before it: 25 ms over the gap is no reason to lose a dub.
    near = voice.fit([voice.Slot(0, 920), voice.Slot(1040, 2000)], [1280, 500], total_ms=3000)
    assert (near[0].speed, near[0].length_ms, near[0].fits) == (1.3, 985, True)
    # A line sped up to fill its slot fits it, whatever the rounding (lines measured on
    # production, 2026-12-10: each came out 1 ms long and cost the video its voice).
    for spoken, own in ((3280, 2580), (2640, 2600), (2640, 2580), (2480, 2440)):
        (exact, _) = voice.fit(
            [voice.Slot(0, own), voice.Slot(own, own + 900)], [spoken, 500], total_ms=9000
        )
        assert exact.fits and exact.length_ms <= own and exact.speed <= voice.MAX_SPEED
    with pytest.raises(ValueError):
        voice.fit(slots, [1000], total_ms=10_000)
    with pytest.raises(ValueError):
        voice.fit([voice.Slot(5, 5)], [100], total_ms=1000)


def test_voice_track_command(settings) -> None:
    slots = [voice.Slot(300, 1800), voice.Slot(2000, 3000)]
    placed = voice.fit(slots, [1400, 1250], total_ms=5000)
    clips = [Path("/scratch/e/line-1.wav"), Path("/scratch/e/line-2.wav")]
    made = voice.mix_args(settings, clips, placed, 5000, Path("/scratch/e/voice.wav"))
    golden("voice_mix.json", json.dumps(made[1:], indent=2) + "\n")
    empty = voice.mix_args(settings, [], [], 5000, Path("/scratch/e/voice.wav"))
    assert "anullsrc=r=48000:cl=mono" in empty and "-filter_complex" not in empty
    for clips_, target in (
        (clips[:1], Path("/scratch/e/voice.wav")),
        (clips, Path("/scratch/e/voice.mp3")),
    ):
        with pytest.raises(render.RenderError):
            voice.mix_args(settings, clips_, placed, 5000, target)
    with pytest.raises(render.RenderError):
        voice.mix_args(
            settings, [Path("line.wav"), clips[1]], placed, 5000, Path("/scratch/e/v.wav")
        )


def _tone(path: Path, seconds: float, hz: int) -> Path:
    subprocess.run(  # noqa: S603
        [
            FFMPEG,
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={hz}:duration={seconds}",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(path),
        ],
        check=True,
    )
    return path


def _loud(path: Path, start: float, length: float) -> float:
    """Mean level in dB of a stretch of a file's sound."""
    out = subprocess.run(  # noqa: S603
        [
            FFMPEG,
            "-nostdin",
            "-hide_banner",
            "-ss",
            str(start),
            "-t",
            str(length),
            "-i",
            str(path),
            "-vn",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        check=True,
    ).stderr.decode()
    return float(out.split("mean_volume:")[1].split("dB")[0])


@requires_ffmpeg
def test_a_real_voice_track_puts_each_line_where_it_belongs(settings, tmp_path: Path) -> None:
    settings = settings.model_copy(update={"media_ffmpeg_path": FFMPEG})
    clips = [_tone(tmp_path / "a.wav", 1.0, 440), _tone(tmp_path / "b.wav", 2.6, 880)]
    slots = [voice.Slot(500, 1500), voice.Slot(3000, 5000)]
    placed = voice.fit(slots, [1000, 2600], total_ms=6000)
    assert placed[1].speed == 1.3 and placed[1].length_ms == 2000
    track = tmp_path / "voice.wav"
    subprocess.run(voice.mix_args(settings, clips, placed, 6000, track), check=True)  # noqa: S603
    facts = (
        subprocess.run(  # noqa: S603
            [
                FFPROBE,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_name,sample_rate,channels:format=duration",
                "-of",
                "csv=p=0",
                str(track),
            ],
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .split()
    )
    assert facts[0] == "pcm_s16le,48000,1" and abs(float(facts[1]) - 6.0) < 0.02
    assert _loud(track, 0.6, 0.8) > -30 and _loud(track, 3.1, 1.8) > -30  # the two lines
    assert (
        _loud(track, 1.7, 1.1) < -70 and _loud(track, 5.2, 0.7) < -70
    )  # silence between and after
    again = tmp_path / "again.wav"
    subprocess.run(voice.mix_args(settings, clips, placed, 6000, again), check=True)  # noqa: S603
    assert again.read_bytes() == track.read_bytes()
    # Rendered with the voice instead of the source's own sound.
    source = tmp_path / "black.mp4"
    subprocess.run(  # noqa: S603
        [
            FFMPEG,
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=640x360:r=30:d=6",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=200:duration=6",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )
    dub = load_recipe(
        {**V2, "audio": {"original": "mute", "voice": {"mode": "track"}, "loudness_lufs": None}}
    )
    target = tmp_path / "dub.mp4"
    made = render.plan(
        dub,
        render.SourceInfo.from_probe(FFprobe(FFPROBE).probe(source)),
        settings=settings,
        source_path=source,
        target_path=target,
        voice_path=track,
        preview=True,
    )
    subprocess.run(list(made.args), check=True, stdin=subprocess.DEVNULL)  # noqa: S603
    out = FFprobe(FFPROBE).probe(target)
    assert out.audio_codec == "aac" and abs(out.duration_seconds - 6.0) < 0.1
    assert (
        _loud(target, 0.6, 0.8) > -30 and _loud(target, 1.8, 1.0) < -60
    )  # the 200 Hz tone is gone


def test_lines_take_the_silence_around_them_within_limits() -> None:
    """A long line begins early when nothing is said before it, the lines after it begin
    later and catch up at the next silence; past the limits the long line is to blame."""
    slots = [
        voice.Slot(1000, 2000),
        voice.Slot(2100, 3000),
        voice.Slot(3100, 4000),
        voice.Slot(8000, 9000),
    ]
    # Line 1: 2.6 s spoken, 2 s at the top speed, in a 1 s slot with 1 s of silence before.
    placed = voice.fit(slots, [2600, 900, 900, 900], total_ms=10_000)
    first, second, third, last = placed
    assert (first.start_ms, first.length_ms, first.shift_ms) == (200, 2000, -800)  # early
    assert (second.start_ms, second.shift_ms) == (2200, 100)  # pushed 0.1 s
    assert (third.start_ms, third.shift_ms) == (3100, 0)  # caught up
    assert last.shift_ms == 0 and voice.overruns(placed) == []
    assert all(a.start_ms + a.length_ms <= b.start_ms for a, b in pairwise(placed))
    # The same lines always give the same places.
    assert voice.fit(slots, [2600, 900, 900, 900], total_ms=10_000) == placed
    # Too long for the limits: the long line is named, not the ones it pushed.
    far = voice.fit(slots, [6000, 900, 900, 900], total_ms=10_000)
    assert voice.overruns(far) == [1]
    # A line that is not spoken takes no room and keeps its slot.
    skipped = voice.fit(slots, [6000, 900, 900, 900], total_ms=10_000, skip={1})
    assert voice.overruns(skipped) == [] and [p.shift_ms for p in skipped] == [0, 0, 0, 0]
    assert (skipped[0].start_ms, skipped[0].length_ms) == (1000, 1000)
    # Nothing begins before the video does or ends after it.
    edge_slots = [voice.Slot(100, 600), voice.Slot(1000, 1900), voice.Slot(9000, 9900)]
    edge = voice.fit(edge_slots, [1300, 500, 2000], total_ms=10_000)
    assert (edge[0].start_ms, edge[0].shift_ms) == (0, -100) and edge[1].start_ms == 1000
    assert edge[2].start_ms + edge[2].length_ms <= 10_000 and voice.overruns(edge) == []


def test_a_heavier_measure_is_taken_only_where_the_lighter_ones_were_not_enough() -> None:
    """Owner, 2026-12-15: one measure at a time. In place, then moved within the ordinary
    limits, then allowed to begin later, then only the lines that still do not fit faster."""
    slots = [voice.Slot(1000, 2000), voice.Slot(2100, 3000), voice.Slot(3100, 4000)]

    def placed(first_ms: int, **limits):
        return voice.place(slots, [first_ms, 900, 900], total_ms=20_000, **limits)

    fits, step = placed(900)
    assert step == "in_place" and all(p.shift_ms == 0 and p.speed == 1.0 for p in fits)

    moved, step = placed(2600)  # 2 s at 1.3 times: begins early, the next begins 0.1 s late
    assert step == "moved" and max(p.shift_ms for p in moved) <= voice.MAX_LATE_MS
    assert max(p.speed for p in moved) <= voice.MAX_SPEED

    # 4.42 s spoken is 3.4 s at 1.3 times: from 0.2 s to 3.6 s, the next line 1.5 s late and
    # the one after 1.4 s: within the ordinary limit still.
    edge, step = placed(4420)
    assert step == "moved" and edge[1].shift_ms == 1500

    later, step = placed(5200)  # 4 s at 1.3 times: the next line would be 2.1 s late
    assert step == "later" and voice.MAX_LATE_MS < later[1].shift_ms <= voice.WIDE_LATE_MS
    assert max(p.speed for p in later) <= voice.MAX_SPEED  # nobody speaks faster yet

    # 7.15 s is 5.5 s at 1.3 times (the next line 3.6 s late: too late even so) and 4.77 s
    # at 1.5 times: only that line is spoken faster.
    faster, step = placed(7150)
    assert step == "faster" and voice.overruns(faster) == []
    assert faster[0].speed == voice.TOP_SPEED and faster[1].speed == faster[2].speed == 1.0
    assert faster[1].shift_ms <= voice.WIDE_LATE_MS

    # Beyond every measure it is reported, and the long line is the one named.
    never, step = placed(12_000)
    assert step == "faster" and voice.overruns(never) == [1]

    # A measure set to the ordinary limit is switched off.
    off, step = placed(5200, wide_late_ms=voice.MAX_LATE_MS, top_speed=voice.MAX_SPEED)
    assert step == "later" and voice.overruns(off) == [1]
