"""C1 steps 2 to 4 (ADR 0027): a long version proposed as parts, confirmed, and cut."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from affilio.core.enums import StudioCutState, StudioEditStatus, StudioLocalizationState
from affilio.modules.media.models import MediaAsset, MediaFinalSource
from affilio.modules.studio import cut_plans, cuts, localize
from affilio.modules.studio.models import (
    StudioCutPlan,
    StudioEdit,
    StudioLocalization,
    StudioProviderCall,
)
from affilio.modules.studio.providers import Phrase, Transcript
from affilio.modules.studio.recipes import load_recipe
from tests.media_helpers import FFPROBE
from tests.test_studio_edits import World, needs_font, restricted  # noqa: F401
from tests.test_studio_localize import Bench, FakeTranscriber

pytestmark = [pytest.mark.database, needs_font]

State = StudioCutState


class FakeCutter:
    name, model = "fake-cutter", "v1"

    def __init__(self, starts=(1, 4), titles=None, *, tokens=(10_000, 500), error=None) -> None:
        self.starts, self.titles = tuple(starts), dict(titles or {})
        self.tokens, self.error = tokens, error
        self.requests: list[cut_plans.CutRequest] = []

    def cut(self, request: cut_plans.CutRequest) -> cut_plans.CutAnswer:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return cut_plans.CutAnswer(self.starts, self.titles, *self.tokens)


@pytest.fixture
def long(db_session, organization, media_dirs, tmp_path, monkeypatch) -> tuple[Bench, object]:
    """A finished Vietnamese version of 12 s with six lines, where a Reel is 5 s at most and
    a part may be as short as 2 s: long enough to cut, short enough to render in a test."""
    monkeypatch.setattr(cuts, "MIN_PART_MS", 2_000)
    # Parts that do not overlap: the repeated line at the start of a part has tests of its own.
    bench = Bench(
        World(db_session, organization, media_dirs, tmp_path),
        reels_max_duration_seconds=5.0,
        studio_cut_recap_lines=0,
    )
    phrases = tuple(Phrase(n * 2_000 + 200, n * 2_000 + 1_500, f"第{n}句") for n in range(6))
    bench.asr = FakeTranscriber(
        Transcript(language="zh", phrases=phrases, speech_ms=7_800, duration_ms=12_000)
    )
    row = bench.ask(seconds=12.0)
    bench.step()
    bench.render()
    assert bench.fresh(row.id).state == StudioLocalizationState.READY
    return bench, row


def _plan(bench: Bench, plan_id) -> StudioCutPlan:
    bench.world.session.expire_all()
    return bench.world.session.get(StudioCutPlan, plan_id)


def _edits(bench: Bench) -> int:
    return bench.world.session.scalar(select(func.count()).select_from(StudioEdit))


def test_a_long_version_is_proposed_changed_confirmed_and_cut(long) -> None:
    bench, row = long
    session, settings = bench.world.session, bench.settings
    shown = cut_plans.summary(session, settings, bench.fresh(row.id))
    assert shown == {
        "estimate_micro_usd": cut_plans.estimate_micro_usd(settings, 6),
        "plan_id": None,
        "state": None,
        "parts": 0,
        "auto": False,
    }

    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert plan.state == State.ASKED
    assert cut_plans.ask(session, bench.fresh(row.id)).id == plan.id  # one per version
    spent = bench.fresh(row.id).cost_micro_usd
    cutter = FakeCutter(starts=(1, 4), titles={1: "Tập một", 4: "Tập hai"})

    assert cut_plans.run_next(bench.world.factory, settings, cutter=cutter)

    proposed = _plan(bench, plan.id)
    assert (proposed.state, proposed.origin, len(proposed.parts)) == (State.PROPOSED, "writer", 2)
    assert [p["title"] for p in proposed.parts] == ["Tập một", "Tập hai"]
    assert len(cutter.requests[0].lines) == 6 and cutter.requests[0].reel_ms == 5_000
    # What the proposal cost is on the plan, on the version, and among its paid requests.
    assert proposed.cost_micro_usd == 25_000
    assert bench.fresh(row.id).cost_micro_usd == spent + 25_000
    call = session.scalars(
        select(StudioProviderCall).where(StudioProviderCall.stage == "cut")
    ).one()
    assert call.cost_micro_usd == 25_000 and call.localization_id == row.id
    assert _edits(bench) == 1  # nothing is rendered before a person confirms
    assert not cut_plans.run_next(bench.world.factory, settings, cutter=cutter)  # asked once

    # A person splits it three ways instead, by the lines the parts begin at.
    cut_plans.change(session, proposed, [5, 3], {3: "Giữa", 5: "Cuối"})
    session.commit()
    changed = _plan(bench, plan.id)
    assert [(p["first_line"], p["last_line"], p["title"]) for p in changed.parts] == [
        (1, 2, "Part 1"),
        (3, 4, "Giữa"),
        (5, 6, "Cuối"),
    ]
    assert changed.origin == "person"
    assert changed.parts[0]["start_ms"] == 0 and changed.parts[-1]["end_ms"] == 12_000

    cut_plans.confirm(session, settings, changed, None)
    session.commit()
    cutting = _plan(bench, plan.id)
    assert cutting.state == State.CUTTING and len(cutting.edit_ids) == 3 and _edits(bench) == 4
    with pytest.raises(cut_plans.CutRefused) as twice:
        cut_plans.confirm(session, settings, cutting, None)
    assert twice.value.code == "not_proposed"
    with pytest.raises(cut_plans.CutRefused):
        cut_plans.change(session, cutting, [1], {})

    for _ in range(3):
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    assert cut_plans.settle_all(session) == 1
    session.commit()
    done = _plan(bench, plan.id)
    assert done.state == State.DONE and done.finished_at is not None

    view = cut_plans.response(session, settings, done)
    assert [(p["number"], p["over_reel"], p["edit_status"]) for p in view["parts"]] == [
        (1, False, "succeeded"),
        (2, False, "succeeded"),
        (3, False, "succeeded"),
    ]
    assert view["parts"][1]["first_text"] and view["parts"][1]["lines"] == 2
    finals = [session.get(MediaAsset, p["final_asset_id"]) for p in view["parts"]]
    assert [f.title for f in finals] == ["Part 1 (1/3)", "Giữa (2/3)", "Cuối (3/3)"]
    # Each part is as long as its span (the speed is the source's here), awaits review like
    # any final, and says what it was made from.
    for part, final in zip(view["parts"], finals, strict=True):
        assert final.duration_seconds == pytest.approx(part["duration_ms"] / 1000, abs=0.3)
        assert final.handoff_status.value == "pending_review"
        assert session.scalar(
            select(func.count())
            .select_from(MediaFinalSource)
            .where(MediaFinalSource.final_asset_id == final.id)
        )
    # The long version is still there.
    assert bench.fresh(row.id).edit.final_asset_id is not None
    assert cut_plans.summary(session, settings, bench.fresh(row.id))["state"] == "done"


def test_a_part_has_the_voice_of_its_own_stretch(long) -> None:
    """The render takes the part's stretch of the voice track: a part is not silent, and not
    the beginning of the video's voice laid over another moment."""
    import json
    import subprocess

    bench, row = long
    session, settings = bench.world.session, bench.settings
    plan = cut_plans.ask(session, bench.fresh(row.id), auto=True)
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 4)))
    cutting = _plan(bench, plan.id)
    assert cutting.state == State.CUTTING and len(cutting.edit_ids) == 2  # cut without asking

    second = None
    for _ in range(2):
        second = bench.world.run()
    final = session.get(MediaAsset, second.final_asset_id)
    path = bench.world.registry.resolve_variant(final.variants[0])
    probe = json.loads(
        subprocess.run(  # noqa: S603
            [
                FFPROBE,
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=True,
        ).stdout
    )
    kinds = {stream["codec_type"] for stream in probe["streams"]}
    assert kinds == {"video", "audio"}
    assert (
        second.stats["plan"]["duration_ms"]
        == cutting.parts[1]["end_ms"] - cutting.parts[1]["start_ms"]
    )


def test_no_usable_answer_falls_back_to_equal_lengths_and_says_so(long) -> None:
    bench, row = long
    session, settings = bench.world.session, bench.settings
    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()

    # One part is no cut: equal lengths instead, and the plan says why.
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1,)))
    one = _plan(bench, plan.id)
    assert (one.state, one.origin) == (State.PROPOSED, "equal")
    assert "one part" in one.note

    # A writer that fails is asked again after the lease, three times, then equal lengths.
    cut_plans.cancel(session, one)
    session.commit()
    assert _plan(bench, plan.id).state == State.CANCELLED
    again = cut_plans.ask(session, bench.fresh(row.id))  # asked again: the same plan, anew
    session.commit()
    assert again.id == plan.id and again.state == State.ASKED and again.parts == []
    failing = FakeCutter(error=cut_plans.CutterError("the answer was cut short"))
    assert cut_plans.run_next(bench.world.factory, settings, cutter=failing)
    waiting = _plan(bench, plan.id)
    assert waiting.state == State.ASKED and waiting.attempt == 1 and waiting.next_attempt_at
    assert not cut_plans.run_next(bench.world.factory, settings, cutter=failing)  # not yet
    later = waiting.next_attempt_at
    for attempt in (2, 3):
        assert cut_plans.run_next(bench.world.factory, settings, cutter=failing, now=later)
        later = _plan(bench, plan.id).next_attempt_at or later
        assert _plan(bench, plan.id).attempt == attempt
    given_up = _plan(bench, plan.id)
    assert (given_up.state, given_up.origin) == (State.PROPOSED, "equal")
    assert "the answer was cut short" in given_up.note and given_up.cost_micro_usd == 25_000


def test_what_cannot_be_cut_is_refused_and_a_cancelled_cut_stops(long) -> None:
    bench, row = long
    session, settings = bench.world.session, bench.settings
    # A short video offers no cut; one still being made cannot be asked for.
    short = Bench(bench.world, reels_max_duration_seconds=90.0)
    assert cut_plans.summary(session, short.settings, bench.fresh(row.id)) is None
    other = bench.ask(seconds=5.0)
    with pytest.raises(cut_plans.CutRefused) as early:
        cut_plans.ask(session, bench.fresh(other.id))
    assert early.value.code == "not_finished"

    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 4)))
    cut_plans.confirm(session, settings, _plan(bench, plan.id), None)
    session.commit()
    bench.world.run()  # the first part is made

    cut_plans.cancel(session, _plan(bench, plan.id))
    session.commit()
    stopped = _plan(bench, plan.id)
    statuses = [e.status.value for e in cut_plans._part_edits(session, stopped)]
    assert stopped.state == State.CANCELLED and statuses == ["succeeded", "cancelled"]
    assert bench.world.claim("w1") is None  # nothing more is rendered


def test_the_api_is_for_admins_and_says_why_it_refuses(long, monkeypatch, media_dirs) -> None:
    from fastapi.testclient import TestClient

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.core.enums import MembershipRole
    from affilio.db.session import dispose_engine
    from tests.auth_helpers import sign_in
    from tests.engine_helpers import engine_env

    bench, row = long
    world = bench.world
    engine_env(monkeypatch, media_dirs, world.organization)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(world.sources))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(world.studio))
    monkeypatch.setenv("REELS_MAX_DURATION_SECONDS", "5")
    monkeypatch.setenv("STUDIO_LOCALIZATION_FONT", "DejaVu Sans")
    get_settings.cache_clear()
    base = "/api/v1/studio"
    try:
        with TestClient(create_app(), raise_server_exceptions=False) as api:
            sign_in(api, world.session, world.organization, role=MembershipRole.EDITOR)
            listed = api.get(f"{base}/localizations/{row.id}").json()
            assert listed["cut"]["state"] is None and listed["cut"]["estimate_micro_usd"] > 0
            assert api.post(f"{base}/localizations/{row.id}/cut").status_code == 403

            sign_in(api, world.session, world.organization, role=MembershipRole.ADMIN)
            asked = api.post(f"{base}/localizations/{row.id}/cut", json={"auto": False})
            assert asked.status_code == 200, asked.text
            plan_id = asked.json()["id"]
            assert asked.json()["state"] == "asked" and asked.json()["parts"] == []
            early = api.post(f"{base}/cuts/{plan_id}/confirm")
            assert early.status_code == 409
            assert early.json()["error"]["details"]["code"] == "not_proposed"

            assert cut_plans.run_next(world.factory, bench.settings, cutter=FakeCutter())
            shown = api.get(f"{base}/cuts/{plan_id}").json()
            assert shown["state"] == "proposed" and len(shown["parts"]) == 2
            assert shown["parts"][0]["over_reel"] is True  # 7 s where a Reel is 5 s here
            changed = api.put(
                f"{base}/cuts/{plan_id}/parts",
                json={"parts": [{"first_line": 1}, {"first_line": 3, "title": "Ba"}]},
            )
            assert changed.status_code == 200, changed.text
            assert [p["title"] for p in changed.json()["parts"]] == ["Part 1", "Ba"]
            confirmed = api.post(f"{base}/cuts/{plan_id}/confirm")
            assert confirmed.status_code == 200, confirmed.text
            assert confirmed.json()["state"] == "cutting"
            assert [p["edit_status"] for p in confirmed.json()["parts"]] == ["queued", "queued"]
            assert api.get(f"{base}/localizations/{row.id}").json()["cut"]["state"] == "cutting"
            assert api.post(f"{base}/cuts/{plan_id}/cancel").json()["state"] == "cancelled"
    finally:
        dispose_engine()
        get_settings.cache_clear()
    assert world.session.scalar(select(func.count()).select_from(StudioLocalization)) == 1
    assert localize is not None


def test_the_planner_is_told_the_page_and_the_order_of_the_parts(long, organization) -> None:
    """R1E: what Autopilot learns about finals made from a Reup source (`targets.plans_for`)."""
    from affilio.modules.accounts.models import SocialAccount
    from affilio.modules.studio import targets

    bench, row = long
    session, settings = bench.world.session, bench.settings
    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 3, 5)))
    cut_plans.confirm(session, settings, _plan(bench, plan.id), None)
    session.commit()
    for _ in range(2):  # the third part is not rendered yet
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    view = cut_plans.response(session, settings, _plan(bench, plan.id))
    made = [p["final_asset_id"] for p in view["parts"]]
    assert made[0] and made[1] and made[2] is None
    long_final = bench.fresh(row.id).edit.final_asset_id

    # The source is a video taken from elsewhere, sent to a Page.
    page = SocialAccount(
        organization_id=organization.id,
        platform="facebook",
        account_type="page",
        display_name="Shop Page",
    )
    session.add(page)
    session.flush()
    source = bench.fresh(row.id).source
    source.source_platform = source.source_platform or "douyin"
    source.target_account_id = page.id
    session.commit()

    known = targets.plans_for(session, organization.id, [made[0], made[1], long_final])
    assert {k: v.target_account_id for k, v in known.items()} == {
        made[0]: page.id,
        made[1]: page.id,
        long_final: page.id,
    }
    first, second = known[made[0]], known[made[1]]
    assert (first.index, second.index) == (0, 1) and first.series == second.series
    assert [(p.final_asset_id, p.dropped) for p in first.series.parts] == [
        (made[0], False),
        (made[1], False),
        (None, False),
    ]
    assert known[long_final].series is None  # the long version is not a part
    assert targets.is_reup_final(session, made[0])
    # A video that came from nowhere else is not in the answer.
    assert targets.plans_for(session, organization.id, [organization.id]) == {}


def test_a_part_opens_by_saying_again_the_last_line_of_the_one_before(long) -> None:
    """Owner, 2026-12-16: "at the cuts, the next episode repeats one line of the one before"."""
    bench, row = long
    bench.settings = bench.settings.model_copy(update={"studio_cut_recap_lines": 1})
    session, settings = bench.world.session, bench.settings
    plan = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 3, 5)))
    proposed = _plan(bench, plan.id)

    # The plan itself is the video once, in order; what is shown says what each part repeats.
    assert [(p["first_line"], p["last_line"]) for p in proposed.parts] == [(1, 2), (3, 4), (5, 6)]
    view = cut_plans.response(session, settings, proposed)
    assert [p["recap_ms"] > 0 for p in view["parts"]] == [False, True, True]
    for shown, planned in zip(view["parts"], proposed.parts, strict=True):
        assert shown["duration_ms"] == planned["end_ms"] - planned["start_ms"] + shown["recap_ms"]

    # The film has a Vietnamese title: each part is named for the film, its place and itself.
    loc = bench.fresh(row.id)
    loc.stats = {**(loc.stats or {}), "title_vi": "Mèo cam đi giao hàng"}
    session.commit()
    cut_plans.confirm(session, settings, proposed, None)
    session.commit()
    for _ in range(3):
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    done = cut_plans.response(session, settings, _plan(bench, plan.id))
    _edit, track, _total = cut_plans._material(bench.fresh(row.id))
    lines = cuts.lines_of(track)
    edits_ = [session.get(StudioEdit, p["edit_id"]) for p in done["parts"]]
    # Part 1 begins the video; parts 2 and 3 begin with line 2 and line 4, said again.
    trims = [load_recipe(e.recipe.body).trim for e in edits_]
    assert trims[0].start_ms == 0
    assert trims[1].start_ms == cuts.cut_before(lines, 2) < proposed.parts[1]["start_ms"]
    assert trims[2].start_ms == cuts.cut_before(lines, 4) < proposed.parts[2]["start_ms"]
    assert all(p["recap_ms"] <= cuts.MAX_RECAP_MS for p in done["parts"])
    assert [t.end_ms for t in trims] == [p["end_ms"] for p in proposed.parts]
    # The repeated line is shown again as the part's first subtitle.
    second = [cue["text"] for cue in edits_[1].subtitle_track.body["cues"]]
    assert second[0] == lines[1].text and lines[2].text in second
    titles = [session.get(MediaAsset, e.final_asset_id).title for e in edits_]
    assert titles == [
        "Mèo cam đi giao hàng (1/3): Part 1",
        "Mèo cam đi giao hàng (2/3): Part 2",
        "Mèo cam đi giao hàng (3/3): Part 3",
    ]
    # And each part is as long as what it shows.
    for part, edit in zip(done["parts"], edits_, strict=True):
        final = session.get(MediaAsset, edit.final_asset_id)
        assert final.duration_seconds == pytest.approx(part["duration_ms"] / 1000, abs=0.3)


def test_a_version_that_was_cut_can_be_cut_again(long, organization) -> None:
    """Owner, 2026-12-16: "after cutting I still want to be able to cut again". The new cut
    is a plan of its own with new videos; the earlier parts stay and are no longer planned."""
    from affilio.modules.studio import targets

    bench, row = long
    session, settings = bench.world.session, bench.settings
    first = cut_plans.ask(session, bench.fresh(row.id))
    session.commit()
    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 4)))
    # While it is being looked at, asking again starts nothing over.
    assert cut_plans.ask(session, bench.fresh(row.id), again=True).id == first.id
    cut_plans.confirm(session, settings, _plan(bench, first.id), None)
    session.commit()
    for _ in range(2):
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    assert cut_plans.settle_all(session) == 1
    session.commit()
    done = _plan(bench, first.id)
    assert done.state == State.DONE
    old_finals = [p["final_asset_id"] for p in cut_plans.response(session, settings, done)["parts"]]

    # Asked plainly, the cut that is done is the answer; asked again, a new plan begins.
    assert cut_plans.ask(session, bench.fresh(row.id)).id == first.id
    second = cut_plans.ask(session, bench.fresh(row.id), again=True)
    session.commit()
    assert second.id != first.id and second.state == State.ASKED and second.parts == []
    assert cut_plans.current(session, bench.fresh(row.id)).id == second.id
    assert _plan(bench, first.id).state == State.DONE  # the earlier one is what it was
    assert cut_plans.summary(session, settings, bench.fresh(row.id))["plan_id"] == second.id

    assert cut_plans.run_next(bench.world.factory, settings, cutter=FakeCutter(starts=(1, 3, 5)))
    cut_plans.confirm(session, settings, _plan(bench, second.id), None)
    session.commit()
    for _ in range(3):
        assert bench.world.run().status == StudioEditStatus.SUCCEEDED
    new_finals = [
        p["final_asset_id"]
        for p in cut_plans.response(session, settings, _plan(bench, second.id))["parts"]
    ]
    assert len(new_finals) == 3 and not set(new_finals) & set(old_finals)  # new videos
    assert all(session.get(MediaAsset, f) is not None for f in old_finals)  # the old ones stay

    # Autopilot is told which cut counts.
    known = targets.plans_for(session, organization.id, [*old_finals, *new_finals])
    assert all(known[f].series.replaced for f in old_finals)
    assert not any(known[f].series.replaced for f in new_finals)
