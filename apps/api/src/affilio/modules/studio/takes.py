"""Takes and shots of one clip: numbering, boundaries and their links."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from affilio.core.enums import StudioIdentification, StudioShotOrigin
from affilio.modules.media.models import MediaAsset
from affilio.modules.studio import slate
from affilio.modules.studio.models import (
    StudioAsset,
    StudioLook,
    StudioShoot,
    StudioShot,
    StudioTake,
)
from affilio.modules.studio.timing import FrameMap


def frame_map(asset: StudioAsset) -> FrameMap | None:
    return FrameMap.from_json(asset.frame_map) if asset.frame_map else None


def source_name(asset: StudioAsset) -> str:
    main = asset.media_asset.main_variant()
    return main.relative_path if main is not None else asset.media_asset.title


def renumber(session: Session, shoot_id: uuid.UUID, look_id: uuid.UUID | None) -> None:
    """Give the takes of one shoot and look their order (manual numbers are kept)."""
    session.flush()
    takes = list(
        session.scalars(
            select(StudioTake)
            .options(
                selectinload(StudioTake.asset)
                .selectinload(StudioAsset.media_asset)
                .selectinload(MediaAsset.variants)
            )
            .where(
                StudioTake.shoot_id == shoot_id,
                StudioTake.look_id.is_(None) if look_id is None else StudioTake.look_id == look_id,
            )
            .order_by(StudioTake.created_at, StudioTake.id)
        )
    )
    numbers = slate.order_takes(
        [
            slate.Orderable(
                recorded_at=t.recorded_at,
                file_name=source_name(t.asset),
                in_frame=t.in_frame,
                current_order=t.take_order,
                manual=t.order_source == slate.ORDER_MANUAL,
            )
            for t in takes
        ]
    )
    for take, (number, source) in zip(takes, numbers, strict=True):
        take.take_order, take.order_source = number, source
    session.flush()


def build_take(
    asset: StudioAsset,
    fmap: FrameMap,
    *,
    shoot_id: uuid.UUID,
    look_id: uuid.UUID | None,
    in_frame: int,
    out_frame: int,
    identification: StudioIdentification,
    payload: str | None = None,
) -> StudioTake:
    first, end = fmap.source_range(in_frame, out_frame)
    return StudioTake(
        organization_id=asset.organization_id,
        workspace_id=asset.workspace_id,
        studio_asset_id=asset.id,
        shoot_id=shoot_id,
        look_id=look_id,
        take_order=0,
        order_source=slate.ORDER_SEQUENCE,
        in_frame=in_frame,
        out_frame=out_frame,
        source_start_seconds=float(fmap.source_seconds(first)),
        source_end_seconds=float(fmap.source_seconds(end - 1)),
        recorded_at=asset.recorded_at if asset.recorded_at_source == "metadata" else None,
        identification=identification,
        slate_payload=payload,
    )


def place_shot(shot: StudioShot, fmap: FrameMap, in_frame: int, out_frame: int) -> None:
    """Set a shot's boundaries and everything derived from them."""
    shot.in_frame, shot.out_frame = in_frame, out_frame
    shot.source_in_frame, shot.source_out_frame = fmap.source_range(in_frame, out_frame)
    shot.in_seconds = float(fmap.seconds(in_frame))
    shot.out_seconds = float(fmap.seconds(out_frame))


def build_shot(
    asset: StudioAsset,
    fmap: FrameMap,
    in_frame: int,
    out_frame: int,
    *,
    origin: StudioShotOrigin,
    is_slate: bool = False,
) -> StudioShot:
    shot = StudioShot(
        id=uuid.uuid4(),
        organization_id=asset.organization_id,
        workspace_id=asset.workspace_id,
        studio_asset_id=asset.id,
        origin=origin,
        is_slate=is_slate,
        meta={},
        version=1,
    )
    place_shot(shot, fmap, in_frame, out_frame)
    return shot


def asset_takes(session: Session, asset: StudioAsset) -> list[StudioTake]:
    return list(
        session.scalars(
            select(StudioTake)
            .where(StudioTake.studio_asset_id == asset.id)
            .order_by(StudioTake.in_frame)
        )
    )


def asset_shots(session: Session, asset: StudioAsset) -> list[StudioShot]:
    return list(
        session.scalars(
            select(StudioShot)
            .where(StudioShot.studio_asset_id == asset.id)
            .order_by(StudioShot.in_frame)
        )
    )


def link_shots(session: Session, asset: StudioAsset) -> None:
    """A shot belongs to the take that contains its middle; its look follows unless set by
    hand on a shot without a take."""
    session.flush()
    spans = asset_takes(session, asset)
    for shot in asset_shots(session, asset):
        middle = (shot.in_frame + shot.out_frame - 1) // 2
        take = next((t for t in spans if t.in_frame <= middle < t.out_frame), None)
        had_take = shot.take_id is not None
        shot.take_id = take.id if take is not None and not shot.is_slate else None
        if shot.take_id is not None:
            shot.look_id = take.look_id if take else None
        elif had_take:
            shot.look_id = None
    session.flush()


def resolve_slate(
    session: Session, asset: StudioAsset, payload_text: str
) -> tuple[StudioShoot | None, StudioLook | None, str | None]:
    """(shoot, look, problem). A slate only counts inside the clip's own workspace."""
    payload = slate.decode(payload_text)
    if payload is None:
        return None, None, "A slate could not be read (unknown format)"
    shoot = session.scalar(
        select(StudioShoot).where(
            StudioShoot.id == payload.shoot_id, StudioShoot.workspace_id == asset.workspace_id
        )
    )
    if shoot is None:
        return None, None, "A slate names a shoot that is not in this workspace"
    if asset.project_id is not None and shoot.project_id != asset.project_id:
        return None, None, "A slate names a shoot of another project"
    if payload.look_id is None:
        return shoot, None, None
    look = session.scalar(
        select(StudioLook).where(StudioLook.id == payload.look_id, StudioLook.shoot_id == shoot.id)
    )
    if look is None:
        return None, None, "A slate names a look that is not in its shoot"
    return shoot, look, None
