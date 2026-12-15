"""Douyin links (R1, first part). Every network answer here is mocked; live checks are reported
separately and never run in the suite."""

# ruff: noqa: RUF001 - real share text uses full-width punctuation

from __future__ import annotations

import threading
import time

import httpx
import pytest

from affilio.core.enums import MembershipRole
from affilio.modules.studio import douyin, router
from affilio.modules.studio import schemas as s
from tests.auth_helpers import create_member, login
from tests.test_reup_lineage import Reup, api, reup_world  # noqa: F401 - fixtures

VIDEO = "7706127554326903360"
OTHER = "7706931678870080803"
SHARE = (
    "7.94 复制打开抖音，看看【小明的作品】好物推荐 # 好物 https://v.douyin.com/iABC123/ 01/12 Mql:/"
)


def redirects(routes: dict[str, tuple[int, str | None]], calls: list[str] | None = None):
    def handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        status, location = routes.get(str(request.url), (404, None))
        headers = {"location": location} if location else {}
        return httpx.Response(status, headers=headers, content=b"x" * 10)

    return douyin.Resolver(
        httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=False),
        is_public=lambda host: True,
    )


NOWHERE = redirects({})


# ------------------------------------------------------------------------------ parsing


def test_links_are_read_out_of_share_text_and_lists() -> None:
    text = f"{SHARE}\nhttps://www.douyin.com/video/{VIDEO}，看看\n  {OTHER}  \nnothing here"
    assert douyin.links_in(text) == [
        "https://v.douyin.com/iABC123/",
        f"https://www.douyin.com/video/{VIDEO}",
        OTHER,
    ]
    assert douyin.links_in("\n".join(f"https://www.douyin.com/video/{VIDEO}" for _ in range(300)))
    assert len(douyin.links_in("\n".join([VIDEO] * 300))) == douyin.MAX_LINKS


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"https://www.douyin.com/video/{VIDEO}", VIDEO),
        (f"https://www.douyin.com/video/{VIDEO}/?previous_page=app", VIDEO),
        (f"http://douyin.com/video/{VIDEO}", VIDEO),
        (f"https://www.iesdouyin.com/share/video/{VIDEO}/?region=CN", VIDEO),
        (f"https://www.douyin.com/user/MS4w?modal_id={VIDEO}", VIDEO),
        (f"https://www.douyin.com/discover?modal_id={VIDEO}", VIDEO),
        (VIDEO, VIDEO),
        (f"https://douyin.com.evil.net/video/{VIDEO}", None),
        (f"https://evildouyin.com/video/{VIDEO}", None),
        (f"https://user:pw@www.douyin.com/video/{VIDEO}", None),
        (f"https://www.douyin.com:8443/video/{VIDEO}", None),
        (f"ftp://www.douyin.com/video/{VIDEO}", None),
        (f"javascript://www.douyin.com/video/{VIDEO}", None),
        ("https://www.douyin.com/video/123", "unsupported"),
        (f"https://www.douyin.com/note/{VIDEO}", "unsupported"),
        ("https://live.douyin.com/123456", "unsupported"),
        ("https://www.douyin.com/user/MS4w", "unsupported"),
        (f"https://www.douyin.com/video/{VIDEO}/../../x", "unsupported"),
    ],
)
def test_video_id_of(url: str, expected: str | None) -> None:
    if expected == "unsupported":
        with pytest.raises(douyin.UnsupportedError):
            douyin.video_id_of(url)
    else:
        assert douyin.video_id_of(url) == expected


def test_batch_states_in_order() -> None:
    resolver = redirects(
        {
            "https://v.douyin.com/iABC123/": (
                302,
                f"https://www.iesdouyin.com/share/video/{VIDEO}/",
            ),
        }
    )
    links = douyin.read_links(
        "\n".join(
            [
                SHARE,
                f"https://www.douyin.com/video/{VIDEO}",  # the same video as the share link
                f"https://www.douyin.com/video/{OTHER}",
                f"https://www.douyin.com/video/{OTHER}",
                "https://example.com/watch",
                f"https://www.douyin.com/note/{OTHER}",
            ]
        ),
        resolver,
    )
    assert [(x.state, x.video_id) for x in links] == [
        ("new", VIDEO),
        ("repeated", VIDEO),
        ("new", OTHER),
        ("repeated", OTHER),
        ("invalid", None),
        ("unsupported", None),
    ]
    assert links[0].url == f"https://www.douyin.com/video/{VIDEO}"
    assert all(bool(x.message) == (x.state != "new") for x in links)


# ---------------------------------------------------------------------------- redirects


def test_share_link_follows_douyin_redirects_only() -> None:
    calls: list[str] = []
    resolver = redirects(
        {
            "https://v.douyin.com/a/": (302, "https://v.douyin.com/b/"),
            "https://v.douyin.com/b/": (301, f"/share/video/{VIDEO}/"),  # relative
            "https://v.douyin.com/share/video/" + VIDEO + "/": (302, None),
        },
        calls,
    )
    with pytest.raises(douyin.UnresolvedError):
        resolver.resolve("https://v.douyin.com/a/")  # relative hop stays on v.douyin.com
    good = redirects(
        {
            "http://v.douyin.com/a/": (302, "https://v.douyin.com/b/"),
            "https://v.douyin.com/b/": (302, f"https://www.iesdouyin.com/share/video/{VIDEO}/"),
        },
        calls := [],
    )
    assert douyin.video_id_of(good.resolve("http://v.douyin.com/a/")) == VIDEO
    # The video page itself is never requested.
    assert calls == ["http://v.douyin.com/a/", "https://v.douyin.com/b/"]


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example.com/steal",
        "https://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/",
        "https://webcast.amemv.com/webcast/reflow/1",  # a live stream
        "file:///etc/passwd",
        "https://www.douyin.com/",  # an expired link lands on the home page
    ],
)
def test_redirects_elsewhere_are_refused(location: str) -> None:
    calls: list[str] = []
    resolver = redirects({"https://v.douyin.com/a/": (302, location)}, calls)
    with pytest.raises(douyin.UnsupportedError):
        resolver.resolve("https://v.douyin.com/a/")
    assert calls == ["https://v.douyin.com/a/"]  # nothing else was contacted


def test_downgrade_loops_private_addresses_and_failures() -> None:
    downgrade = redirects({"https://v.douyin.com/a/": (302, "http://v.douyin.com/b/")})
    with pytest.raises(douyin.UnsupportedError):
        downgrade.resolve("https://v.douyin.com/a/")
    loop = redirects({"https://v.douyin.com/a/": (302, "https://v.douyin.com/a/")})
    with pytest.raises(douyin.UnresolvedError):
        loop.resolve("https://v.douyin.com/a/")
    calls: list[str] = []
    private = redirects(
        {"https://v.douyin.com/a/": (302, f"https://www.douyin.com/video/{VIDEO}")}, calls
    )
    private.is_public = lambda host: False  # DNS answered with a private address
    with pytest.raises(douyin.UnresolvedError):
        private.resolve("https://v.douyin.com/a/")
    assert calls == []  # never contacted

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow", request=request)

    timeout = douyin.Resolver(
        httpx.Client(transport=httpx.MockTransport(broken)), is_public=lambda host: True
    )
    with pytest.raises(douyin.UnresolvedError):
        timeout.resolve("https://v.douyin.com/a/")
    assert [x.state for x in douyin.read_links("https://v.douyin.com/a/", timeout)] == [
        "unresolved"
    ]


def test_dns_check_refuses_private_answers(monkeypatch) -> None:
    def answer(address: str):
        return lambda *a, **k: [(2, 1, 6, "", (address, 443))]

    monkeypatch.setattr(douyin.socket, "getaddrinfo", answer("10.0.0.5"))
    assert not douyin._public("v.douyin.com")
    monkeypatch.setattr(douyin.socket, "getaddrinfo", answer("203.0.113.9"))
    assert not douyin._public("v.douyin.com")  # documentation range is not global
    monkeypatch.setattr(douyin.socket, "getaddrinfo", answer("8.8.8.8"))
    assert douyin._public("v.douyin.com")


def test_share_links_are_resolved_a_few_at_a_time() -> None:
    active, peak, lock = 0, 0, threading.Lock()

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.02)
        with lock:
            active -= 1
        number = request.url.path.strip("/")
        return httpx.Response(
            302, headers={"location": f"https://www.douyin.com/video/77061275543269{number:0>5}"}
        )

    resolver = douyin.Resolver(
        httpx.Client(transport=httpx.MockTransport(handle)), is_public=lambda host: True
    )
    text = "\n".join(f"https://v.douyin.com/{i}/" for i in range(20))
    links = douyin.read_links(text, resolver)
    assert [x.state for x in links] == ["new"] * 20
    assert len({x.video_id for x in links}) == 20
    assert 1 < peak <= douyin.PARALLEL


def test_import_metadata() -> None:
    link = douyin.Link(VIDEO, "new", VIDEO)
    item = douyin.import_item(link, creator_name="小明")
    assert item.model_dump(exclude_none=True) == {
        "manifest": "affilio.reup.manifest/1",
        "source_class": "third_party",
        "source_platform": "douyin",
        "source_url": f"https://www.douyin.com/video/{VIDEO}",
        "source_video_id": VIDEO,
        "creator_name": "小明",
        "category_ai": False,  # R1D: nothing is asked of AI unless the operator says so
        "target_ai": False,  # R1E: nor is a Page chosen by AI unless asked
    }
    with pytest.raises(ValueError):
        douyin.import_item(douyin.Link("x", "invalid"))


# ------------------------------------------------------------------------------- route

API = "/api/v1/studio/reup/douyin/check"


@pytest.mark.database
def test_check_knows_only_its_own_workspace(api, reup_world: Reup, db_session, organization):  # noqa: F811
    api.app.dependency_overrides[router.douyin_resolver] = lambda: NOWHERE
    reup_world.source(source_video_id=VIDEO)  # in the shop
    reup_world.source(source_video_id=OTHER, workspace=reup_world.client)
    body = {
        "workspace_id": str(reup_world.shop.id),
        "text": f"https://www.douyin.com/video/{VIDEO}\nhttps://www.douyin.com/video/{OTHER}",
    }
    response = api.post(API, json=body)
    assert response.status_code == 200, response.text
    assert [(x["state"], x["video_id"]) for x in response.json()] == [
        ("in_library", VIDEO),
        ("new", OTHER),  # the client's copy is not mentioned
    ]
    assert response.json()[1]["url"] == f"https://www.douyin.com/video/{OTHER}"
    # An editor without the client workspace: it does not exist.
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    assert (
        api.post(API, json={**body, "workspace_id": str(reup_world.client.id)}).status_code == 404
    )
    assert api.post(API, json=body).status_code == 200
    login(api, create_member(db_session, organization, role=MembershipRole.VIEWER))
    assert api.post(API, json=body).status_code == 403  # it reaches out to Douyin
    login(api, create_member(db_session, organization, role=MembershipRole.EDITOR))
    assert api.post(API, json={**body, "text": ""}).status_code == 422
    assert api.post(API, json={**body, "text": "x" * 20_001}).status_code == 422


@pytest.mark.database
def test_registered_metadata_is_found_again(reup_world: Reup, db_session) -> None:  # noqa: F811
    """A video imported with the metadata built here is recognised by the next check."""
    item = douyin.import_item(douyin.Link(VIDEO, "new", VIDEO))
    reup_world.source(
        "third_party",
        source_video_id=item.source_video_id,
        source_url=item.source_url,
    )
    assert douyin.known_ids(db_session, reup_world.shop.id, [VIDEO, OTHER]) == {VIDEO}
    assert douyin.known_ids(db_session, reup_world.client.id, [VIDEO]) == set()
    assert s.DouyinLink(text="x", state="new", video_id=None, url=None, message=None)
