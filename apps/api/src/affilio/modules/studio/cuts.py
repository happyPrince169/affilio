"""A long Vietnamese version cut into parts (C1, ADR 0027): where, and what each part is made of.

Everything here is arithmetic on what a finished version already has: its subtitle track (the
Vietnamese lines with the times they are on screen), its recipe and its voice track. All of
those are in the source's time, before any change of speed, and so is every number below.

A part is a stretch of lines. A cut is never placed inside a line: it falls in the middle of
the silence between two lines, or exactly where the next begins when they touch.

Nothing here reads a file, asks anyone or touches the database: see `cut_plans` for that.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from affilio.modules.studio.recipes import SubtitleTrack, load_track

# Cues this close belong to one line: a long line is shown as several cues end to end.
JOIN_GAP_MS = 40
# A part shorter than this is not a video: it goes to the part before it.
MIN_PART_MS = 5_000
# Without a writer's answer: about this long, cut at the longest silence near it.
EQUAL_TARGET_MS = 80_000
MAX_PARTS = 200
MAX_TITLE = 80


@dataclass(frozen=True, slots=True)
class Line:
    """One thing said, as it is shown: from the first of its cues to the last."""

    start_ms: int
    end_ms: int
    text: str


@dataclass(frozen=True, slots=True)
class Part:
    number: int  # from 1
    start_ms: int
    end_ms: int
    first_line: int  # from 1
    last_line: int
    title: str

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def to_json(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "first_line": self.first_line,
            "last_line": self.last_line,
            "title": self.title,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Part:
        return cls(
            number=int(data["number"]),
            start_ms=int(data["start_ms"]),
            end_ms=int(data["end_ms"]),
            first_line=int(data["first_line"]),
            last_line=int(data["last_line"]),
            title=str(data.get("title") or ""),
        )


def lines_of(track: SubtitleTrack) -> tuple[Line, ...]:
    """The lines of a track: cues that follow each other without a gap are one line."""
    out: list[Line] = []
    for cue in track.cues:
        text = " ".join(cue.text.split())
        if out and cue.start_ms - out[-1].end_ms <= JOIN_GAP_MS:
            last = out[-1]
            out[-1] = Line(last.start_ms, cue.end_ms, f"{last.text} {text}".strip())
        else:
            out.append(Line(cue.start_ms, cue.end_ms, text))
    return tuple(out)


def cut_before(lines: tuple[Line, ...], line: int) -> int:
    """Where the video is cut so that `line` (from 2) opens a part: mid-silence."""
    before, after = lines[line - 2], lines[line - 1]
    if after.start_ms <= before.end_ms:
        return after.start_ms
    return (before.end_ms + after.start_ms) // 2


def clean_starts(starts: list[int], lines: tuple[Line, ...], total_ms: int) -> list[int]:
    """The lines that open a part, made safe whatever was asked for: line 1 always, each once,
    in order, inside the script, and none that would leave a part shorter than `MIN_PART_MS`
    (that part joins the one before; a short last part joins too)."""
    count = len(lines)
    wanted = sorted({int(n) for n in starts if isinstance(n, int) and 2 <= n <= count})
    kept = [1]
    last_cut = 0
    for line in wanted[: MAX_PARTS - 1]:
        cut = cut_before(lines, line)
        if cut - last_cut < MIN_PART_MS:
            continue
        kept.append(line)
        last_cut = cut
    while len(kept) > 1 and total_ms - cut_before(lines, kept[-1]) < MIN_PART_MS:
        kept.pop()
    return kept


def equal_starts(
    lines: tuple[Line, ...], total_ms: int, target_ms: int = EQUAL_TARGET_MS
) -> list[int]:
    """Parts of about `target_ms`, each cut at the longest silence in the last third before it
    would grow longer. What is done when no writer says where the story turns."""
    starts = [1]
    last_cut = 0
    # (silence, nearness to the target, line) of the best place since the window opened.
    best: tuple[int, int, int] | None = None
    for line in range(2, len(lines) + 1):
        cut = cut_before(lines, line)
        elapsed = cut - last_cut
        if elapsed < target_ms * 2 // 3:
            continue
        silence = lines[line - 1].start_ms - lines[line - 2].end_ms
        here = (silence, -abs(elapsed - target_ms), line)
        if best is None or here[:2] > best[:2]:
            best = here
        if elapsed >= target_ms:
            starts.append(best[2])
            last_cut = cut_before(lines, best[2])
            best = None
    return clean_starts(starts, lines, total_ms)


def parts_of(
    lines: tuple[Line, ...],
    starts: list[int],
    total_ms: int,
    titles: dict[int, str] | None = None,
) -> list[Part]:
    """The parts those opening lines make: together the whole video, once, in order.
    `titles` names a part by its opening line; a part without one is named by its number."""
    if not lines:
        return []
    starts = clean_starts(starts, lines, total_ms)
    cuts = [0, *(cut_before(lines, line) for line in starts[1:]), total_ms]
    names = titles or {}
    parts = []
    for index, first in enumerate(starts):
        last = (starts[index + 1] - 1) if index + 1 < len(starts) else len(lines)
        title = " ".join(str(names.get(first) or "").split())[:MAX_TITLE]
        parts.append(
            Part(
                number=index + 1,
                start_ms=cuts[index],
                end_ms=cuts[index + 1],
                first_line=first,
                last_line=last,
                title=title or f"Part {index + 1}",
            )
        )
    return parts


MAX_RECAP_MS = 8_000  # a part never opens with more than this of the one before


def recap_start(parts: list[Part], track: SubtitleTrack, index: int, recap_lines: int) -> int:
    """Where part `index` (from 0) begins when it opens by saying again the last
    `recap_lines` sentences of the part before it (owner, 2026-12-16: "the next episode
    repeats one line of the one before"). A sentence is one subtitle: where people talk
    without a pause, a "line" of the plan can be a minute long (measured on a real video),
    which nobody means by "one line". The cut is in the silence before the sentence, or where
    it begins when there is none. The first part has nothing to repeat; a part never repeats
    the whole of the one before, nor more than `MAX_RECAP_MS`."""
    part = parts[index]
    if index == 0 or recap_lines <= 0:
        return part.start_ms
    before = parts[index - 1]
    said = [
        cue for cue in track.cues if before.start_ms <= cue.start_ms and cue.end_ms <= part.start_ms
    ]
    for take in range(min(recap_lines, len(said) - 1), 0, -1):
        first = said[-take]
        earlier = said[-take - 1]
        start = max(earlier.end_ms, (earlier.end_ms + first.start_ms) // 2)
        if part.start_ms - start <= MAX_RECAP_MS:
            return max(start, before.start_ms)
    return part.start_ms


def starts_of(parts: list[Part]) -> list[int]:
    return [part.first_line for part in parts]


def titles_of(parts: list[Part]) -> dict[int, str]:
    return {part.first_line: part.title for part in parts}


# ------------------------------------------------------------------ what a part is made of


def part_track(track: SubtitleTrack, start_ms: int, end_ms: int) -> SubtitleTrack | None:
    """The cues of this part, in the part's own time. A cue is never cut by a part's edge (a
    cut is between lines), so each is wholly in or wholly out; one that straddles an edge all
    the same, after a person moved a cut, is kept to the edge. None: nothing is said in it."""
    cues: list[dict[str, Any]] = []
    for cue in track.cues:
        start, end = max(cue.start_ms, start_ms), min(cue.end_ms, end_ms)
        if end - start < 100:
            continue
        cues.append({"start_ms": start - start_ms, "end_ms": end - start_ms, "text": cue.text})
    if not cues:
        return None
    return load_track({"language": track.language, "cues": cues})


MIN_BLUR_MS = 100  # the shortest time a recipe blurs a place for (`recipes.BlurRect`)


def part_recipe(body: dict[str, Any], start_ms: int, end_ms: int) -> dict[str, Any]:
    """The recipe of the whole version, for this part only: trimmed to it, and every blurred
    place shown at the part's own times. A place with times of its own that never shows in
    this part is left out; a place blurred for the whole video stays so."""
    out = {**body, "trim": {"start_ms": start_ms, "end_ms": end_ms}}
    rects = []
    for rect in body.get("blur_rects") or []:
        spans = rect.get("spans") or []
        if not spans:
            rects.append(dict(rect))
            continue
        inside: list[list[int]] = []
        for a, b in spans:
            first, last = max(a, start_ms) - start_ms, min(b, end_ms) - start_ms
            if last - first <= 0:
                continue
            # A place that shows across a cut is left with a sliver on one side. A recipe takes
            # no blur shorter than `MIN_BLUR_MS`: the sliver is blurred that long instead (a
            # moment too much hides nothing that matters), and what then touches the time
            # before it becomes one with it. Confirming a cut was refused for such a sliver
            # (production, 2026-12-15).
            if last - first < MIN_BLUR_MS:
                last = min(first + MIN_BLUR_MS, end_ms - start_ms)
                first = max(0, last - MIN_BLUR_MS)
            if inside and first <= inside[-1][1]:
                inside[-1][1] = max(inside[-1][1], last)
            else:
                inside.append([first, last])
        inside = [span for span in inside if span[1] - span[0] >= MIN_BLUR_MS]
        if inside:
            rects.append({**rect, "spans": inside})
    if "blur_rects" in body:
        out["blur_rects"] = rects
    return out
