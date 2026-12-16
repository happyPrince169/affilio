"""A Page says how many products its posts carry, and of which product categories (owner,
2026-12-16). Autopilot fills them; a person looks before such a post goes out."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core import llm
from affilio.core.config import get_settings
from affilio.core.enums import CategoryAiState, CategoryOrigin, MembershipRole
from affilio.db.session import get_session_factory
from affilio.modules.products import categories
from affilio.modules.products.models import Product
from affilio.modules.publishing.models import PublicationJob
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import DAY, all_jobs, autopilot_client, pages_with_autopilot
from tests.autopilot_helpers import make_product as _product
from tests.autopilot_helpers import make_video as _video
from tests.autopilot_helpers import plan as _plan
from tests.engine_helpers import ALPHA
from tests.test_facets import cat, enable_facets

pytestmark = pytest.mark.database


@pytest.fixture
def api(monkeypatch, media_dirs, organization, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(monkeypatch, media_dirs, organization, db_session)


def _tree(api: TestClient) -> dict[str, dict]:
    root = enable_facets(api)["product_category"]["id"]
    pets = cat(api, "Thú cưng", root)
    return {
        "pets": pets,
        "pet_food": cat(api, "Đồ ăn thú cưng", pets["id"]),
        "kitchen": cat(api, "Nhà bếp", root),
    }


def _file(api: TestClient, products: list[dict], category: dict | None) -> None:
    response = api.post(
        "/api/v1/products/categories/assign",
        json={"ids": [p["id"] for p in products], "category_id": category and category["id"]},
    )
    assert response.status_code == 200, response.text


def _page(api: TestClient, page: dict, **settings) -> dict:
    response = api.patch(f"/api/v1/accounts/{page['id']}", json=settings)
    assert response.status_code == 200, response.text
    return response.json()


def _names(job: PublicationJob) -> list[str]:
    return [pl.affiliate_link.product.name for pl in sorted(job.links, key=lambda pl: pl.position)]


# ------------------------------------------------------------------ a product's category


def test_products_are_filed_by_a_person_several_at_once(api, db_session) -> None:
    tree = _tree(api)
    a, b = _product(api, "Hạt cho mèo"), _product(api, "Chảo chống dính")
    assert a["category_id"] is None and a["category_name"] is None
    _file(api, [a, b], tree["pets"])
    shown = api.get(f"/api/v1/products/{a['id']}").json()
    assert (shown["category_id"], shown["category_name"]) == (tree["pets"]["id"], "Thú cưng")
    assert shown["category_origin"] == "operator"
    listed = {p["name"]: p["category_name"] for p in api.get("/api/v1/products").json()["items"]}
    assert listed == {"Hạt cho mèo": "Thú cưng", "Chảo chống dính": "Thú cưng"}
    # The list can be narrowed to one category, or to the products that have none.
    c = _product(api, "Chưa xếp")
    names = lambda **params: [  # noqa: E731
        p["name"] for p in api.get("/api/v1/products", params=params).json()["items"]
    ]
    assert names(category_id="none") == ["Chưa xếp"]
    assert sorted(names(category_id=tree["pets"]["id"])) == ["Chảo chống dính", "Hạt cho mèo"]
    assert names(category_id=tree["kitchen"]["id"]) == []
    assert api.get("/api/v1/products", params={"category_id": "x"}).status_code == 422
    api.post("/api/v1/autopilot/products/remove", json={"ids": [c["id"]]})
    # Out again, and a category that is not a product category is refused.
    _file(api, [b], None)
    assert api.get(f"/api/v1/products/{b['id']}").json()["category_id"] is None
    owner = cat(api, "Hang", enable_facets(api)["production_owner"]["id"])
    refused = api.post(
        "/api/v1/products/categories/assign", json={"ids": [a["id"]], "category_id": owner["id"]}
    )
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "invalid_product_category"


class Picks:
    def __init__(self, answer) -> None:
        self.answer, self.seen = answer, []

    def choose(self, request):
        self.seen.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_ai_files_the_products_without_a_category_and_never_over_a_person(
    api, db_session, monkeypatch
) -> None:
    tree = _tree(api)
    cat_food, pan, mine = (
        _product(api, "Hạt cho mèo", seller_name="Pet Shop"),
        _product(api, "Chảo chống dính"),
        _product(api, "Đã có loại"),
    )
    _file(api, [mine], tree["kitchen"])
    ask = "/api/v1/products/categories/ask-ai"
    # Without a key nothing is asked, and it says so.
    assert api.post(ask, json={}).json() == {"changed": 0, "ai_available": False}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    get_settings.cache_clear()
    assert api.post(ask, json={}).json() == {"changed": 2, "ai_available": True}
    assert api.get(f"/api/v1/products/{pan['id']}").json()["category_ai_state"] == "pending"

    factory, settings = get_session_factory(), get_settings()
    picks = Picks(1)  # the second of the list, by path: "Thú cưng"
    assert categories.run_next(factory, settings, categorizer=picks)
    assert picks.seen[0].categories == ["Nhà bếp", "Thú cưng", "Thú cưng / Đồ ăn thú cưng"]
    # A person files the other one while it waits: AI's answer for it is not used.
    waiting = next(p for p in (cat_food, pan) if p["name"] != picks.seen[0].name)
    done = next(p for p in (cat_food, pan) if p["name"] == picks.seen[0].name)
    _file(api, [waiting], tree["kitchen"])
    assert not categories.run_next(factory, settings, categorizer=Picks(0))
    db_session.expire_all()
    rows = {p.name: p for p in db_session.scalars(select(Product))}
    assert rows[done["name"]].category_id is not None
    assert rows[done["name"]].category_origin == CategoryOrigin.AI
    assert rows[waiting["name"]].category_origin == CategoryOrigin.OPERATOR
    assert rows["Đã có loại"].category_origin == CategoryOrigin.OPERATOR
    assert all(p.category_ai_state is None for p in rows.values())

    # "none" leaves the product unfiled; a failure is shown as failed.
    _file(api, [done], None)
    api.post(ask, json={"ids": [done["id"]]})
    assert categories.run_next(factory, settings, categorizer=Picks(None))
    db_session.expire_all()
    assert db_session.get(Product, done["id"]).category_id is None
    api.post(ask, json={"ids": [done["id"]]})
    assert categories.run_next(
        factory, settings, categorizer=Picks(categories.CategorizerError("no answer"))
    )
    db_session.expire_all()
    assert db_session.get(Product, done["id"]).category_ai_state == CategoryAiState.FAILED


def test_products_nobody_looked_at_are_filed_without_being_asked(api, db_session) -> None:
    factory, settings = get_session_factory(), get_settings()
    new = _product(api, "Hạt cho mèo")
    # No product categories yet: nothing to choose from, so nothing happens.
    assert not categories.run_next(factory, settings, categorizer=Picks(0))
    tree = _tree(api)
    mine, cleared = _product(api, "Tôi đã xếp"), _product(api, "Tôi để trống")
    _file(api, [mine], tree["kitchen"])
    _file(api, [cleared], None)  # a person said "no category": AI leaves it alone
    odd = _product(api, "Không hợp loại nào")

    picks = Picks(1)
    assert categories.run_next(factory, settings, categorizer=picks)
    assert picks.seen[0].name == "Hạt cho mèo"  # the oldest first
    none = Picks(None)
    assert categories.run_next(factory, settings, categorizer=none)
    assert none.seen[0].name == "Không hợp loại nào"
    # Each is looked at once: nothing is left, and "no fit" is not asked again and again.
    assert not categories.run_next(factory, settings, categorizer=Picks(0))
    db_session.expire_all()
    rows = {p.name: p for p in db_session.scalars(select(Product))}
    assert rows["Hạt cho mèo"].category_id is not None
    assert rows["Hạt cho mèo"].category_origin == CategoryOrigin.AI
    assert rows["Không hợp loại nào"].category_id is None
    assert rows["Tôi để trống"].category_id is None
    assert rows["Tôi để trống"].category_origin == CategoryOrigin.OPERATOR
    # The button asks again for what AI left unfiled, not for what a person left empty.
    get_settings.cache_clear()
    del new, odd


def test_without_ai_nothing_is_taken_by_itself(api, db_session) -> None:
    _tree(api)
    _product(api, "Chờ")
    assert not categories.run_next(get_session_factory(), get_settings())


def test_ai_adds_a_category_when_none_fits_and_reuses_it(api, db_session) -> None:
    factory, settings = get_session_factory(), get_settings()
    tree = _tree(api)
    _product(api, "Cốt mía sả gừng")
    _product(api, "Trà atiso túi lọc")
    picks = Picks("Thực phẩm  &  Đồ uống")
    assert categories.run_next(factory, settings, categorizer=picks)
    assert picks.seen[0].may_add is True
    # The second product is shown the list with the new category in it; a name that only
    # differs in case or spacing is the same category, not another one.
    again = Picks("thực phẩm & đồ uống")
    assert categories.run_next(factory, settings, categorizer=again)
    assert "Thực phẩm & Đồ uống" in again.seen[0].categories
    db_session.expire_all()
    rows = list(db_session.scalars(select(Product)))
    assert len({p.category_id for p in rows}) == 1 and rows[0].category_id is not None
    assert all(p.category_origin == CategoryOrigin.AI for p in rows)
    names = [c["name"] for c in api.get("/api/v1/content-categories").json()]
    assert names.count("Thực phẩm & Đồ uống") == 1
    del tree


def test_ai_does_not_add_when_switched_off_or_the_list_is_long(
    api, db_session, monkeypatch
) -> None:
    _tree(api)
    _product(api, "Cốt mía sả gừng")
    monkeypatch.setenv("PRODUCT_CATEGORIES_AI_ADDS", "false")
    get_settings.cache_clear()
    picks = Picks("Tự thêm")
    assert categories.run_next(get_session_factory(), get_settings(), categorizer=picks)
    assert picks.seen[0].may_add is False
    db_session.expire_all()
    [row] = db_session.scalars(select(Product))
    assert row.category_id is None and row.category_ai_state == CategoryAiState.FAILED
    assert "Tự thêm" not in [c["name"] for c in api.get("/api/v1/content-categories").json()]
    get_settings.cache_clear()


def test_a_person_adds_a_category_from_the_product_list(api, db_session, organization) -> None:
    enable_facets(api)
    made = api.post("/api/v1/products/categories/add", json={"name": " Thú  cưng "})
    assert made.status_code == 200, made.text
    assert made.json()["name"] == "Thú cưng" and made.json()["created"] is True
    same = api.post("/api/v1/products/categories/add", json={"name": "thú cưng"}).json()
    assert same["id"] == made.json()["id"] and same["created"] is False
    product = _product(api, "Hạt cho mèo")
    _file(api, [product], made.json())
    assert api.get(f"/api/v1/products/{product['id']}").json()["category_name"] == "Thú cưng"
    sign_in(api, db_session, organization, role=MembershipRole.EDITOR)
    assert api.post("/api/v1/products/categories/add", json={"name": "Khác"}).status_code == 403


def test_the_answer_for_a_new_category_needs_a_usable_name() -> None:
    assert categories.parse_answer('{"category": "new", "new_name": " Nhà  bếp "}', 2, True) == (
        "Nhà bếp"
    )
    assert categories.parse_answer('{"category": "1", "new_name": ""}', 2, True) == 0
    assert categories.parse_answer('{"category": "none", "new_name": ""}', 2, True) is None
    for text, may in (
        ('{"category": "new", "new_name": ""}', True),
        ('{"category": "new", "new_name": "Nhà bếp"}', False),
    ):
        with pytest.raises(categories.CategorizerError):
            categories.parse_answer(text, 2, may)


class FakeLlm:
    def __init__(self, refuse_pictures: bool) -> None:
        self.refuse_pictures, self.asked = refuse_pictures, []

    def ask(self, model, request):
        self.asked.append(request.content)
        if self.refuse_pictures and isinstance(request.content, list):
            raise llm.LlmError("failed", "BadRequestError: could not fetch image", retry=False)
        return llm.LlmAnswer('{"category": "1"}', 10, 2, "anthropic", model)


@pytest.mark.parametrize("refuse_pictures", [False, True])
def test_ai_sees_the_product_s_picture_and_does_without_it_when_it_cannot_be_read(
    monkeypatch, refuse_pictures
) -> None:
    fake = FakeLlm(refuse_pictures)
    monkeypatch.setattr(llm, "client_for", lambda *a, **k: fake)
    choice = llm.Choice("anthropic", "some-model", 1.0, 5.0)
    categorizer = categories.ClaudeCategorizer(None, choice)
    url = "https://cf.shopee.vn/file/abc"
    request = categories.CategoryRequest(["Thú cưng"], "Hạt cho mèo", image_url=url)
    assert categorizer.choose(request) == 0
    assert fake.asked[0][0] == {"type": "image", "source": {"type": "url", "url": url}}
    assert categorizer.used_picture is not refuse_pictures
    assert len(fake.asked) == (2 if refuse_pictures else 1)
    if refuse_pictures:
        assert isinstance(fake.asked[1], str)  # asked again from the words alone
    # No picture, or a model that reads none: words only.
    fake.asked.clear()
    categorizer.choose(categories.CategoryRequest(["Thú cưng"], "Hạt cho mèo"))
    assert isinstance(fake.asked[0], str)
    assert categories.first_picture(["http://x/a.jpg", "https://x/b.jpg"]) == "https://x/b.jpg"
    assert categories.first_picture([]) is None


def test_the_model_s_answer_is_never_guessed() -> None:
    assert categories.parse_choice('{"category": "2"}', 3) == 1
    assert categories.parse_choice('{"category": "none"}', 3) is None
    for bad in ('{"category": "4"}', '{"category": "Thú cưng"}', "2", "{}"):
        with pytest.raises(categories.CategorizerError):
            categories.parse_choice(bad, 3)


# ------------------------------------------------------------------ the Page's settings


def test_a_page_keeps_how_many_products_and_which_categories(api, db_session, organization) -> None:
    tree = _tree(api)
    page = pages_with_autopilot(api)[ALPHA]
    assert (page["products_per_post"], page["product_category_ids"]) == (0, [])
    saved = _page(api, page, products_per_post=3, product_category_ids=[tree["pets"]["id"]])
    assert saved["products_per_post"] == 3
    assert saved["product_category_ids"] == [tree["pets"]["id"]]
    # Left out: unchanged. An empty list: any category again.
    assert _page(api, page, daily_post_limit=4)["product_category_ids"] == [tree["pets"]["id"]]
    assert _page(api, page, product_category_ids=[])["product_category_ids"] == []
    assert (
        api.patch(f"/api/v1/accounts/{page['id']}", json={"products_per_post": 6}).status_code
        == 422
    )
    owner = cat(api, "Hang", enable_facets(api)["production_owner"]["id"])
    refused = api.patch(
        f"/api/v1/accounts/{page['id']}", json={"product_category_ids": [owner["id"]]}
    )
    assert refused.status_code == 422, refused.text


# ------------------------------------------------------------------ what Autopilot plans


def test_with_nothing_set_a_post_carries_only_the_video_s_own_products(
    api, db_session, organization, media_dirs
) -> None:
    pages_with_autopilot(api)
    _product(api, "Không gắn video nào")
    _video(db_session, organization, media_dirs, None, api)
    _plan(api)
    [job] = all_jobs(db_session)
    assert job.links == [] and job.products_chosen_by is None


def test_autopilot_fills_a_post_from_the_page_s_categories_and_it_waits_for_a_person(
    api, db_session, organization, media_dirs
) -> None:
    tree = _tree(api)
    page = pages_with_autopilot(api)[ALPHA]
    food, toy, pan, loose = (
        _product(api, "Hạt cho mèo"),
        _product(api, "Cần câu mèo"),
        _product(api, "Chảo chống dính"),
        _product(api, "Chưa có loại"),
    )
    paused = _product(api, "Đang tạm dừng")
    no_link = _product(api, "Không có link", affiliate_url=None)
    _file(api, [food], tree["pet_food"])  # below "Thú cưng": covered by it
    _file(api, [toy, paused, no_link], tree["pets"])
    _file(api, [pan], tree["kitchen"])
    for status in ("shortlisted", "testing", "paused"):
        api.post(f"/api/v1/products/{paused['id']}/status", json={"status": status})
    # A fully automatic Page: the post still waits, because Autopilot chose its products.
    _page(
        api,
        page,
        auto_approve=True,
        products_per_post=3,
        product_category_ids=[tree["pets"]["id"]],
    )
    video = _video(db_session, organization, media_dirs, None, api)
    planned = _plan(api)["planned"]
    assert [p["auto_approved"] for p in planned] == [False]
    [job] = all_jobs(db_session)
    assert sorted(_names(job)) == ["Cần câu mèo", "Hạt cho mèo"]  # only two fit: no padding
    assert job.products_chosen_by.value == "autopilot"
    assert job.status.value == "ready_for_review"
    assert job.title == video.title  # the caption stays the video's, not a product's

    board = api.get("/api/v1/autopilot/today", params={"day": DAY.isoformat()}).json()
    [card] = [c for c in board["cards"] if c["publication"]["id"] == str(job.id)]
    assert card["products_chosen_by"] == "autopilot" and len(card["links"]) == 2
    # A person changes the products and approves: the choice is theirs now.
    edited = api.post(
        f"/api/v1/autopilot/today/{job.id}/edit",
        json={
            "version": card["publication"]["version"],
            "product_ids": [pan["id"]],
            "approve": True,
        },
    )
    assert edited.status_code == 200, edited.text
    [job] = all_jobs(db_session)
    assert _names(job) == ["Chảo chống dính"] and job.products_chosen_by.value == "human"
    assert job.status.value == "scheduled"
    del loose


def test_the_video_s_own_products_come_first_and_the_least_shown_fill_the_rest(
    api, db_session, organization, media_dirs
) -> None:
    page = pages_with_autopilot(api)[ALPHA]
    own = _product(api, "Của video")
    a, b, c = _product(api, "A"), _product(api, "B"), _product(api, "C")
    _page(api, page, products_per_post=2, daily_post_limit=3)  # no category named: any product
    first = _video(db_session, organization, media_dirs, own, api)
    for _ in range(2):
        _video(db_session, organization, media_dirs, None, api)
    _plan(api)
    jobs = {job.media_asset_id: job for job in all_jobs(db_session)}
    assert len(jobs) == 3
    assert _names(jobs[first.id])[0] == "Của video" and len(_names(jobs[first.id])) == 2
    used = [name for job in jobs.values() for name in _names(job)]
    assert len(used) == 6
    # Six places, four products: nobody is shown three times while another is shown once.
    counts = {name: used.count(name) for name in ("Của video", "A", "B", "C")}
    assert max(counts.values()) - min(counts.values()) <= 1, counts
    assert all(len(set(_names(job))) == 2 for job in jobs.values())
    assert all(job.products_chosen_by.value == "autopilot" for job in jobs.values())
    del a, b, c


def test_only_an_editor_files_products(api, db_session, organization) -> None:
    product = _product(api, "Giữ nguyên")
    sign_in(api, db_session, organization, role=MembershipRole.VIEWER)
    response = api.post(
        "/api/v1/products/categories/assign", json={"ids": [product["id"]], "category_id": None}
    )
    assert response.status_code == 403
    assert api.post("/api/v1/products/categories/ask-ai", json={}).status_code == 403
