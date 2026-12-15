"""C1 step 1 (ADR 0027): where a long version is cut, and what each part is made of."""

from __future__ import annotations

from pathlib import Path

from affilio.core.config import Settings
from affilio.modules.studio import cuts, render
from affilio.modules.studio.cuts import Line
from affilio.modules.studio.recipes import load_recipe, load_track


def lines(*spans: tuple[int, int]) -> tuple[Line, ...]:
    return tuple(Line(a, b, f"câu {n}") for n, (a, b) in enumerate(spans, 1))


# Six lines over a minute: silences of 2 s, 0 s (touching), 8 s, 1 s, 4 s.
SIX = lines(
    (1_000, 9_000), (11_000, 20_000), (20_000, 28_000), (36_000, 44_000), (45_000, 52_000),
    (56_000, 59_000),
)  # fmt: skip


def test_cues_that_touch_are_one_line() -> None:
    track = load_track(
        {
            "language": "vi",
            "cues": [
                {"start_ms": 0, "end_ms": 900, "text": "Một câu dài"},
                {"start_ms": 900, "end_ms": 1800, "text": "chia làm hai"},
                {"start_ms": 2500, "end_ms": 3000, "text": "Câu sau"},
            ],
        }
    )

    assert cuts.lines_of(track) == (
        Line(0, 1800, "Một câu dài chia làm hai"),
        Line(2500, 3000, "Câu sau"),
    )


def test_a_cut_falls_in_the_silence_never_in_a_line() -> None:
    assert cuts.cut_before(SIX, 2) == 10_000  # the middle of 9 s to 11 s
    assert cuts.cut_before(SIX, 3) == 20_000  # they touch: where the next begins
    assert cuts.cut_before(SIX, 4) == 32_000

    parts = cuts.parts_of(SIX, [4, 6], 60_000, {4: "Tập   hai", 6: ""})

    assert [(p.start_ms, p.end_ms) for p in parts] == [
        (0, 32_000),
        (32_000, 54_000),
        (54_000, 60_000),
    ]
    assert [(p.first_line, p.last_line) for p in parts] == [(1, 3), (4, 5), (6, 6)]
    assert [p.title for p in parts] == ["Part 1", "Tập hai", "Part 3"]
    # Together the whole video, once, in order; and no line is cut.
    assert parts[0].start_ms == 0 and parts[-1].end_ms == 60_000
    for part in parts:
        for line in SIX[part.first_line - 1 : part.last_line]:
            assert part.start_ms <= line.start_ms and line.end_ms <= part.end_ms


def test_whatever_is_asked_for_the_parts_are_whole_and_in_order() -> None:
    # Out of order, repeated, outside the script, not a number, and line 1 named or not.
    assert cuts.clean_starts([6, 4, 4, 1, 0, 99, "x", True], SIX, 60_000) == [1, 4, 6]
    assert cuts.clean_starts([], SIX, 60_000) == [1]
    # A part of under five seconds joins the one before it: the first (1.5 s) and the last
    # (2 s, after line 5) are not made; the ones between are long enough and stay.
    close = lines((0, 1_000), (2_000, 3_000), (20_000, 21_000), (22_000, 23_000), (57_000, 57_500))
    assert cuts.clean_starts([2, 3, 4, 5], close, 60_000) == [1, 3, 4, 5]
    assert cuts.clean_starts([2, 3, 4, 5], close, 42_000) == [1, 3, 4]
    assert cuts.parts_of((), [1], 60_000) == []


def test_without_a_writer_parts_are_about_as_long_and_cut_at_the_longest_silence() -> None:
    # A line every 10 s for five minutes, with one long silence before lines 9 and 17.
    spans = []
    for n in range(30):
        start = n * 10_000 + (4_000 if n in (8, 16) else 0)
        spans.append((start, n * 10_000 + 9_000))
    script = lines(*spans)

    starts = cuts.equal_starts(script, 300_000, target_ms=80_000)

    assert starts == [1, 9, 17, 25]
    parts = cuts.parts_of(script, starts, 300_000)
    assert all(50_000 <= p.duration_ms <= 110_000 for p in parts)
    assert cuts.equal_starts(SIX, 60_000) == [1]  # shorter than one part: left whole


def test_a_part_has_its_own_cues_in_its_own_time() -> None:
    track = load_track(
        {
            "language": "vi",
            "cues": [
                {"start_ms": 1_000, "end_ms": 9_000, "text": "một"},
                {"start_ms": 36_000, "end_ms": 44_000, "text": "bốn"},
                {"start_ms": 45_000, "end_ms": 52_000, "text": "năm"},
            ],
        }
    )

    part = cuts.part_track(track, 32_000, 54_000)

    assert part is not None
    assert [(c.start_ms, c.end_ms, c.text) for c in part.cues] == [
        (4_000, 12_000, "bốn"),
        (13_000, 20_000, "năm"),
    ]
    assert cuts.part_track(track, 10_000, 30_000) is None  # nothing is said there
    # A cue a person's cut runs through is kept to the edge, never past it.
    edge = cuts.part_track(track, 40_000, 50_000)
    assert [(c.start_ms, c.end_ms) for c in edge.cues] == [(0, 4_000), (5_000, 10_000)]


BODY = {
    "schema_version": 4,
    "engine": "translate-reel@4",
    "crop": {"mode": "fill"},
    "speed": 1.1,
    "subtitles": {"font": "DejaVu Sans"},
    "audio": {"original": "keep", "original_gain_db": -10.0, "voice": {"mode": "track"}},
    "blur_rects": [
        {
            "left_pct": 10,
            "top_pct": 70,
            "right_pct": 90,
            "bottom_pct": 80,
            "spans": [[0, 5_000], [30_000, 40_000]],
        },
        {"left_pct": 0, "top_pct": 0, "right_pct": 30, "bottom_pct": 8, "spans": []},
        {
            "left_pct": 5,
            "top_pct": 40,
            "right_pct": 50,
            "bottom_pct": 50,
            "spans": [[1_000, 2_000]],
        },
    ],
}


def test_a_parts_recipe_is_the_whole_ones_trimmed_with_its_blur_in_its_own_time() -> None:
    body = cuts.part_recipe(BODY, 32_000, 54_000)

    recipe = load_recipe(body)  # still a recipe the renderer takes
    assert (recipe.trim.start_ms, recipe.trim.end_ms) == (32_000, 54_000)
    assert recipe.speed == 1.1
    assert [rect.spans for rect in recipe.blur_rects] == [((0, 8_000),), ()]
    assert BODY["blur_rects"][0]["spans"] == [[0, 5_000], [30_000, 40_000]]  # not changed
    assert "trim" not in BODY


def test_a_trimmed_render_takes_the_same_stretch_of_the_voice() -> None:
    settings = Settings(app_env="test")
    source = render.SourceInfo(1080, 1920, 60_000, True)

    def args(body: dict) -> list[str]:
        return render.plan(
            load_recipe(body),
            source,
            settings=settings,
            source_path=Path("/source.mp4"),
            target_path=Path("/target.mp4"),
            voice_path=Path("/voice.wav"),
        ).args

    part = args(cuts.part_recipe(BODY, 32_000, 54_000))
    voice_at = part.index("/voice.wav")
    assert list(part[voice_at - 5 : voice_at]) == ["-ss", "32.000", "-t", "22.000", "-i"]
    source_at = part.index("/source.mp4")
    assert list(part[source_at - 5 : source_at]) == ["-ss", "32.000", "-t", "22.000", "-i"]

    whole = args(BODY)
    voice_at = whole.index("/voice.wav")
    assert whole[voice_at - 1] == "-i" and whole[voice_at - 2] != "22.000"
    assert "-ss" not in whole[whole.index("/source.mp4") + 1 : voice_at]  # as before C1


def test_a_cut_across_a_blurred_moment_still_gives_recipes_the_renderer_takes() -> None:
    """Production, 2026-12-15: a cut fell 40 ms into a place that was blurred, the part's
    recipe had a blur of 40 ms, and confirming the cut was refused ("blur times are in
    order, apart, and at least 0.1 s long")."""
    rect = {"left_pct": 10, "top_pct": 70, "right_pct": 90, "bottom_pct": 80}
    body = {**BODY, "blur_rects": [{**rect, "spans": [[0, 5_000], [30_000, 40_000]]}]}

    # A cut 40 ms into the second blur leaves a sliver at the end of the part: it is
    # blurred for the shortest time allowed, inside the part.
    before = load_recipe(cuts.part_recipe(body, 20_000, 30_040))
    assert before.blur_rects[0].spans == ((9_940, 10_040),)
    first = load_recipe(cuts.part_recipe(body, 4_960, 30_040))
    # 40 ms left of the first blur at the start, 40 ms of the second at the end.
    assert first.blur_rects[0].spans == ((0, 100), (24_980, 25_080))
    # A sliver right after another time becomes one with it instead of overlapping.
    close = {**BODY, "blur_rects": [{**rect, "spans": [[1_000, 1_030], [1_050, 3_000]]}]}
    joined = load_recipe(cuts.part_recipe(close, 0, 10_000))
    assert joined.blur_rects[0].spans == ((1_000, 3_000),)
    # A part shorter than the shortest blur cannot carry one: the place is left out of it.
    tiny = cuts.part_recipe(body, 4_960, 5_020)
    assert tiny["blur_rects"] == []
    # Every part of a whole plan is a recipe, wherever the cuts fall.
    for start in range(0, 50_000, 3_333):
        load_recipe(cuts.part_recipe(body, start, start + 3_333))


def test_a_part_repeats_the_end_of_the_one_before_and_never_all_of_it() -> None:
    # Eight sentences of 2 s: silences of 1 s, except that 3 and 4 touch (said in one breath).
    spans = [(0, 2), (3, 5), (6, 8), (8, 10), (11, 13), (14, 16), (17, 19), (20, 22)]
    track = load_track(
        {
            "language": "vi",
            "cues": [
                {"start_ms": a * 1000, "end_ms": b * 1000, "text": f"câu {n}"}
                for n, (a, b) in enumerate(spans, 1)
            ],
        }
    )
    said = cuts.lines_of(track)  # seven lines: sentences 3 and 4 are one
    assert len(said) == 7
    parts = cuts.parts_of(said, [4, 7], 26_000)  # sentences 1-4, 5-6-7, 8
    assert [(p.start_ms, p.end_ms) for p in parts] == [
        (0, 10_500),
        (10_500, 19_500),
        (19_500, 26_000),
    ]

    assert cuts.recap_start(parts, track, 0, 1) == 0  # the first part has nothing to repeat
    # Part 2 opens with sentence 4 alone, although it is half of a line: cut where it begins,
    # for there is no silence before it. Part 3 opens with sentence 7, cut mid-silence.
    assert cuts.recap_start(parts, track, 1, 1) == 8_000
    assert cuts.recap_start(parts, track, 2, 1) == 16_500
    # Two asked: sentences 3 and 4 (cut mid-silence before 3), and 6 and 7.
    assert cuts.recap_start(parts, track, 1, 2) == 5_500
    assert cuts.recap_start(parts, track, 2, 2) == 13_500
    # Never the whole part before: three asked of a part of three gives two.
    assert cuts.recap_start(parts, track, 2, 3) == 13_500
    # Never more than the cap: fewer sentences are repeated instead, or none.
    assert cuts.MAX_RECAP_MS == 8_000
    long = load_track(
        {
            "language": "vi",
            "cues": [
                {"start_ms": 0, "end_ms": 2_000, "text": "a"},
                {"start_ms": 3_000, "end_ms": 13_000, "text": "mười giây liền"},
                {"start_ms": 14_000, "end_ms": 16_000, "text": "c"},
            ],
        }
    )
    two = cuts.parts_of(cuts.lines_of(long), [3], 20_000)
    assert cuts.recap_start(two, long, 1, 1) == two[1].start_ms  # 10 s is too much to repeat
    # A part of one sentence is not repeated; and none asked means none.
    alone = load_track(
        {
            "language": "vi",
            "cues": [
                {"start_ms": 0, "end_ms": 6_000, "text": "một mình"},
                {"start_ms": 7_000, "end_ms": 9_000, "text": "b"},
                {"start_ms": 10_000, "end_ms": 14_000, "text": "c"},
            ],
        }
    )
    single = cuts.parts_of(cuts.lines_of(alone), [2], 15_000)
    assert len(single) == 2 and cuts.recap_start(single, alone, 1, 1) == single[1].start_ms
    assert cuts.recap_start(parts, track, 1, 0) == parts[1].start_ms
