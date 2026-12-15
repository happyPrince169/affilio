"""Affiliate link delivery against the mock provider (D2.1). Needs TEST_DATABASE_URL.

Nothing here reaches Meta: the mock provider keeps comments in process memory.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole
from affilio.db.session import dispose_engine, get_session_factory
from affilio.modules.accounts.models import SocialAccount
from affilio.modules.accounts.providers.mock import MockMetaProvider
from affilio.modules.publishing import link_delivery
from affilio.modules.publishing.models import (
    PublicationJob,
    PublicationLinkDelivery,
    PublicationSnapshot,
)
from tests.auth_helpers import sign_in
from tests.engine_helpers import (
    ALPHA,
    GAMMA,
    connect_pages,
    drive,
    engine_env,
    refresh,
    start_job,
)
from tests.publishing_helpers import (
    add_link,
    approve_flow,
    create_campaign,
    create_publication,
    make_final,
)

pytestmark = pytest.mark.database

WORKER = "link-test-worker"
QUEUE = "/api/v1/publishing/link-deliveries/queue"


def _client(monkeypatch, media_dirs, organization, db_session, **env: str) -> Iterator[TestClient]:
    engine_env(monkeypatch, media_dirs, organization)
    monkeypatch.setenv("META_COMMENT_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("LINK_VERIFY_DELAYS_SECONDS", "0,0")
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    MockMetaProvider.reset()
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield client
    dispose_engine()
    MockMetaProvider.reset()
    get_settings.cache_clear()


@pytest.fixture
def api(monkeypatch, media_dirs, organization, schema, db_session) -> Iterator[TestClient]:
    yield from _client(monkeypatch, media_dirs, organization, db_session)


@pytest.fixture
def world(api: TestClient, db_session: Session, organization, media_dirs) -> dict:
    return {
        "pages": connect_pages(api),
        "asset": make_final(db_session, organization, media_dirs, "reel_v1.mp4"),
        "campaign": create_campaign(api, "Link campaign"),
        "link": add_link(api, url="https://s.shopee.vn/AbCdEf123"),
    }


def make_job(api: TestClient, campaign_id: str, asset_id: str, account_id: str, **content):
    return approve_flow(api, create_publication(api, campaign_id, asset_id, account_id, **content))


def publish(
    api: TestClient, world: dict, page: str = ALPHA, *, with_link: bool = True, asset=None, **kw
):
    """Approve, start and drive one Reel to PUBLISHED. Returns the refreshed publication.

    `asset` is the video to post when it is not the world's (a video is posted once, R1E)."""
    if with_link:
        kw.setdefault("link_ids", [world["link"]["id"]])
    video = world["asset"] if asset is None else asset
    job = make_job(api, world["campaign"]["id"], str(video.id), world["pages"][page]["id"], **kw)
    start_job(api, job)
    drive()
    job = refresh(api, job["id"])
    assert job["status"] == "published", job
    return job


def drive_links(max_steps: int = 20, worker_id: str = WORKER) -> int:
    settings = get_settings()
    factory = get_session_factory()
    steps = 0
    for _ in range(max_steps):
        started = link_delivery.run_due(factory, settings, worker_id=worker_id)
        if not started:
            break
        steps += started
    return steps


def delivery_of(session: Session, job_id: str) -> PublicationLinkDelivery | None:
    session.expire_all()
    return session.scalar(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == uuid.UUID(job_id))
    )


def own_comments(delivery: PublicationLinkDelivery) -> list[dict]:
    return [
        c
        for c in MockMetaProvider.comments_on(delivery.reel_video_id)
        if c["from_id"] == delivery.page_external_id
    ]


# ---------------------------------------------------------------------------- happy path


def test_comment_is_posted_and_read_back(api, world, db_session):
    job = publish(api, world, cta="Mua ngay")
    opened = delivery_of(db_session, job["id"])
    assert opened is not None and opened.link_status == "pending"
    assert opened.placement == "first_comment" and opened.pin_status == "pending"
    assert opened.affiliate_url == world["link"]["url"]
    assert opened.expected_comment == f"Mua ngay\n{world['link']['url']}"

    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted"
    assert done.verification == "api_read_back"
    assert done.request_status == "confirmed"
    assert done.target_strategy == "video_id" and done.target_object_id == done.reel_video_id
    comments = own_comments(done)
    assert [c["id"] for c in comments] == [done.comment_id]
    assert world["link"]["url"] in comments[0]["message"]
    assert done.evidence["read_back"]["from_id"] == ALPHA
    # No documented pin API: recorded as unsupported, and no task is opened for it.
    assert done.pin_status == "unsupported"
    assert done.exception_kind is None
    assert api.get(QUEUE).json()["items"] == []

    detail = refresh(api, job["id"])
    assert detail["link_delivery"]["link_status"] == "posted"
    assert detail["effective_link_placement"] == "first_comment"
    assert detail["approved_snapshot"]["link_delivery"]["affiliate_url"] == world["link"]["url"]
    # The Reel description never received the link: the placement was not changed silently.
    assert world["link"]["url"] not in MockMetaProvider.video(done.reel_video_id)["description"]


def test_existing_page_comment_is_adopted_instead_of_creating_another(api, world, db_session):
    job = publish(api, world)
    delivery = delivery_of(db_session, job["id"])
    url, video = world["link"]["url"], delivery.reel_video_id
    MockMetaProvider.add_foreign_comment(video, f"cheaper here {url}")  # someone else
    mine = MockMetaProvider.add_foreign_comment(video, f"Deal: {url}", from_id=ALPHA)

    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted" and done.comment_id == mine
    assert MockMetaProvider.comment_calls(video) == 0  # nothing was sent


def test_a_strangers_comment_with_the_link_is_not_adopted(api, world, db_session):
    job = publish(api, world)
    delivery = delivery_of(db_session, job["id"])
    stranger = MockMetaProvider.add_foreign_comment(delivery.reel_video_id, world["link"]["url"])
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted" and done.comment_id != stranger
    assert len(own_comments(done)) == 1


def test_post_id_strategy_targets_the_post(
    monkeypatch, media_dirs, organization, schema, db_session
):
    for api in _client(
        monkeypatch, media_dirs, organization, db_session, META_COMMENT_TARGET_STRATEGY="post_id"
    ):
        world = {
            "pages": connect_pages(api),
            "asset": make_final(db_session, organization, media_dirs, "reel_v1.mp4"),
            "campaign": create_campaign(api, "Post id campaign"),
            "link": add_link(api),
        }
        job = publish(api, world)
        drive_links()
        done = delivery_of(db_session, job["id"])
        assert done.link_status == "posted" and done.target_strategy == "post_id"
        assert done.target_object_id == done.reel_post_id != done.reel_video_id
        assert MockMetaProvider.comment_calls(done.reel_video_id) == 0


# ---------------------------------------------------------------------------- explicit failures


def test_permission_denied_opens_a_task_and_the_reel_stays_published(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_permission_denied")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.exception_kind == "permission_failure" and done.failure_code == "permission_denied"
    assert done.request_status == "rejected" and own_comments(done) == []
    assert done.sla_due_at - done.exception_opened_at == timedelta(seconds=900)
    assert refresh(api, job["id"])["status"] == "published"

    queue = api.get(QUEUE).json()
    assert queue["automation_enabled"] is True and queue["pinning_supported"] is False
    [item] = queue["items"]
    assert item["page_name"] == "Mock Page Alpha"
    assert item["affiliate_url"] == world["link"]["url"]
    assert item["expected_comment"] and item["reel_url"]
    assert item["retry_eligible"] is True and item["retry_requires_confirmation"] is False

    # After the permission is fixed, a retry delivers the comment.
    response = api.post(f"/api/v1/publishing/link-deliveries/{done.id}/retry", json={})
    assert response.status_code == 200, response.text
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted" and len(own_comments(done)) == 1
    assert done.evidence["exceptions"][0]["code"] == "permission_denied"


def test_missing_scope_is_detected_before_any_call(api, world, db_session):
    job = publish(api, world)
    account = db_session.get(SocialAccount, uuid.UUID(world["pages"][ALPHA]["id"]))
    account.connection.granted_scopes = ["pages_show_list", "pages_manage_posts"]
    db_session.commit()
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.exception_kind == "permission_failure"
    assert done.failure_code == "permission_missing"
    assert "pages_manage_engagement" in done.failure_reason
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 0


def test_unsupported_target_opens_a_task(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_unsupported_target")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.exception_kind == "unsupported_target"
    assert done.failure_code == "unsupported_target" and own_comments(done) == []


def test_policy_block_is_not_retryable(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_policy_block")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.failure_code == "policy_blocked" and done.exception_kind == "link_incomplete"
    response = api.post(f"/api/v1/publishing/link-deliveries/{done.id}/retry", json={})
    assert response.status_code == 409


def test_rate_limit_waits_then_posts_exactly_once(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_rate_limit")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted"
    assert len(own_comments(done)) == 1
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 2
    assert done.evidence["transient"][0]["code"] == "rate_limited"


def test_missing_affiliate_link_goes_straight_to_an_operator(api, world, db_session):
    job = publish(api, world, with_link=False)
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.failure_code == "missing_affiliate_link"
    assert drive_links() == 0
    [item] = api.get(QUEUE).json()["items"]
    assert item["retry_eligible"] is False and item["retry_blocked_reason"]
    assert refresh(api, job["id"])["status"] == "published"


# ---------------------------------------------------------------------------- uncertain outcomes


def test_timeout_after_the_comment_was_created_is_reconciled_by_reading(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_timeout_applied")
    link_delivery.run_due(get_session_factory(), get_settings(), worker_id=WORKER)
    mid = delivery_of(db_session, job["id"])
    assert mid.link_status == "posting" and mid.request_status == "unknown"
    assert mid.comment_id is None

    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted" and done.verification == "api_read_back"
    assert len(own_comments(done)) == 1
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 1  # never sent again


def test_timeout_without_a_comment_allows_one_resend_after_read_backs(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_timeout_lost")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted"
    assert len(own_comments(done)) == 1
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 2
    assert done.send_count == 2


def test_two_unknown_outcomes_escalate_and_retry_needs_confirmation(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_timeout_lost")
    MockMetaProvider.script_fault(ALPHA, "comment_timeout_lost")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.exception_kind == "reconciliation_required"
    assert done.failure_code == "comment_outcome_unknown"
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 2  # and not a third time
    [item] = api.get(QUEUE).json()["items"]
    assert item["retry_eligible"] is True and item["retry_requires_confirmation"] is True

    path = f"/api/v1/publishing/link-deliveries/{done.id}"
    assert api.post(f"{path}/retry", json={}).status_code == 409
    # "Check" only reads: it finds nothing and changes nothing.
    checked = api.post(f"{path}/check").json()
    assert checked["link_status"] == "link_incomplete"
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 2
    assert api.post(f"{path}/retry", json={"confirm_no_comment": True}).status_code == 200
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted" and len(own_comments(done)) == 1


def test_comment_id_that_cannot_be_read_back_is_kept_and_escalated(api, world, db_session):
    job = publish(api, world)
    MockMetaProvider.script_fault(ALPHA, "comment_invisible")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.exception_kind == "reconciliation_required"
    assert done.failure_code == "comment_unverified"
    assert done.comment_id is not None  # preserved as evidence
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 1  # never a second comment


def test_worker_restart_after_intent_reconciles_instead_of_resending(api, world, db_session):
    job = publish(api, world)
    delivery = delivery_of(db_session, job["id"])
    # A worker persisted its intent, the provider created the comment, and the worker died
    # before recording anything. Its lease has expired.
    delivery.link_status = "posting"
    delivery.request_status = "intent"
    delivery.send_count = 1
    delivery.target_strategy = "video_id"
    delivery.target_object_id = delivery.reel_video_id
    delivery.lease_owner = "dead-worker"
    delivery.lease_expires_at = datetime.now(UTC) - timedelta(seconds=5)
    db_session.commit()
    MockMetaProvider.add_foreign_comment(
        delivery.reel_video_id, delivery.expected_comment, from_id=ALPHA
    )

    drive_links(worker_id="new-worker")
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "posted"
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 0
    assert len(own_comments(done)) == 1
    assert any("intent found without a response" in n for n in done.evidence["notes"])


# ---------------------------------------------------------------------------- concurrency


def test_a_leased_delivery_is_not_claimed_or_run_by_another_worker(api, world, db_session):
    job = publish(api, world)
    delivery = delivery_of(db_session, job["id"])
    factory, settings = get_session_factory(), get_settings()
    with factory() as session:
        first = link_delivery.claim_due(session, worker_id="w1", limit=5, lease_seconds=60)
        session.commit()
    with factory() as session:
        second = link_delivery.claim_due(session, worker_id="w2", limit=5, lease_seconds=60)
        session.commit()
    assert first == [delivery.id] and second == []
    with factory() as session:
        assert link_delivery.run_step(session, settings, delivery.id, worker_id="w2") is None
    assert MockMetaProvider.comment_calls(delivery.reel_video_id) == 0
    # Operators are kept away while the publisher holds the lease.
    busy = api.post(f"/api/v1/publishing/link-deliveries/{delivery.id}/complete", json={})
    assert busy.status_code == 409 and busy.json()["error"]["code"] == "link_delivery_busy"
    with factory() as session:
        link_delivery.run_step(session, settings, delivery.id, worker_id="w1")
    drive_links()
    assert len(own_comments(delivery_of(db_session, job["id"]))) == 1


def test_opening_twice_keeps_one_delivery_per_publication(api, world, db_session):
    job = publish(api, world)
    row = db_session.get(PublicationJob, uuid.UUID(job["id"]))
    upload = row.uploads[-1]
    again = link_delivery.open_for_published(db_session, get_settings(), job=row, upload=upload)
    db_session.commit()
    rows = db_session.scalars(
        select(PublicationLinkDelivery).where(PublicationLinkDelivery.job_id == row.id)
    ).all()
    assert len(rows) == 1 and again.id == rows[0].id


def test_multiple_pages_each_get_their_own_comment(
    api, world, db_session, organization, media_dirs
):
    a = publish(api, world, ALPHA)
    # R1E, ADR 0030: a video is posted once on a platform, so the second Page gets its own.
    refused = api.post(
        "/api/v1/publishing/publications",
        json={
            "campaign_id": world["campaign"]["id"],
            "media_asset_id": str(world["asset"].id),
            "social_account_id": world["pages"][GAMMA]["id"],
            "link_ids": [world["link"]["id"]],
        },
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["error"]["code"] == "duplicate_publication"
    assert refused.json()["error"]["details"]["code"] == "posted_once"
    other = make_final(db_session, organization, media_dirs, "reel_v2.mp4")
    g = publish(api, world, GAMMA, asset=other)
    drive_links()
    da, dg = delivery_of(db_session, a["id"]), delivery_of(db_session, g["id"])
    assert da.link_status == dg.link_status == "posted"
    assert da.page_external_id == ALPHA and dg.page_external_id == GAMMA
    assert da.reel_video_id != dg.reel_video_id and da.comment_id != dg.comment_id
    assert [c["from_id"] for c in own_comments(da)] == [ALPHA]
    assert [c["from_id"] for c in own_comments(dg)] == [GAMMA]


# ---------------------------------------------------------------------------- placements


def test_caption_placement_is_verified_from_the_published_description(api, world, db_session):
    job = publish(api, world, link_placement="caption")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.placement == "caption" and done.link_status == "posted"
    assert done.caption_verified is True and done.pin_status == "not_required"
    assert world["link"]["url"] in MockMetaProvider.video(done.reel_video_id)["description"]
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 0


def test_both_placement_needs_the_comment_to_count_as_posted(api, world, db_session):
    job = publish(api, world, link_placement="both", pin_if_supported=False)
    MockMetaProvider.script_fault(ALPHA, "comment_permission_denied")
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.caption_verified is True
    assert done.link_status == "link_incomplete"  # the caption alone is not delivery
    assert done.pin_status == "not_required"


def test_page_default_and_publication_override(api, world, db_session, organization, media_dirs):
    page = world["pages"][GAMMA]["id"]
    patched = api.patch(
        f"/api/v1/accounts/{page}", json={"link_placement": "caption", "pin_if_supported": False}
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["link_placement"] == "caption"
    inherits = publish(api, world, GAMMA)
    assert delivery_of(db_session, inherits["id"]).placement == "caption"

    campaign = create_campaign(api, "Override campaign")
    # A video is posted once on a platform (R1E): the override is shown on another video.
    other = make_final(db_session, organization, media_dirs, "reel_v2.mp4")
    job = make_job(
        api,
        campaign["id"],
        str(other.id),
        page,
        link_ids=[world["link"]["id"]],
        link_placement="first_comment",
        pin_if_supported=True,
    )
    assert job["effective_link_placement"] == "first_comment"
    plan = job["approved_snapshot"]["link_delivery"]
    assert plan["placement"] == "first_comment" and plan["pin_if_supported"] is True
    assert plan["target"]["page_external_id"] == GAMMA


# ---------------------------------------------------------------------------- operator actions


def test_manual_completion_is_recorded_as_operator_reported(api, world, db_session):
    job = publish(api, world, with_link=False)
    done = delivery_of(db_session, job["id"])
    path = f"/api/v1/publishing/link-deliveries/{done.id}"
    bad = api.post(f"{path}/complete", json={"comment_url": "javascript:alert(1)"})
    assert bad.status_code == 422
    response = api.post(
        f"{path}/complete",
        json={"comment_url": "https://www.facebook.com/reel/1?comment_id=2", "note": "pasted"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["link_status"] == "posted" and body["verification"] == "operator_reported"
    assert body["resolved_by_label"] and body["resolution_note"] == "pasted"
    assert api.get(QUEUE).json()["items"] == []
    pinned = api.post(f"{path}/confirm-pin").json()
    assert pinned["pin_status"] == "pinned"


def test_stalled_automation_appears_in_the_queue(api, world, db_session):
    job = publish(api, world)
    delivery = delivery_of(db_session, job["id"])
    delivery.automation_deadline_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()
    [item] = api.get(QUEUE).json()["items"]
    assert item["automation_stalled"] is True and item["link_status"] == "pending"
    # Past its budget nothing is sent: the next step opens the task instead.
    drive_links()
    done = delivery_of(db_session, job["id"])
    assert done.link_status == "link_incomplete"
    assert done.failure_code == "automation_budget_exceeded"
    assert MockMetaProvider.comment_calls(done.reel_video_id) == 0


def test_viewer_cannot_use_the_queue(api, world, db_session, organization):
    with TestClient(create_app(), raise_server_exceptions=False) as viewer:
        sign_in(viewer, db_session, organization, role=MembershipRole.VIEWER)
        assert viewer.get(QUEUE).status_code == 403


# ---------------------------------------------------------------------------- compatibility


def test_publication_approved_before_d21_gets_no_delivery(api, world, db_session):
    job = make_job(
        api,
        world["campaign"]["id"],
        str(world["asset"].id),
        world["pages"][ALPHA]["id"],
        link_ids=[world["link"]["id"]],
    )
    # A snapshot written before migration 0021 has no link plan.
    snapshot = db_session.get(PublicationSnapshot, uuid.UUID(job["approved_snapshot"]["id"]))
    snapshot.link_delivery = None
    db_session.commit()
    start_job(api, job)
    drive()
    detail = refresh(api, job["id"])
    assert detail["status"] == "published" and detail["link_delivery"] is None
    assert delivery_of(db_session, job["id"]) is None
    assert drive_links() == 0


def test_feature_flag_off_changes_nothing(
    monkeypatch, media_dirs, organization, schema, db_session
):
    for api in _client(
        monkeypatch, media_dirs, organization, db_session, META_COMMENT_AUTOMATION_ENABLED="false"
    ):
        assert get_settings().meta_comment_automation_enabled is False
        world = {
            "pages": connect_pages(api),
            "asset": make_final(db_session, organization, media_dirs, "reel_v1.mp4"),
            "campaign": create_campaign(api, "Flag off"),
            "link": add_link(api),
        }
        job = publish(api, world, link_placement="both")
        assert job["link_delivery"] is None
        assert delivery_of(db_session, job["id"]) is None
        assert drive_links() == 0
        row = db_session.get(PublicationJob, uuid.UUID(job["id"]))
        video = MockMetaProvider.video(row.uploads[-1].provider_video_id)
        assert world["link"]["url"] not in video["description"]  # caption unchanged too
        assert MockMetaProvider.comment_calls(row.uploads[-1].provider_video_id) == 0
        queue = api.get(QUEUE).json()
        assert queue["automation_enabled"] is False and queue["items"] == []


def test_default_setting_is_disabled():
    from affilio.core.config import Settings

    assert Settings.model_fields["meta_comment_automation_enabled"].default is False
