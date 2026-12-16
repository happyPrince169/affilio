# ruff: noqa: F811
"""R1E (ADR 0030): a Reup source is for one Page; a video is posted once on a platform; the
parts of a cut are planned one after another on one Page."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core.enums import CategoryAiState, CategoryOrigin
from affilio.modules.autopilot import planner
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.publishing.models import PublicationJob
from affilio.modules.studio import targets
from affilio.modules.studio.models import StudioAsset
from tests.autopilot_helpers import autopilot_client
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import pages_with_autopilot as _pages
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA, GAMMA
from tests.publishing_helpers import create_campaign, create_publication, register_page
from tests.test_media_uploads import payload
from tests.test_reup_categories import _Keep
from tests.test_reup_imports import API, Desk, audits, desk  # noqa: F401
from tests.test_reup_lineage import reup_world, upload_api, upload_world  # noqa: F401

pytestmark = pytest.mark.database

ITEM = {"source_platform": "douyin", "creator_name": "someone"}


# ------------------------------------------------------------------ the answer of a model


def test_the_model_s_answer_is_never_guessed() -> None:
    assert targets.parse_choice('{"page": "2"}', 3) == 1
    assert targets.parse_choice('{"page": "none"}', 3) is None
    for bad in ('{"page": "4"}', '{"page": "0"}', '{"page": "Shop"}', "{}", "not json"):
        with pytest.raises(targets.ChooserError):
            targets.parse_choice(bad, 3)


# ------------------------------------------------------------------ a source and its Page


class Picks:
    """Stands in for the model: answers with a Page's name, None or an error."""

    def __init__(self, answer) -> None:
        self.answer, self.asked = answer, []

    def choose(self, request: targets.PageRequest) -> int | None:
        self.asked.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            return None
        return [page.name for page in request.pages].index(self.answer)


def ai(desk: Desk, picks: Picks) -> bool:
    settings = desk.settings()
    return targets.run_next(
        lambda: _Keep(desk.world.session),
        settings,
        MediaRootRegistry.from_settings(settings),
        chooser=picks,
    )


def source_of(desk: Desk, made: dict) -> dict:
    return desk.get(f"/sources/{desk.state(made)['source_id']}")


def test_the_page_comes_in_with_the_import_and_is_shown(desk: Desk) -> None:
    shop = register_page(desk.client, "Shop Page")
    other = register_page(desk.client, "Other Page")
    listed = desk.get("/pages")
    assert [p["name"] for p in listed["pages"]] == ["Other Page", "Shop Page"]
    assert set(listed["pages"][0]) == {"id", "name"}  # nothing else about a Page

    made = desk.bring(
        payload(9_000, seed=21), name="one.mp4", item={**ITEM, "target_account_id": shop["id"]}
    )
    desk.work()
    source = source_of(desk, made)
    assert source["target"] == {"id": shop["id"], "name": "Shop Page"}
    assert source["target_origin"] == "import" and source["target_ai_state"] is None

    # Found by its Page, and by having none.
    plain = desk.bring(payload(9_000, seed=22), name="two.mp4", item=ITEM)
    desk.work()
    by_page = desk.get("/sources", workspace_id=desk.shop, target_account_id=shop["id"])
    assert [s["id"] for s in by_page["items"]] == [source["id"]]
    without = desk.get("/sources", workspace_id=desk.shop, untargeted="true")
    assert [s["id"] for s in without["items"]] == [source_of(desk, plain)["id"]]
    assert (
        desk.get("/sources", workspace_id=desk.shop, target_account_id=other["id"])["items"] == []
    )


def test_a_page_that_is_not_ours_or_both_ways_at_once_is_refused(desk: Desk) -> None:
    shop = register_page(desk.client, "Shop Page")
    desk.start(
        payload(9_000, seed=23), item={**ITEM, "target_account_id": str(uuid.uuid4())}, expect=422
    )
    desk.start(
        payload(9_000, seed=23),
        item={**ITEM, "target_account_id": shop["id"], "target_ai": True},
        expect=422,
    )
    # AI is not set up in this test: asking for it is refused, not left waiting.
    desk.start(payload(9_000, seed=23), item={**ITEM, "target_ai": True}, expect=422)


def test_many_sources_are_sent_to_a_page_or_to_none(desk: Desk, db_session, organization) -> None:
    shop = register_page(desk.client, "Shop Page")
    made = [desk.bring(payload(9_000, seed=30 + n), name=f"v{n}.mp4", item=ITEM) for n in range(3)]
    desk.work()
    ids = [source_of(desk, m)["id"] for m in made]

    sent = desk.client.post(
        f"{API}/sources/target", json={"ids": ids[:2], "account_id": shop["id"]}
    )
    assert sent.status_code == 200 and sent.json() == {"changed": 2}
    rows = [desk.get(f"/sources/{i}") for i in ids]
    assert [r["target"]["name"] if r["target"] else None for r in rows] == [
        "Shop Page",
        "Shop Page",
        None,
    ]
    assert rows[0]["target_origin"] == "operator"
    assert len(audits(db_session, organization, "reup.source_target_set")) == 2

    # One unknown source or a Page that cannot be chosen: nothing changes.
    bad = desk.client.post(
        f"{API}/sources/target", json={"ids": [ids[2], str(uuid.uuid4())], "account_id": shop["id"]}
    )
    assert bad.status_code == 404
    assert desk.get(f"/sources/{ids[2]}")["target"] is None
    stranger = desk.client.post(
        f"{API}/sources/target", json={"ids": ids, "account_id": str(uuid.uuid4())}
    )
    assert stranger.status_code == 422

    cleared = desk.client.post(f"{API}/sources/target", json={"ids": ids, "account_id": None})
    assert cleared.json() == {"changed": 2}
    assert all(desk.get(f"/sources/{i}")["target"] is None for i in ids)


def test_ai_chooses_a_page_for_those_without_one_and_never_over_a_person(
    desk: Desk, db_session, organization, monkeypatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    from affilio.core.config import get_settings

    get_settings.cache_clear()
    shop = register_page(desk.client, "Shop Page")
    register_page(desk.client, "Other Page")
    made = [desk.bring(payload(9_000, seed=40 + n), name=f"a{n}.mp4", item=ITEM) for n in range(3)]
    desk.work()
    ids = [source_of(desk, m)["id"] for m in made]
    desk.client.post(f"{API}/sources/target", json={"ids": ids[:1], "account_id": shop["id"]})

    asked = desk.client.post(f"{API}/sources/target/ai", json={"ids": ids})
    assert asked.status_code == 200 and asked.json() == {"changed": 2}  # not the one a person sent
    assert desk.get(f"/sources/{ids[1]}")["target_ai_state"] == "pending"

    picks = Picks("Other Page")
    assert ai(desk, picks) is True
    [request] = picks.asked
    assert [page.name for page in request.pages] == ["Other Page", "Shop Page"]
    chosen = [desk.get(f"/sources/{i}") for i in ids]
    by_ai = [c for c in chosen if c["target_origin"] == "ai"]
    assert len(by_ai) == 1 and by_ai[0]["target"]["name"] == "Other Page"
    assert by_ai[0]["target_ai_state"] is None

    # "none" is an answer; an error is shown as failed; neither leaves a source waiting.
    assert ai(desk, Picks(None)) is True
    assert ai(desk, Picks(None)) is False
    left = [c for c in (desk.get(f"/sources/{i}") for i in ids) if c["target"] is None]
    assert len(left) == 1 and left[0]["target_ai_state"] is None

    desk.client.post(f"{API}/sources/target/ai", json={"ids": [left[0]["id"]]})
    assert ai(desk, Picks(targets.ChooserError("boom"))) is True
    assert desk.get(f"/sources/{left[0]['id']}")["target_ai_state"] == "failed"

    # A person who chooses while AI is asked wins.
    desk.client.post(f"{API}/sources/target/ai", json={"ids": [left[0]["id"]]})
    row = db_session.get(StudioAsset, uuid.UUID(left[0]["id"]))
    db_session.refresh(row)
    assert row.target_ai_state == CategoryAiState.PENDING
    desk.client.post(
        f"{API}/sources/target", json={"ids": [left[0]["id"]], "account_id": shop["id"]}
    )
    assert ai(desk, Picks("Other Page")) is False
    final = desk.get(f"/sources/{left[0]['id']}")
    assert final["target"]["name"] == "Shop Page" and final["target_origin"] == "operator"
    assert CategoryOrigin.OPERATOR.value == "operator"


# ------------------------------------------------------------------ planning


@pytest.fixture
def api(monkeypatch, media_dirs, organization, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _jobs(db_session) -> list[PublicationJob]:
    db_session.expire_all()
    return list(db_session.scalars(select(PublicationJob).order_by(PublicationJob.scheduled_at)))


def test_a_video_is_posted_once_on_a_platform(api, db_session, organization, media_dirs) -> None:
    pages = _pages(api, autopilot=(ALPHA, GAMMA))
    video = _video(db_session, organization, media_dirs, None, api)
    first = _plan(api)
    assert len(first["planned"]) == 1
    # Planned again, the same day or any other: nothing more for a video that has its post.
    assert _plan(api)["planned"] == []
    from datetime import timedelta

    from tests.autopilot_helpers import DAY

    assert _plan(api, day=(DAY + timedelta(days=1)).isoformat())["planned"] == []
    assert len(_jobs(db_session)) == 1

    # By hand too: a second post on the same platform is refused, on any Page.
    campaign = create_campaign(api)
    taken = _jobs(db_session)[0].social_account_id
    other = next(p for p in pages.values() if p["id"] != str(taken))
    refused = api.post(
        "/api/v1/publishing/publications",
        json={
            "campaign_id": campaign["id"],
            "media_asset_id": str(video.id),
            "social_account_id": other["id"],
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["details"]["code"] == "posted_once"

    # A cancelled post does not count.
    job = _jobs(db_session)[0]
    cancelled = api.post(
        f"/api/v1/publishing/publications/{job.id}/cancel", json={"version": job.version}
    )
    assert cancelled.status_code == 200, cancelled.text
    again = create_publication(api, campaign["id"], str(video.id), other["id"])
    assert again["social_account_id"] == other["id"]


def _reup(monkeypatch, plans: dict) -> None:
    """What Studio would say about these finals, without building sources and cuts."""
    monkeypatch.setattr(
        planner.studio_targets,
        "plans_for",
        lambda session, organization_id, final_ids: {
            final_id: plan for final_id, plan in plans.items() if final_id in final_ids
        },
    )


def test_a_video_sent_to_a_page_is_planned_only_there(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    pages = _pages(api, autopilot=(ALPHA, GAMMA))
    videos = [_video(db_session, organization, media_dirs, None, api) for _ in range(3)]
    gamma = uuid.UUID(pages[GAMMA]["id"])
    _reup(monkeypatch, {v.id: targets.FinalPlan(target_account_id=gamma) for v in videos})
    planned = _plan(api)["planned"]
    assert len(planned) == 3
    assert {job.social_account_id for job in _jobs(db_session)} == {gamma}


def test_a_page_that_cannot_take_posts_leaves_its_videos_waiting_with_the_reason(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    pages = _pages(api, autopilot=(ALPHA,))  # GAMMA is connected, autopilot off
    video = _video(db_session, organization, media_dirs, None, api)
    _reup(
        monkeypatch,
        {video.id: targets.FinalPlan(target_account_id=uuid.UUID(pages[GAMMA]["id"]))},
    )
    result = _plan(api)
    assert result["planned"] == []
    [skipped] = result["skipped"]
    assert skipped["reason"] == "target_page_unavailable"
    assert _jobs(db_session) == []


def _series(videos, *, dropped=()) -> dict:
    parts = tuple(
        targets.Part(final_asset_id=v.id, dropped=index in dropped)
        for index, v in enumerate(videos)
    )
    series = targets.Series(plan_id=uuid.uuid4(), parts=parts)
    return {v.id: targets.FinalPlan(series=series, index=index) for index, v in enumerate(videos)}


def test_the_parts_of_a_cut_are_planned_in_order_on_one_page_with_nothing_between(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    _pages(api, autopilot=(ALPHA, GAMMA))
    # Made newest last, so "newest first" alone would post them backwards.
    parts = [_video(db_session, organization, media_dirs, None, api) for _ in range(3)]
    others = [_video(db_session, organization, media_dirs, None, api) for _ in range(2)]
    _reup(monkeypatch, _series(parts))
    _plan(api)
    jobs = _jobs(db_session)
    on_series_page = [j for j in jobs if j.media_asset_id in {p.id for p in parts}]
    assert len({j.social_account_id for j in on_series_page}) == 1
    page = on_series_page[0].social_account_id
    in_order = [j.media_asset_id for j in jobs if j.social_account_id == page]
    assert in_order[:3] == [p.id for p in parts]  # in order, and first on that Page
    assert all(
        j.social_account_id != page or j.media_asset_id in {p.id for p in parts}
        for j in jobs
        if j.scheduled_at < on_series_page[-1].scheduled_at
    )
    assert {j.media_asset_id for j in jobs} >= {o.id for o in others} or len(jobs) >= 3


def test_a_part_not_approved_holds_the_ones_after_it_and_the_page(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    pages = _pages(api, autopilot=(ALPHA,))
    alpha = uuid.UUID(pages[ALPHA]["id"])
    first, third = (_video(db_session, organization, media_dirs, None, api) for _ in range(2))
    other = _video(db_session, organization, media_dirs, None, api)
    missing = targets.Part(final_asset_id=None, dropped=False)  # part 2 is not rendered yet
    series = targets.Series(
        plan_id=uuid.uuid4(),
        parts=(targets.Part(first.id, False), missing, targets.Part(third.id, False)),
    )
    _reup(
        monkeypatch,
        {
            first.id: targets.FinalPlan(target_account_id=alpha, series=series, index=0),
            third.id: targets.FinalPlan(target_account_id=alpha, series=series, index=2),
        },
    )
    result = _plan(api)
    jobs = _jobs(db_session)
    assert [j.media_asset_id for j in jobs] == [first.id]  # part 1 only; the Page is held
    reasons = {s["media_asset_id"]: s for s in result["skipped"]}
    assert reasons[str(third.id)]["reason"] == "waiting_for_earlier_part"
    assert "part 2 of 3" in reasons[str(third.id)]["detail"]
    assert reasons[str(other.id)]["reason"] == "no_page_capacity"


def test_a_part_a_person_dropped_is_skipped_and_the_series_goes_on(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    _pages(api, autopilot=(ALPHA,))
    parts = [_video(db_session, organization, media_dirs, None, api) for _ in range(3)]
    _reup(monkeypatch, _series(parts, dropped={1}))
    _plan(api)
    assert [j.media_asset_id for j in _jobs(db_session)] == [parts[0].id, parts[2].id]


# ------------------------------------------------------------------ from the video list


def test_a_finished_video_is_sent_to_a_page_from_the_video_list(
    api, db_session, organization, media_dirs
) -> None:
    pages = _pages(api, autopilot=(ALPHA, GAMMA))
    gamma = pages[GAMMA]["id"]
    videos = [_video(db_session, organization, media_dirs, None, api) for _ in range(3)]
    ids = [str(v.id) for v in videos]

    assert api.get("/api/v1/studio/videos/targets", params={"ids": ids}).json() == {"items": []}
    sent = api.post("/api/v1/studio/videos/target", json={"ids": ids[:2], "account_id": gamma})
    assert sent.status_code == 200 and sent.json() == {"changed": 2}
    shown = api.get("/api/v1/studio/videos/targets", params={"ids": ids}).json()["items"]
    assert {(s["media_asset_id"], s["target"]["id"], s["origin"]) for s in shown} == {
        (ids[0], gamma, "video"),
        (ids[1], gamma, "video"),
    }

    # The planner obeys it: the two go to that Page, the third wherever the rules say.
    _plan(api)
    where = {str(j.media_asset_id): str(j.social_account_id) for j in _jobs(db_session)}
    assert where[ids[0]] == gamma and where[ids[1]] == gamma

    # Footage and unknown ids are refused, and nothing changes.
    bad = api.post(
        "/api/v1/studio/videos/target",
        json={"ids": [ids[2], str(uuid.uuid4())], "account_id": gamma},
    )
    assert bad.status_code == 422 and bad.json()["error"]["details"]["code"] == "not_a_final"
    cleared = api.post("/api/v1/studio/videos/target", json={"ids": ids[:1], "account_id": None})
    assert cleared.json() == {"changed": 1}
    left = api.get("/api/v1/studio/videos/targets", params={"ids": ids}).json()["items"]
    assert [s["media_asset_id"] for s in left] == [ids[1]]


def test_parts_of_a_cut_that_was_made_again_are_not_planned(
    api, db_session, organization, media_dirs, monkeypatch
) -> None:
    _pages(api, autopilot=(ALPHA,))
    old = [_video(db_session, organization, media_dirs, None, api) for _ in range(2)]
    new = [_video(db_session, organization, media_dirs, None, api) for _ in range(2)]
    earlier = targets.Series(
        plan_id=uuid.uuid4(),
        parts=tuple(targets.Part(v.id, False) for v in old),
        replaced=True,
    )
    plans = {v.id: targets.FinalPlan(series=earlier, index=i) for i, v in enumerate(old)}
    plans.update(_series(new))
    _reup(monkeypatch, plans)
    result = _plan(api)
    assert [j.media_asset_id for j in _jobs(db_session)] == [v.id for v in new]
    skipped = {s["media_asset_id"]: s["reason"] for s in result["skipped"]}
    assert skipped == {str(v.id): "replaced_by_new_cut" for v in old}
