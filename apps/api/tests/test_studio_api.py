"""Studio over HTTP: workspace isolation, rights, and what must not change elsewhere."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MembershipRole, ScanJobStatus, ScanTrigger
from affilio.db.session import dispose_engine
from affilio.modules.identity.models import AuditEvent
from affilio.modules.media.models import MediaAsset, MediaFileVariant, MediaRoot
from affilio.modules.media.scanner import MediaScanner
from affilio.modules.media.service import enqueue_scan
from affilio.worker.studio import StudioWorker
from tests.auth_helpers import create_member, login
from tests.media_helpers import FakeProber, requires_ffmpeg
from tests.studio_helpers import StudioEnv, cut_video, make_env

pytestmark = [pytest.mark.database, requires_ffmpeg]
API = "/api/v1/studio"


class Api:
    """One signed-in person."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def call(self, method: str, path: str, expect: int = 200, **kw):
        response = self.client.request(method, API + path, **kw)
        assert response.status_code == expect, f"{method} {path}: {response.text}"
        return response.json() if response.content and expect < 300 else response

    def get(self, path: str, expect: int = 200, **params):
        return self.call("GET", path, expect, params=params)

    def post(self, path: str, body: dict, expect: int = 201):
        return self.call("POST", path, expect, json=body)

    def patch(self, path: str, body: dict, expect: int = 200):
        return self.call("PATCH", path, expect, json=body)


@pytest.fixture
def env(media_dirs, monkeypatch: pytest.MonkeyPatch) -> StudioEnv:
    env = make_env(media_dirs)
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(env.studio))
    get_settings.cache_clear()
    return env


@pytest.fixture
def sign(env, organization, schema, db_session, monkeypatch) -> Iterator:
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    get_settings.cache_clear()
    app = create_app()
    clients: list[TestClient] = []

    def _sign(role: MembershipRole, org=organization) -> Api:
        user = create_member(db_session, org, role=role)
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        login(client, user)
        api = Api(client)
        api.user_id = str(user.id)
        return api

    yield _sign
    for client in clients:
        client.__exit__(None, None, None)
    dispose_engine()
    get_settings.cache_clear()


@pytest.fixture
def factory(schema) -> sessionmaker:
    return sessionmaker(bind=schema, autoflush=False, expire_on_commit=False)


def _drain(env: StudioEnv, factory) -> None:
    worker = StudioWorker(
        env.settings, registry=env.registry, session_factory=factory, worker_id="t"
    )
    while worker.run_once():
        pass


class World:
    """A shop and one client, each with a processed clip."""

    def __init__(self, admin: Api, env: StudioEnv, factory) -> None:
        self.shop = admin.post("/workspaces", {"name": "Shop", "type": "internal"})["id"]
        self.client = admin.post(
            "/workspaces", {"name": "Client", "type": "client", "source_prefix": "clients/acme"}
        )["id"]
        cut_video(env.dirs.originals / "own.mp4")
        cut_video(env.dirs.originals / "clients" / "acme" / "secret_take.mp4")
        self.assets: dict[str, dict] = {}
        self.projects: dict[str, str] = {}
        self.shoots: dict[str, str] = {}
        for key, workspace, path in (
            ("shop", self.shop, "own.mp4"),
            ("client", self.client, "clients/acme/secret_take.mp4"),
        ):
            project = admin.post(
                "/projects",
                {"workspace_id": workspace, "name": f"{key} film", "production_mode": "dialogue"},
            )["id"]
            self.projects[key] = project
            self.shoots[key] = admin.post("/shoots", {"project_id": project, "name": "Day"})["id"]
            [result] = admin.post(
                "/assets/enrol",
                {
                    "workspace_id": workspace,
                    "project_id": project,
                    "relative_paths": [path],
                    "slate_not_required": True,
                },
                expect=200,
            )
            assert result["ok"], result
            self.assets[key] = result
        _drain(env, factory)
        for key, result in self.assets.items():
            self.assets[key] = admin.get(f"/assets/{result['asset_id']}")
            assert self.assets[key]["processing_status"] == "ready", self.assets[key]


@pytest.fixture
def admin(sign) -> Api:
    return sign(MembershipRole.ADMIN)


@pytest.fixture
def world(admin, env, factory) -> World:
    return World(admin, env, factory)


def test_dialogue_project_needs_no_look_or_sku(world: World, admin: Api) -> None:
    asset = world.assets["client"]
    take = admin.post(
        "/takes", {"studio_asset_id": asset["id"], "shoot_id": world.shoots["client"]}
    )
    assert take["look_id"] is None and take["take_order"] == 1


def test_staff_without_a_grant_cannot_see_a_client_workspace_anywhere(
    world: World, sign, admin: Api
) -> None:
    editor = sign(MembershipRole.EDITOR)
    secret = world.assets["client"]
    assert [w["id"] for w in editor.get("/workspaces")] == [world.shop]
    for path in ("/projects", "/shoots", "/assets", "/shots", "/takes", "/rights", "/baselines"):
        editor.get(path, 404, workspace_id=world.client)
    editor.get("/footage", 404, workspace_id=world.client)
    for path in (
        f"/assets/{secret['id']}",
        f"/assets/{secret['id']}/preview",
        f"/assets/{secret['id']}/thumbnail",
        f"/shoots/{world.shoots['client']}/slate.svg",
    ):
        editor.get(path, 404)
    shot = admin.get("/shots", workspace_id=world.client)["items"][0]
    take = admin.post(
        "/takes", {"studio_asset_id": secret["id"], "shoot_id": world.shoots["client"]}
    )
    look = admin.post("/looks", {"shoot_id": world.shoots["client"], "name": "L"})
    for method, path, body in (
        ("PATCH", f"/projects/{world.projects['client']}", {"name": "x"}),
        ("PATCH", f"/shoots/{world.shoots['client']}", {"name": "x"}),
        ("PATCH", f"/looks/{look['id']}", {"name": "x"}),
        ("PATCH", f"/assets/{secret['id']}", {"notes": "x"}),
        ("POST", f"/assets/{secret['id']}/retry", None),
        ("POST", f"/assets/{secret['id']}/identify", {"mode": "not_required"}),
        ("PATCH", f"/takes/{take['id']}", {"notes": "x"}),
        ("DELETE", f"/takes/{take['id']}", None),
        ("PATCH", f"/shots/{shot['id']}", {"version": 1, "label": "x"}),
        ("POST", f"/shots/{shot['id']}/split", {"version": 1, "at_frame": 5}),
        ("DELETE", f"/shots/{shot['id']}?version=1", None),
        ("POST", "/shoots", {"project_id": world.projects["client"], "name": "x"}),
        ("POST", "/looks", {"shoot_id": world.shoots["client"], "name": "x"}),
        ("POST", "/shots", {"studio_asset_id": secret["id"], "in_frame": 0, "out_frame": 5}),
        (
            "POST",
            "/reuse/check",
            {
                "project_id": world.projects["shop"],
                "media_asset_id": secret["media_asset_id"],
                "usage": "any",
            },
        ),
    ):
        editor.call(method, path, 404, **({"json": body} if body is not None else {}))
    # Naming the client's file by id or by path is the same as naming one that does not exist.
    results = editor.post(
        "/assets/enrol",
        {
            "workspace_id": world.shop,
            "asset_ids": [secret["media_asset_id"], str(uuid.uuid4())],
            "relative_paths": ["clients/acme/secret_take.mp4"],
        },
        expect=200,
    )
    assert [r["ok"] for r in results] == [False, False, False]
    assert results[0]["error"] == results[1]["error"] == "Media asset not found"
    # A search in the shop never reaches it either.
    assert editor.get("/shots", workspace_id=world.shop, q="secret")["total"] == 0

    admin.call(
        "PUT",
        f"/workspaces/{world.client}/members",
        json={"user_ids": [editor.user_id]},
    )
    assert editor.get(f"/assets/{secret['id']}")["id"] == secret["id"]
    admin.call("PUT", f"/workspaces/{world.client}/members", json={"user_ids": []})
    editor.get(f"/assets/{secret['id']}", 404)


def test_client_footage_never_appears_in_the_ordinary_library(
    world: World, sign, admin: Api, env, db_session, organization
) -> None:
    """Not even for admins, and not between a scan and the enrolment."""
    cut_video(env.dirs.originals / "clients" / "acme" / "new_take.mp4")
    cut_video(env.dirs.originals / "new_own.mp4")
    job = enqueue_scan(db_session, organization.id, env.registry, trigger=ScanTrigger.CLI)
    MediaScanner(db_session, env.registry, env.settings, prober=FakeProber()).run(job)
    job.status = ScanJobStatus.SUCCEEDED
    db_session.commit()
    secret = world.assets["client"]["media_asset_id"]
    fresh = db_session.scalar(
        select(MediaAsset).where(
            MediaAsset.organization_id == organization.id, MediaAsset.title == "new take"
        )
    )
    assert str(fresh.workspace_id) == world.client
    for api in (admin, sign(MembershipRole.OWNER)):
        library = api.client.get("/api/v1/media/assets", params={"page_size": 100}).json()
        titles = {a["title"] for a in library["items"]}
        assert titles == {"own", "new own"}
        assert api.client.get("/api/v1/media/stats").json()["total"] == 2
        for asset_id in (secret, str(fresh.id)):
            for suffix in ("", "/stream", "/thumbnail"):
                response = api.client.get(f"/api/v1/media/assets/{asset_id}{suffix}")
                assert response.status_code == 404
    # It cannot be linked to a product or a production job, so it cannot be published.
    product = admin.client.post("/api/v1/products", json={"name": "Dress"}).json()
    linked = admin.client.post(
        f"/api/v1/products/{product['id']}/media", json={"media_asset_id": secret}
    )
    assert linked.status_code == 404
    own = admin.client.post(
        f"/api/v1/products/{product['id']}/media",
        json={"media_asset_id": world.assets["shop"]["media_asset_id"]},
    )
    assert own.status_code in (200, 201)  # internal Studio footage still works everywhere


def test_rows_of_different_workspaces_cannot_be_joined(world: World, admin: Api) -> None:
    """An admin may enter both workspaces; their content still never mixes."""
    own, secret = world.assets["shop"], world.assets["client"]
    result = admin.post(
        "/assets/enrol",
        {"workspace_id": world.shop, "asset_ids": [secret["media_asset_id"]]},
        expect=200,
    )[0]
    assert not result["ok"] and "another workspace" in result["error"]
    admin.post(
        "/assets/enrol",
        {
            "workspace_id": world.shop,
            "project_id": world.projects["client"],
            "asset_ids": [own["media_asset_id"]],
        },
        expect=422,
    )
    admin.patch(f"/assets/{own['id']}", {"project_id": world.projects["client"]}, 422)
    admin.patch(f"/assets/{own['id']}", {"shoot_id": world.shoots["client"]}, 422)
    admin.post(
        "/takes", {"studio_asset_id": own["id"], "shoot_id": world.shoots["client"]}, expect=422
    )
    admin.post(
        f"/assets/{own['id']}/identify",
        {"mode": "manual", "shoot_id": world.shoots["client"]},
        expect=422,
    )
    look = admin.post("/looks", {"shoot_id": world.shoots["client"], "name": "L"})
    shot = admin.get("/shots", workspace_id=world.shop)["items"][0]
    admin.patch(f"/shots/{shot['id']}", {"version": 1, "look_id": look["id"]}, 422)
    other = admin.get("/shots", workspace_id=world.client)["items"][0]
    admin.post(
        f"/shots/{shot['id']}/merge",
        {"version": 1, "with_id": other["id"], "with_version": 1},
        expect=422,
    )
    admin.get(f"/shoots/{world.shoots['shop']}/slate.svg", 422, look_id=look["id"])
    baseline = {
        "workspace_id": world.shop, "project_id": world.projects["client"], "title": "v",
        "video_type": "montage", "manual_editing_minutes": 1, "final_duration_seconds": 1,
        "source_clip_count": 1, "revisions": 0, "recorded_on": "2026-12-01",
    }  # fmt: skip
    admin.post("/baselines", baseline, expect=422)


def test_reuse_across_workspaces_needs_valid_rights(
    world: World, sign, admin: Api, db_session
) -> None:
    editor = sign(MembershipRole.EDITOR)
    secret = world.assets["client"]
    request = {
        "project_id": world.projects["shop"],
        "media_asset_id": secret["media_asset_id"],
        "usage": "organic_social",
    }

    def refused(reason: str) -> None:
        decision = admin.post("/reuse/check", request, expect=200)
        assert not decision["allowed"] and reason in decision["reason"]
        assert admin.post("/reuse", request, expect=403).json()["error"]["code"] == (
            "studio_reuse_denied"
        )
        assert admin.get("/shots", workspace_id=world.shop, q="secret")["total"] == 0
        editor.get(f"/assets/{secret['id']}/preview", 404)

    refused("No rights")
    rights = admin.post(
        "/rights",
        {
            "workspace_id": world.client,
            "media_asset_id": secret["media_asset_id"],
            "subject_type": "footage",
            "subject_label": "Whole clip",
            "usage_scope": ["website"],
        },
    )
    path = f"/rights/{rights['id']}"
    refused("do not name this workspace")
    admin.patch(path, {"allowed_workspace_ids": [world.shop]})
    refused("do not cover")
    now = datetime.now(UTC)
    admin.patch(
        path,
        {
            "usage_scope": ["website", "organic_social"],
            "expires_at": (now - timedelta(days=1)).isoformat(),
        },
    )
    refused("expired")
    admin.patch(path, {"expires_at": None, "starts_at": (now + timedelta(days=1)).isoformat()})
    refused("not started")
    admin.patch(path, {"starts_at": None})

    admin.post("/reuse", request)
    shots = editor.get("/shots", workspace_id=world.shop, q="secret")
    assert shots["total"] == 3 and all(x["reused"] for x in shots["items"])
    lent = editor.get(f"/assets/{secret['id']}")
    assert lent["reused"] and lent["project_id"] is None and lent["notes"] is None
    assert editor.client.get(f"{API}/assets/{secret['id']}/preview").status_code == 200
    # Lent means viewable: nothing about it can be changed from the borrowing side.
    editor.patch(f"/assets/{secret['id']}", {"notes": "x"}, 404)
    editor.patch(f"/shots/{shots['items'][0]['id']}", {"version": 1, "label": "x"}, 404)
    library = editor.client.get(f"/api/v1/media/assets/{secret['media_asset_id']}")
    assert library.status_code == 404

    # Rights are checked on every read: revoking them takes effect at once.
    admin.patch(path, {"revoked": True})
    refused("revoked")
    editor.get(f"/assets/{secret['id']}", 404)
    assert db_session.scalar(select(AuditEvent).where(AuditEvent.action == "studio.asset_reused"))


def test_roles(world: World, sign) -> None:
    viewer, editor = sign(MembershipRole.VIEWER), sign(MembershipRole.EDITOR)
    assert viewer.get("/shots", workspace_id=world.shop)["total"] == 3
    viewer.post(
        "/projects",
        {"workspace_id": world.shop, "name": "x", "production_mode": "montage"},
        expect=403,
    )
    viewer.post(
        "/assets/enrol", {"workspace_id": world.shop, "relative_paths": ["own.mp4"]}, expect=403
    )
    editor.post("/workspaces", {"name": "x", "type": "internal"}, expect=403)
    editor.patch(f"/workspaces/{world.shop}", {"name": "x"}, 403)
    editor.post(
        "/rights",
        {"workspace_id": world.shop, "subject_type": "music", "subject_label": "x"},
        expect=403,
    )


def test_editor_cannot_move_shop_footage_into_a_client_workspace(
    world: World, sign, admin: Api, env
) -> None:
    editor = sign(MembershipRole.EDITOR)
    admin.call("PUT", f"/workspaces/{world.client}/members", json={"user_ids": [editor.user_id]})
    cut_video(env.dirs.originals / "free.mp4")
    body = {"workspace_id": world.client, "relative_paths": ["free.mp4"]}
    [refused] = editor.post("/assets/enrol", body, expect=200)
    assert not refused["ok"] and "admins" in refused["error"]
    [done] = admin.post("/assets/enrol", body, expect=200)
    assert done["ok"]


def test_other_organizations_see_nothing(world: World, sign, db_session) -> None:
    from tests.media_helpers import create_organization

    other = create_organization(db_session)
    db_session.commit()
    stranger = sign(MembershipRole.OWNER, other)
    assert stranger.get("/workspaces") == []
    stranger.get("/shots", 404, workspace_id=world.shop)
    stranger.get(f"/assets/{world.assets['shop']['id']}", 404)
    stranger.get(f"/assets/{world.assets['shop']['id']}/preview", 404)
    [result] = stranger.post("/workspaces", {"name": "Mine", "type": "internal"}) and stranger.post(
        "/assets/enrol",
        {
            "workspace_id": stranger.get("/workspaces")[0]["id"],
            "asset_ids": [world.assets["shop"]["media_asset_id"]],
        },
        expect=200,
    )
    assert not result["ok"]
    db_session.delete(other)
    db_session.commit()


def test_workspace_folders_and_brand_kit(world: World, admin: Api) -> None:
    for prefix in ("clients", "clients/acme", "clients/acme/sub", "/clients/acme/"):
        admin.post(
            "/workspaces",
            {"name": f"n{prefix}", "type": "client", "source_prefix": prefix},
            expect=409,
        )
    for bad in ("../x", "a/../b"):
        admin.post("/workspaces", {"name": "x", "type": "client", "source_prefix": bad}, expect=422)
    admin.post("/workspaces", {"name": "no folder", "type": "client"}, expect=422)
    kit = {
        "logo_reference": "brand/logo.svg",
        "fonts": [{"name": "Inter", "reference": "brand/inter.ttf", "license_note": "OFL"}],
        "colors": [{"name": "main", "hex": "#AA3300"}],
        "caption_style": {"font": "Inter", "size": 48, "color": "#FFFFFF", "position": "bottom"},
    }
    saved = admin.patch(f"/workspaces/{world.client}", {"brand_kit": kit})["brand_kit"]
    assert saved["colors"] == kit["colors"] and saved["fonts"] == kit["fonts"]
    admin.patch(f"/workspaces/{world.client}", {"brand_kit": {"colors": [{"hex": "red"}]}}, 422)


def test_new_client_folder_takes_existing_footage_but_never_shop_videos_in_use(
    world: World, admin: Api, env, db_session, organization
) -> None:
    cut_video(env.dirs.originals / "brandb" / "x.mp4")
    cut_video(env.dirs.originals / "brandb" / "y.mp4")
    job = enqueue_scan(db_session, organization.id, env.registry, trigger=ScanTrigger.CLI)
    MediaScanner(db_session, env.registry, env.settings, prober=FakeProber()).run(job)
    job.status = ScanJobStatus.SUCCEEDED
    db_session.commit()
    ids = {a["title"]: a["id"] for a in admin.client.get("/api/v1/media/assets").json()["items"]}
    product = admin.client.post("/api/v1/products", json={"name": "Dress"}).json()
    link = admin.client.post(
        f"/api/v1/products/{product['id']}/media", json={"media_asset_id": ids["x"]}
    )
    assert link.status_code in (200, 201)
    body = {"name": "Brand B", "type": "client", "source_prefix": "brandb"}
    admin.post("/workspaces", body, expect=409)
    admin.client.delete(f"/api/v1/products/{product['id']}/media/{ids['x']}")
    created = admin.client.post(f"{API}/workspaces", json=body)
    assert created.status_code == 201
    titles = {a["title"] for a in admin.client.get("/api/v1/media/assets").json()["items"]}
    assert titles == {"own"}
    footage = admin.get("/footage", workspace_id=created.json()["id"], q="brandb")
    assert {f["title"] for f in footage} == {"x", "y"}


def test_looks_baseline_and_slate_endpoints(world: World, admin: Api) -> None:
    product = admin.client.post("/api/v1/products", json={"name": "Dress"}).json()
    look = admin.post(
        "/looks",
        {
            "shoot_id": world.shoots["shop"],
            "name": "Look 1",
            "items": [
                {"product_id": product["id"], "sku_label": "DR-01-M"},
                {"sku_label": "BAG-7"},
            ],
        },
    )
    assert [(i["product_name"], i["sku_label"]) for i in look["items"]] == [
        ("Dress", "DR-01-M"),
        (None, "BAG-7"),
    ]
    admin.post("/looks", {"shoot_id": world.shoots["shop"], "name": "x", "items": [{}]}, 422)
    admin.post(
        "/looks",
        {
            "shoot_id": world.shoots["shop"],
            "name": "x",
            "items": [{"product_id": str(uuid.uuid4())}],
        },
        expect=404,
    )
    slate = admin.client.get(
        f"{API}/shoots/{world.shoots['shop']}/slate.svg", params={"look_id": look["id"]}
    )
    assert slate.headers["content-type"].startswith("image/svg+xml")
    assert slate.headers["x-slate-payload"] == f"AFS1:{world.shoots['shop']}:{look['id']}"
    baseline = admin.post(
        "/baselines",
        {
            "workspace_id": world.shop, "title": "Montage 1", "video_type": "montage",
            "manual_editing_minutes": 95, "final_duration_seconds": 28.5,
            "source_clip_count": 14, "revisions": 2, "production_cost": "450000",
            "currency": "VND", "recorded_on": "2026-12-01",
        },
    )  # fmt: skip
    assert admin.get("/baselines", workspace_id=world.shop) == [baseline]
    admin.post(
        "/baselines",
        {
            "workspace_id": world.shop, "title": "x", "video_type": "mixed",
            "manual_editing_minutes": 1, "final_duration_seconds": 1, "source_clip_count": 1,
            "revisions": 0, "recorded_on": "2026-12-01",
        },
        expect=422,
    )  # fmt: skip


def test_preview_streams_ranges_and_never_the_original(world: World, admin: Api) -> None:
    asset = world.assets["shop"]
    response = admin.client.get(
        f"{API}/assets/{asset['id']}/preview", headers={"Range": "bytes=0-9"}
    )
    assert response.status_code == 206 and len(response.content) == 10
    assert response.headers["content-type"] == "video/mp4"
    full = admin.client.get(f"{API}/assets/{asset['id']}/preview")
    assert len(full.content) == asset["working_size"] != asset["file_size"]


def test_everything_else_works_without_a_studio_folder(
    sign, organization, db_session, monkeypatch, env
) -> None:
    monkeypatch.delenv("MEDIA_STUDIO_PATH")
    get_settings.cache_clear()
    admin = sign(MembershipRole.ADMIN)
    roots = {r["key"] for r in admin.client.get("/api/v1/media/roots").json()}
    assert roots == {"originals", "proxies", "finals", "uploads", "thumbnails", "exports"}
    keys = db_session.scalars(
        select(MediaRoot.key).where(MediaRoot.organization_id == organization.id)
    ).all()
    assert "studio" not in keys  # older code can still read every row
    workspace = admin.post("/workspaces", {"name": "Shop", "type": "internal"})["id"]
    admin.post("/assets/enrol", {"workspace_id": workspace, "relative_paths": ["x.mp4"]}, 422)


def test_internal_studio_footage_stays_an_ordinary_asset(world: World, admin: Api, db_session):
    """Distribution reads the main file: the working copy must never stand in for it."""
    media_id = world.assets["shop"]["media_asset_id"]
    detail = admin.client.get(f"/api/v1/media/assets/{media_id}").json()
    assert detail["asset_kind"] == "footage" and detail["handoff_status"] is None
    asset = db_session.get(MediaAsset, uuid.UUID(media_id))
    assert asset.main_variant().relative_path == "own.mp4"
    stream = admin.client.get(f"/api/v1/media/assets/{media_id}/stream")
    assert len(stream.content) == world.assets["shop"]["file_size"]
    kinds = db_session.scalars(
        select(MediaFileVariant.kind).where(MediaFileVariant.asset_id == asset.id)
    ).all()
    assert sorted(k.value for k in kinds) == ["original", "working"]
