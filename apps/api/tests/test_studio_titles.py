# ruff: noqa: F811
"""A Vietnamese title for a version whose script gave none (owner, 2026-12-16)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from affilio.core.enums import StudioEditStatus
from affilio.modules.media.models import MediaAsset
from affilio.modules.studio import cut_plans, titles
from affilio.modules.studio.models import StudioEdit, StudioProviderCall
from tests.test_studio_cut_plans import FakeCutter, _plan, long  # noqa: F401
from tests.test_studio_edits import needs_font, restricted  # noqa: F401
from tests.test_studio_localize import Bench  # noqa: F401

pytestmark = [pytest.mark.database, needs_font]


class Names:
    """Stands in for the model: answers with a title, or an error."""

    def __init__(self, answer) -> None:
        self.answer, self.asked = answer, []

    def name(self, request: titles.TitleRequest) -> titles.TitleAnswer:
        self.asked.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return titles.TitleAnswer(self.answer, 400, 20)


def _chinese_source(bench, row) -> None:
    session = bench.world.session
    loc = bench.fresh(row.id)
    source, final = loc.source, session.get(MediaAsset, loc.edit.final_asset_id)
    source.media_asset.title = "二蛋救豆豆合集 8090后的童年回忆 橘猫"
    source.source_details = {"description": "橘猫的故事", "hashtags": ["猫", "怀旧"]}
    final.title = source.media_asset.title  # as it was registered: the source's name
    session.commit()


def test_a_version_without_a_title_is_named_and_its_videos_renamed(long) -> None:
    bench, row = long
    session, settings = bench.world.session, bench.settings
    _chinese_source(bench, row)
    # It was cut before it had a title: two parts named for themselves only.
    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 4)))
    cut_plans.confirm(session, settings, _plan(bench, plan.id), None)
    session.commit()
    for _ in range(2):
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    spent = bench.fresh(row.id).cost_micro_usd

    names = Names("Nhị Đản cứu Đậu Đậu")
    assert titles.run_next(bench.world.factory, settings, titler=names) is True
    [asked] = names.asked
    assert asked.title.startswith("二蛋救豆豆") and asked.hashtags == ["猫", "怀旧"]
    done = bench.fresh(row.id)
    assert done.stats["title_vi"] == "Nhị Đản cứu Đậu Đậu" and done.stats["title_ai"] == "done"
    # The long version and both parts carry the film's name now.
    assert session.get(MediaAsset, done.edit.final_asset_id).title == "Nhị Đản cứu Đậu Đậu"
    part_titles = [
        session.get(MediaAsset, session.get(StudioEdit, e).final_asset_id).title
        for e in _plan(bench, plan.id).edit_ids
    ]
    assert part_titles == [
        "Nhị Đản cứu Đậu Đậu (1/2): Part 1",
        "Nhị Đản cứu Đậu Đậu (2/2): Part 2",
    ]
    # It is paid for and counted on the version; and it is asked once.
    call = session.scalars(select(StudioProviderCall).where(StudioProviderCall.stage == "title"))
    assert call.one().cost_micro_usd > 0 and done.cost_micro_usd > spent
    assert titles.run_next(bench.world.factory, settings, titler=names) is False
    assert len(names.asked) == 1


def test_a_name_a_person_gave_is_never_replaced(long) -> None:
    bench, row = long
    session = bench.world.session
    _chinese_source(bench, row)
    final = session.get(MediaAsset, bench.fresh(row.id).edit.final_asset_id)
    final.title = "Tên tôi tự đặt"
    session.commit()
    assert titles.run_next(bench.world.factory, bench.settings, titler=Names("Tên do AI đặt"))
    assert bench.fresh(row.id).stats["title_vi"] == "Tên do AI đặt"  # kept for the captions
    assert session.get(MediaAsset, final.id).title == "Tên tôi tự đặt"


def test_a_failure_or_a_chinese_answer_is_not_asked_for_again(long) -> None:
    bench, row = long
    _chinese_source(bench, row)
    for answer in (titles.TitlerError("down"), "还是中文"):
        loc = bench.fresh(row.id)
        loc.stats = {k: v for k, v in loc.stats.items() if k != titles.ASKED}
        bench.world.session.commit()
        assert titles.run_next(bench.world.factory, bench.settings, titler=Names(answer))
        after = bench.fresh(row.id)
        assert after.stats["title_ai"] == "failed" and "title_vi" not in after.stats
        assert not titles.run_next(bench.world.factory, bench.settings, titler=Names("x"))


def test_a_name_that_can_be_read_is_left_alone(long) -> None:
    bench, row = long  # the bench's source has a plain name
    names = Names("Không cần")
    assert titles.run_next(bench.world.factory, bench.settings, titler=names) is True
    assert names.asked == [] and bench.fresh(row.id).stats["title_ai"] == "not_needed"
