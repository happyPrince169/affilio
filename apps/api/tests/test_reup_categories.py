"""Reup R1D: a category and the platform's page details at import, and AI categorising."""
# ruff: noqa: F811, RUF001

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from affilio.core.enums import CategoryAiState, CategoryOrigin
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.studio import categorize
from affilio.modules.studio.categorize import CategorizerError, CategoryRequest
from affilio.modules.studio.models import StudioAsset
from tests.test_media_uploads import payload
from tests.test_reup_imports import API, Desk, audits, desk  # noqa: F401
from tests.test_reup_lineage import reup_world, upload_api, upload_world  # noqa: F401

pytestmark = pytest.mark.database
CATEGORIES = "/api/v1/content-categories"

DETAILS = {
    "description": "第5集：闪身步终极组合 #健身 #瘦身",
    "hashtags": ["健身", "瘦身"],
    "posted_at": "2026-10-14T08:46:56Z",
    "collection": {"name": "训练", "episode": 5, "total": 92},
    "music_title": "@someone创作的原声",
    "music_author": "someone",
    "ai_generated": True,
    "stats": {"likes": 12154, "comments": 379, "favorites": 3898, "shares": 842},
    "read_from": "page_data",
}


class Shop:
    """Product categories of the organization: two active, one archived, one of another facet."""

    def __init__(self, desk: Desk) -> None:
        post = desk.client.post
        roots = {r["facet"]: r for r in post(f"{CATEGORIES}/ensure-facets").json()["roots"]}

        def make(facet: str, name: str) -> str:
            made = post(CATEGORIES, json={"name": name, "parent_id": roots[facet]["id"]})
            assert made.status_code == 201, made.text
            return made.json()["id"]

        self.fitness = make("product_category", "Fitness")
        self.pets = make("product_category", "Pets")
        self.old = make("product_category", "Old")
        archived = desk.client.patch(f"{CATEGORIES}/{self.old}", json={"status": "archived"})
        assert archived.status_code == 200, archived.text
        self.review = make("content_type", "Review")
        self.root = roots["product_category"]["id"]


@pytest.fixture
def shop(desk: Desk) -> Shop:
    return Shop(desk)


class Picks:
    """Stands in for Claude: answers with a category name, None or an error."""

    def __init__(self, answer) -> None:
        self.answer, self.asked = answer, []

    def choose(self, request: CategoryRequest) -> int | None:
        self.asked.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return None if self.answer is None else request.categories.index(self.answer)


class _Keep:
    """The test's own session, handed out like a session factory's and left open."""

    def __init__(self, session) -> None:
        self.session = session

    def __enter__(self):
        return self.session

    def __exit__(self, *_):
        self.session.expire_all()


def ai(desk: Desk, picks: Picks, **kw) -> bool:
    settings = desk.settings()
    return categorize.run_next(
        lambda: _Keep(desk.world.session),
        settings,
        MediaRootRegistry.from_settings(settings),
        categorizer=picks,
        **kw,
    )


def source_of(desk: Desk, made: dict) -> dict:
    return desk.get(f"/sources/{desk.state(made)['source_id']}")


def test_the_choices_are_the_active_product_categories(desk: Desk, shop: Shop) -> None:
    options = desk.get("/categories")
    assert [c["name"] for c in options["categories"]] == ["Fitness", "Pets"]
    assert options["ai_available"] is False  # no key in the test environment


def test_a_category_and_the_page_details_come_in_with_the_import(
    desk: Desk,
    shop: Shop,
    db_session,
    organization,
) -> None:
    item = {
        "source_platform": "douyin",
        "source_video_id": "7697813258194953587",
        "creator_id": "MS4wLjABAAAAAdkJOtOOpwsCEcJ",
        "creator_name": "someone",
        "category_id": shop.fitness,
        "details": DETAILS,
    }
    made = desk.bring(payload(9_000, seed=1), item=item)
    assert desk.work() == 1
    source = source_of(desk, made)
    assert source["category"] == {"id": shop.fitness, "name": "Fitness"}
    assert source["category_origin"] == "import" and source["category_ai_state"] is None
    assert source["creator_id"] == "MS4wLjABAAAAAdkJOtOOpwsCEcJ"
    assert source["details"]["hashtags"] == ["健身", "瘦身"]
    assert source["details"]["collection"] == {"name": "训练", "episode": 5, "total": 92}
    assert source["details"]["stats"]["likes"] == 12154
    assert source["details"]["ai_generated"] is True
    assert source["details"]["posted_at"].startswith("2026-10-14T08:46:56")

    plain = desk.bring(payload(9_001, seed=2))
    desk.work()
    other = source_of(desk, plain)
    assert other["category"] is None and other["details"] is None

    listed = desk.get("/sources", workspace_id=desk.shop, category_id=shop.fitness)
    assert [x["id"] for x in listed["items"]] == [source["id"]]
    unfiled = desk.get("/sources", workspace_id=desk.shop, uncategorized=True)
    assert [x["id"] for x in unfiled["items"]] == [other["id"]]


@pytest.mark.parametrize("which", ["old", "review", "root", "foreign"])
def test_only_an_active_product_category_is_accepted(desk: Desk, shop: Shop, which: str) -> None:
    category = str(uuid.uuid4()) if which == "foreign" else getattr(shop, which)
    desk.start(
        payload(9_000, seed=3),
        item={"category_id": category},
        expect=404 if which == "foreign" else 422,
    )
    assert desk.files() == []


@pytest.mark.parametrize(
    "bad",
    [
        {"details": {"hashtags": ["x"] * 31}},
        {"details": {"stats": {"likes": -1}}},
        {"details": {"unknown": 1}},
        {"details": {"description": "x" * 4001}},
        {"category_id": "not-a-uuid"},
    ],
)
def test_details_are_validated(desk: Desk, bad: dict) -> None:
    desk.start(payload(9_000, seed=4), item=bad, expect=422)


def test_a_category_and_ai_cannot_both_be_asked(desk: Desk, shop: Shop) -> None:
    desk.start(
        payload(9_000, seed=5), item={"category_id": shop.fitness, "category_ai": True}, expect=422
    )


def test_ai_is_refused_where_it_is_not_set_up(desk: Desk, shop: Shop) -> None:
    refused = desk.client.post(
        f"{API}/imports",
        json={
            "workspace_id": desk.shop,
            "filename": "a.mp4",
            "size": 9_000,
            "batch_id": str(uuid.uuid4()),
            "item": {"category_ai": True},
        },
    )
    assert refused.status_code == 422
    assert "not set up" in refused.json()["error"]["message"]


def test_ai_files_a_waiting_source_and_says_it_was_ai(
    desk: Desk,
    shop: Shop,
    db_session,
    organization,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    from affilio.core.config import get_settings

    get_settings.cache_clear()
    assert desk.get("/categories")["ai_available"] is True
    item = {"source_platform": "douyin", "creator_name": "someone", "category_ai": True}
    made = desk.bring(
        payload(9_000, seed=6), name="Gym routine.mp4", item={**item, "details": DETAILS}
    )
    desk.work()
    waiting = source_of(desk, made)
    assert waiting["category"] is None and waiting["category_ai_state"] == "pending"

    # The thumbnail has not been made yet: AI waits for it.
    picks = Picks("Fitness")
    assert ai(desk, picks) is False and picks.asked == []
    later = datetime.now(UTC) + timedelta(minutes=6)
    assert ai(desk, picks, now=later) is True
    [asked] = picks.asked
    assert asked.categories == ["Fitness", "Pets"]  # active product categories only
    assert asked.title == "Gym routine" and asked.hashtags == ["健身", "瘦身"]
    assert asked.creator == "someone" and asked.collection == "训练"
    filed = source_of(desk, made)
    assert filed["category"]["name"] == "Fitness" and filed["category_origin"] == "ai"
    assert filed["category_ai_state"] is None
    [event] = audits(db_session, organization, "reup.source_categorized")
    assert event.data["by"] == "ai" and event.data["category_id"] == shop.fitness
    assert ai(desk, picks, now=later) is False  # nothing left waiting

    # A person's choice replaces it and is marked as theirs.
    path = f"{API}/sources/{filed['id']}"
    moved = desk.client.patch(path, json={"category_id": shop.pets}).json()
    assert moved["category"]["name"] == "Pets" and moved["category_origin"] == "operator"
    cleared = desk.client.patch(path, json={"category_id": None}).json()
    assert cleared["category"] is None and cleared["category_origin"] is None
    assert desk.client.patch(path, json={"category_id": shop.old}).status_code == 422

    # Asked again from the library.
    again = desk.client.patch(path, json={"category_ai": True}).json()
    assert again["category_ai_state"] == "pending"
    assert ai(desk, Picks(None), now=later + timedelta(minutes=6)) is True
    unfit = source_of(desk, made)
    assert unfit["category"] is None and unfit["category_ai_state"] is None  # "none" is an answer


def test_ai_failures_are_shown_and_a_person_s_choice_wins_a_race(
    desk: Desk,
    shop: Shop,
    db_session,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    from affilio.core.config import get_settings

    get_settings.cache_clear()
    later = datetime.now(UTC) + timedelta(minutes=6)
    made = desk.bring(payload(9_000, seed=7), item={"category_ai": True})
    desk.work()
    assert ai(desk, Picks(CategorizerError("the model declined")), now=later) is True
    failed = source_of(desk, made)
    assert failed["category"] is None and failed["category_ai_state"] == "failed"

    path = f"{API}/sources/{failed['id']}"
    desk.client.patch(path, json={"category_ai": True})

    class Slow(Picks):
        def choose(self, request):
            # The operator files it while Claude is thinking.
            desk.client.patch(path, json={"category_id": shop.pets})
            return super().choose(request)

    assert ai(desk, Slow("Fitness"), now=later + timedelta(minutes=6)) is True
    kept = source_of(desk, made)
    assert kept["category"]["name"] == "Pets" and kept["category_origin"] == "operator"


def test_ai_that_breaks_or_disappears_never_leaves_a_source_waiting(
    desk: Desk,
    shop: Shop,
    monkeypatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    from affilio.core.config import get_settings

    get_settings.cache_clear()
    later = datetime.now(UTC) + timedelta(minutes=6)
    first = desk.bring(payload(9_000, seed=20), item={"category_ai": True})
    second = desk.bring(payload(9_001, seed=21), item={"category_ai": True})
    third = desk.bring(payload(9_002, seed=22), item={"category_ai": True})
    desk.work()

    # Something nobody foresaw inside the call: that source fails, the worker goes on.
    assert ai(desk, Picks(RuntimeError("boom")), now=later) is True

    class OutOfRange(Picks):
        def choose(self, request):
            return 99

    assert ai(desk, OutOfRange(None), now=later) is True
    states = [source_of(desk, made)["category_ai_state"] for made in (first, second, third)]
    assert sorted(states, key=str) == ["failed", "failed", "pending"]
    assert all(source_of(desk, made)["category"] is None for made in (first, second, third))

    # The key is taken away while a source still waits: it is told, not left "choosing".
    settings = desk.settings(anthropic_api_key=None)
    assert settings.anthropic_api_key is None
    handled = categorize.run_next(
        lambda: _Keep(desk.world.session), settings, MediaRootRegistry.from_settings(settings)
    )
    assert handled is True
    assert {source_of(desk, made)["category_ai_state"] for made in (first, second, third)} == {
        "failed"
    }
    again = categorize.run_next(
        lambda: _Keep(desk.world.session), settings, MediaRootRegistry.from_settings(settings)
    )
    assert again is False


def test_ai_is_the_last_thing_the_worker_does(desk: Desk, monkeypatch) -> None:
    """One AI request per pass, and only in a pass that found no import, deletion or thumbnail
    to work on: core processing is never queued behind categorising."""
    from affilio.worker import runner

    calls: list[str] = []
    pending = {"imports": 1, "thumbnails": 1}

    class Importer:
        @classmethod
        def build(cls, *_, **__):
            return cls()

        def run_next(self):
            calls.append("import")
            if pending["imports"]:
                pending["imports"] -= 1
                return object()
            return None

    class Thumbnails:
        def __init__(self, *_):
            pass

        def process_pending(self, _factory) -> int:
            calls.append("thumbnail")
            done, pending["thumbnails"] = pending["thumbnails"], 0
            return done

    def categorise(*_, **__) -> bool:
        calls.append("ai")
        return True

    monkeypatch.setattr(runner, "SourceImporter", Importer)
    monkeypatch.setattr(runner, "ThumbnailGenerator", Thumbnails)
    monkeypatch.setattr(runner.categorize, "run_next", categorise)
    settings = desk.settings()
    registry = MediaRootRegistry.from_settings(settings)
    assert runner.run_once(settings=settings, registry=registry) is True  # the import
    assert runner.run_once(settings=settings, registry=registry) is True  # its thumbnail
    assert "ai" not in calls
    assert runner.run_once(settings=settings, registry=registry) is True  # nothing else: AI
    assert calls == ["import", "import", "thumbnail", "import", "thumbnail", "ai"]
    # One request per pass: a new import is looked for before the next one.
    pending["imports"] = 1
    assert runner.run_once(settings=settings, registry=registry) is True
    assert calls[-1] == "import"
    assert categorize.CALL_TIMEOUT_SECONDS <= 30


def test_the_model_s_answer_is_never_guessed() -> None:
    assert categorize.parse_choice('{"category": "2"}', 3) == 1
    assert categorize.parse_choice('{"category": "none"}', 3) is None
    for bad in ('{"category": "4"}', '{"category": "0"}', '{"category": "Fitness"}', "x", "{}"):
        with pytest.raises(CategorizerError):
            categorize.parse_choice(bad, 3)
    schema = categorize.output_schema(2)
    assert schema["properties"]["category"]["enum"] == ["1", "2", "none"]
    request = CategoryRequest(categories=["A", "B"], title="t", image_jpeg=b"\xff\xd8")
    content = categorize.user_content(request)
    assert content[0]["type"] == "image" and json.loads(
        content[1]["text"].split("\n\nThe image")[0]
    )


def test_a_category_in_use_by_a_source_cannot_be_deleted(
    desk: Desk, shop: Shop, db_session
) -> None:
    made = desk.bring(payload(9_000, seed=8), item={"category_id": shop.fitness})
    desk.work()
    assert source_of(desk, made)["category"]["name"] == "Fitness"
    gone = desk.client.delete(f"{CATEGORIES}/{shop.fitness}")
    assert gone.status_code in (405, 409, 422), gone.text
    row = db_session.scalar(select(StudioAsset).where(StudioAsset.category_id.is_not(None)))
    assert (
        row.category_origin == CategoryOrigin.IMPORT
        and row.category_ai_state != CategoryAiState.PENDING
    )
