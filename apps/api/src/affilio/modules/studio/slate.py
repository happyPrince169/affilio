"""QR slates: what a printed or on-screen slate says, and the takes it marks in a clip.

A slate names a shoot and, when there is one, a look. Nothing else identifies products: SKUs
come from the look's own list, never from the picture.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath

import zxingcpp

PREFIX = "AFS1"
ORDER_TIMESTAMP = "timestamp"  # every take of the group has a camera timestamp
ORDER_SEQUENCE = "sequence"  # falls back to file names: less reliable, shown as such
ORDER_MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class SlatePayload:
    shoot_id: uuid.UUID
    look_id: uuid.UUID | None


def encode(shoot_id: uuid.UUID, look_id: uuid.UUID | None) -> str:
    return f"{PREFIX}:{shoot_id}:{look_id or '-'}"


def decode(text: str) -> SlatePayload | None:
    parts = text.strip().split(":")
    if len(parts) != 3 or parts[0] != PREFIX:
        return None
    try:
        return SlatePayload(uuid.UUID(parts[1]), None if parts[2] == "-" else uuid.UUID(parts[2]))
    except ValueError:
        return None


def svg(payload: str) -> str:
    barcode = zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode)
    return str(barcode.to_svg(scale=8))


def read_gray(frame: bytes, width: int, height: int) -> list[str]:
    """Slate payloads visible in one 8-bit gray frame (other QR codes are ignored)."""
    view = memoryview(frame).cast("B", shape=(height, width))
    found = zxingcpp.read_barcodes(view, formats=zxingcpp.BarcodeFormat.QRCode)
    return sorted({b.text for b in found if b.text.startswith(f"{PREFIX}:")})


@dataclass(frozen=True, slots=True)
class SlateRun:
    """The same slate seen on consecutive samples; frames are working frames."""

    payload: str
    first: int
    last: int


@dataclass(frozen=True, slots=True)
class TakeSpan:
    payload: str
    in_frame: int
    out_frame: int


def runs(sightings: Iterable[tuple[int, str]], *, max_gap: int) -> list[SlateRun]:
    out: list[SlateRun] = []
    for frame, payload in sorted(sightings):
        if out and out[-1].payload == payload and frame - out[-1].last <= max_gap:
            out[-1] = SlateRun(payload, out[-1].first, frame)
        else:
            out.append(SlateRun(payload, frame, frame))
    return out


def take_spans(
    found: list[SlateRun], *, frame_count: int, step: int, min_frames: int
) -> tuple[list[TakeSpan], list[str]]:
    """Takes start after a slate and end where the next one may begin. `step` is the sampling
    distance: the slate can be on screen up to one step before and after it was seen. Returns
    the takes and what an operator should look at."""
    spans: list[TakeSpan] = []
    notes: list[str] = []
    if not found:
        return spans, notes
    if found[0].first > max(step, min_frames) * 2:
        notes.append("There is footage before the first slate; it is not assigned to a take")
    for index, run in enumerate(found):
        start = min(run.last + step, frame_count)
        following = found[index + 1] if index + 1 < len(found) else None
        end = max(0, following.first - step + 1) if following else frame_count
        if end - start >= min_frames:
            spans.append(TakeSpan(run.payload, start, end))
        elif following is None:
            notes.append("The clip ends on a slate (tail slate?); check its takes")
        else:
            notes.append("A slate is followed at once by another; check the takes")
    return spans, notes


def natural_key(name: str) -> list[tuple[int, int, str]]:
    return [
        (0, int(part), "") if part.isdigit() else (1, 0, part.lower())
        for part in re.split(r"(\d+)", PurePosixPath(name).name)
        if part
    ]


@dataclass(slots=True)
class Orderable:
    """The facts a take order is derived from."""

    recorded_at: datetime | None  # camera metadata only
    file_name: str
    in_frame: int
    current_order: int
    manual: bool


def order_takes(takes: list[Orderable]) -> list[tuple[int, str]]:
    """Number the takes of one shoot and look, returned in input order as (order, source).
    Manual numbers are kept; the others fill the free numbers in recording order."""
    reliable = all(t.recorded_at is not None for t in takes if not t.manual)
    source = ORDER_TIMESTAMP if reliable else ORDER_SEQUENCE
    taken = {t.current_order for t in takes if t.manual}

    def key(index: int):
        t = takes[index]
        stamp = t.recorded_at.timestamp() if reliable and t.recorded_at else 0.0
        return (stamp, natural_key(t.file_name), t.in_frame)

    result: list[tuple[int, str]] = [(t.current_order, ORDER_MANUAL) for t in takes]
    number = 0
    for index in sorted((i for i, t in enumerate(takes) if not t.manual), key=key):
        number += 1
        while number in taken:
            number += 1
        result[index] = (number, source)
    return result
