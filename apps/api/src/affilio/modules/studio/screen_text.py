"""Text burned into a source's picture: from what a reader found in sampled frames to the
places to blur (ADR 0023). Numbers in, numbers out: no files, no models, no network.

A reader (OCR, on the worker) says what text is where in each sampled frame. Here those
findings become *places*: the same spot of the frame over time, whatever its words are at the
moment. A writer then says what each place is, and the places that may be blurred become
regions of the source's frame. All positions are percent of the frame's width and height from
its top left.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MIN_SCORE = 0.5  # a reader's confidence below this is not text
MAX_PLACES = 24  # what a writer is asked about; the busiest places first
MAX_SAMPLES = 4  # texts shown for a place
KINDS = ("captions", "text", "keep")
CAPTION_MARGIN = 4.0  # captions are centred and change length: this much wider each side
ALWAYS = 0.5  # text there in this share of the frames: the place is blurred all the time
MAX_SPANS = 40  # times a place is blurred, at most; the nearest are joined beyond that


@dataclass(frozen=True, slots=True)
class Found:
    """One piece of text a reader found in one frame."""

    text: str
    score: float
    left: float
    top: float
    right: float
    bottom: float


@dataclass(frozen=True, slots=True)
class Place:
    """A spot of the frame where text showed, over all sampled frames."""

    left: float
    top: float
    right: float
    bottom: float
    frames: int  # in how many sampled frames it held text
    of: int  # how many frames were sampled
    samples: tuple[str, ...]  # some of the texts seen there, most frequent first
    seen: tuple[int, ...] = ()  # which sampled frames (from 0); not part of what a writer gets

    def to_json(self) -> dict[str, Any]:
        return {
            "box": [self.left, self.top, self.right, self.bottom],
            "frames": self.frames,
            "of": self.of,
            "samples": list(self.samples),
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Place:
        left, top, right, bottom = (float(v) for v in data["box"])
        return cls(
            left,
            top,
            right,
            bottom,
            int(data["frames"]),
            int(data["of"]),
            tuple(str(text)[:80] for text in data.get("samples", []))[:MAX_SAMPLES],
        )


@dataclass(frozen=True, slots=True)
class Region:
    """A place of the source's frame to blur. `captions`: the words being spoken. `spans`:
    when, in milliseconds of the source; empty means all the time."""

    kind: str
    left: float
    top: float
    right: float
    bottom: float
    spans: tuple[tuple[int, int], ...] = ()

    def to_json(self) -> list[Any]:
        spans = [list(span) for span in self.spans]
        return [self.kind, self.left, self.top, self.right, self.bottom, spans]

    @classmethod
    def from_json(cls, item: Any) -> Region:
        kind, left, top, right, bottom, *rest = item
        spans = tuple((int(a), int(b)) for a, b in (rest[0] if rest else []))
        return cls(
            "captions" if kind == "captions" else "text",
            *map(float, (left, top, right, bottom)),
            spans,
        )


def has_chinese(text: str) -> bool:
    return any("一" <= ch <= "鿿" or "㐀" <= ch <= "䶿" for ch in text)


def _same_spot(a: list[float], b: Found) -> bool:
    """Do a place and a finding share a line of the frame? Mostly the same height, text of
    about the same size, and not side by side."""
    overlap = min(a[3], b.bottom) - max(a[1], b.top)
    shorter, taller = sorted((a[3] - a[1], b.bottom - b.top))
    if shorter <= 0 or shorter / taller < 0.5:
        return False
    return overlap / shorter >= 0.5 and min(a[2], b.right) > max(a[0], b.left)


def places_of(frames: list[list[Found]]) -> list[Place]:
    """Group what was found in each frame into places. Only Chinese text counts: a Latin
    handle, a number or a symbol is never a reason to blur anything."""
    spots: list[dict[str, Any]] = []
    for index, found in enumerate(frames):
        for item in found:
            if item.score < MIN_SCORE or not has_chinese(item.text):
                continue
            if item.right <= item.left or item.bottom <= item.top:
                continue
            for spot in spots:
                if _same_spot(spot["box"], item):
                    box = spot["box"]
                    box[0], box[1] = min(box[0], item.left), min(box[1], item.top)
                    box[2], box[3] = max(box[2], item.right), max(box[3], item.bottom)
                    break
            else:
                spot = {
                    "box": [item.left, item.top, item.right, item.bottom],
                    "in": set(),
                    "texts": {},
                }
                spots.append(spot)
            spot["in"].add(index)
            spot["texts"][item.text] = spot["texts"].get(item.text, 0) + 1
    # A single character that flashed by in a frame or two is a misreading or part of the
    # scene, not text laid over the picture.
    spots = [
        s
        for s in spots
        if len(s["in"]) > 2 or max(sum(has_chinese(ch) for ch in text) for text in s["texts"]) > 1
    ]
    spots.sort(key=lambda s: (-len(s["in"]), s["box"][1], s["box"][0]))
    out = []
    for spot in spots[:MAX_PLACES]:
        texts = sorted(spot["texts"], key=lambda t: (-spot["texts"][t], t))
        left, top, right, bottom = (round(max(0.0, min(100.0, v)), 1) for v in spot["box"])
        out.append(
            Place(
                left,
                top,
                right,
                bottom,
                len(spot["in"]),
                len(frames),
                tuple(texts[:MAX_SAMPLES]),
                tuple(sorted(spot["in"])),
            )
        )
    return sorted(out, key=lambda p: (p.top, p.left))


def spans_of(place: Place, total_ms: int) -> tuple[tuple[int, int], ...]:
    """When a place holds text, from the frames it was seen in: one sample's distance before
    and after each, joined where they meet. Empty: all the time (seen in most frames, or
    nothing is known about when)."""
    if not place.seen or not place.of or place.frames / place.of >= ALWAYS:
        return ()
    step = total_ms / place.of
    spans: list[list[int]] = []
    for index in place.seen:
        at = (index + 0.5) * step
        start, end = max(0, round(at - step)), min(total_ms, round(at + step))
        if spans and start <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], end)
        else:
            spans.append([start, end])
    while len(spans) > MAX_SPANS:  # join the two that are nearest each other
        _gap, i = min((spans[i + 1][0] - spans[i][1], i) for i in range(len(spans) - 1))
        spans[i][1] = spans.pop(i + 1)[1]
    return tuple((a, b) for a, b in spans if b - a >= 100)


def regions_of(places: list[Place], kinds: list[str], total_ms: int) -> tuple[Region, ...]:
    """The places a writer did not hold back, as regions, each with the times it holds text.
    Captions are made as wide on one side of the middle as on the other, and a little wider:
    the next line may be longer. Regions that are there all the time and touch are joined, so
    a block of lines is one blur."""
    if len(places) != len(kinds):
        raise ValueError("one kind for each place")
    boxes: list[list[Any]] = []
    for place, kind in zip(places, kinds, strict=True):
        if kind not in ("captions", "text"):
            continue  # "keep", and anything a writer made up
        left, right = place.left, place.right
        if kind == "captions":
            reach = max(50.0 - left, right - 50.0, 0.0) + CAPTION_MARGIN
            left, right = max(0.0, 50.0 - reach), min(100.0, 50.0 + reach)
        boxes.append([kind, left, place.top, right, place.bottom, spans_of(place, total_ms)])
    joined = True
    while joined:
        joined = False
        for i, a in enumerate(boxes):
            for b in boxes[i + 1 :]:
                touch = min(a[4], b[4]) - max(a[2], b[2]) >= -1.0  # no more than 1 % apart
                steady = not a[5] and not b[5]
                if a[0] == b[0] and steady and touch and min(a[3], b[3]) > max(a[1], b[1]):
                    a[1], a[2] = min(a[1], b[1]), min(a[2], b[2])
                    a[3], a[4] = max(a[3], b[3]), max(a[4], b[4])
                    boxes.remove(b)
                    joined = True
                    break
            if joined:
                break
    return tuple(Region(kind, *(round(v, 1) for v in box), spans) for kind, *box, spans in boxes)
