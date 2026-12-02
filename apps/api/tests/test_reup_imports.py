"""Reup R0B: importing sources, the inbox and the library."""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

import tests.test_media_uploads as editor_uploads
from affilio.app import create_app
from affilio.core.config import get_settings
from affilio.core.enums import MediaAssetKind, MembershipRole, StudioProcessingStatus, UploadStatus
from affilio.db.session import dispose_engine
from affilio.modules.identity.models import AuditEvent, WorkspaceMember
from affilio.modules.media import upload_finalize, usage
from affilio.modules.media.models import MediaAsset, MediaUpload
from affilio.modules.media.roots import MediaRootRegistry
from affilio.modules.media.thumbnails import ThumbnailGenerator
from affilio.modules.media.upload_finalize import Finalizer, expire_and_clean
from affilio.modules.studio import imports, reup, service
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import StudioAsset, StudioIngestJob
from tests.auth_helpers import create_member, login, sign_in
from tests.media_helpers import build_settings, requires_ffmpeg
from tests.studio_helpers import StudioEnv, cut_video, make_worker
from tests.test_media_uploads import CHUNK, ContentProber, payload
from tests.test_reup_lineage import Reup, deliver, reup_world, upload_api, upload_world  # noqa: F401

pytestmark = pytest.mark.database
API = "/api/v1/studio/reup"
API_DIR = Path(__file__).resolve().parents[1]


class Desk:
    """The browser and the worker of one organization."""

    def __init__(self, client: TestClient, world: Reup) -> None:
        self.client, self.world = client, world
        self.shop = str(world.shop.id)
        self.private = str(world.client.id)

    def get(self, path: str, expect: int = 200, **params):
        response = self.client.get(API + path, params=params)
        assert response.status_code == expect, response.text
        return response.json()

    def post(self, path: str, body: dict | None = None, expect: int = 200):
        response = self.client.post(API + path, json=body or {})
        assert response.status_code == expect, response.text
        return response.json()

    def start(self, data: bytes, *, name="clip.mp4", workspace=None, expect=201, **over) -> dict:
        body = {
            "workspace_id": workspace or self.shop,
            "filename": name,
            "size": len(data),
            "batch_id": str(over.pop("batch", uuid.uuid4())),
            "item": over.pop("item", {}),
            **over,
        }
        return self.post("/imports", body, expect)

    def send(self, made: dict, data: bytes, expect: int = 200) -> None:
        for offset in range(0, len(data), CHUNK):
            piece = data[offset : offset + CHUNK]
            response = editor_uploads.send_chunk(self.client, made["id"], offset, piece)
            assert response.status_code == expect, response.text
            if expect != 200:
                return

    def bring(self, data: bytes, **kw) -> dict:
        """Everything the browser does for one file."""
        made = self.start(data, **kw)
        self.send(made, data)
        return self.post(f"/imports/{made['id']}/complete")

    def settings(self, **over):
        return build_settings(
            self.world.dirs,
            media_sources_path=self.world.root,
            media_sources_writable=True,
            upload_finalize_lease_seconds=600,
            **over,
        )

    def importer(self, session: Session, **over) -> imports.SourceImporter:
        return imports.SourceImporter.build(
            session,
            MediaRootRegistry.from_settings(self.settings()),
            self.settings(**over),
            prober=ContentProber(),
            worker_id="test",
        )

    def work(self) -> int:
        done = 0
        while self.importer(self.world.session).run_next() is not None:
            done += 1
        self.world.session.expire_all()
        return done

    def state(self, made: dict) -> dict:
        return self.get(f"/imports/{made['id']}")

    def files(self) -> list[Path]:
        return sorted(p for p in self.world.root.rglob("*") if p.is_file())


@pytest.fixture
def desk(
    monkeypatch,
    media_dirs,
    organization,
    schema,
    db_session,
    reup_world: Reup,  # noqa: F811
) -> Iterator[Desk]:
    monkeypatch.setattr(reup, "FFprobe", lambda *_: ContentProber())
    for key, value in media_dirs.env().items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(reup_world.root))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(media_dirs.originals.parent / "studio"))
    (media_dirs.originals.parent / "studio").mkdir()
    monkeypatch.setenv("UPLOAD_CHUNK_BYTES", str(CHUNK))
    monkeypatch.setenv("UPLOAD_MAX_ACTIVE_SESSIONS_PER_USER", "20")
    monkeypatch.setenv("DEFAULT_ORGANIZATION_SLUG", organization.slug)
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, organization, role=MembershipRole.ADMIN)
        yield Desk(client, reup_world)
    dispose_engine()
    get_settings.cache_clear()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def audits(session: Session, organization, action: str) -> list[AuditEvent]:
    return list(
        session.scalars(
            select(AuditEvent)
            .where(AuditEvent.organization_id == organization.id, AuditEvent.action == action)
            .order_by(AuditEvent.created_at)
        )
    )


# ------------------------------------------------------------------------------ import


def test_a_video_is_imported_without_further_questions(desk: Desk, db_session) -> None:
    data, name = payload(CHUNK * 2 + 100, seed=1), "Áo dài đỏ 红色 🎬.mp4"
    batch = uuid.uuid4()
    made = desk.bring(data, name=name, batch=batch)
    assert made["state"] == "processing" and made["message"] is None
    assert desk.work() == 1
    done = desk.state(made)
    assert done["state"] == "imported" and done["original_filename"] == name
    source = desk.get(f"/sources/{done['source_id']}")
    assert source["title"] == "Áo dài đỏ 红色 🎬"
    assert source["source_class"] == "unknown" and source["classified_at"] is None  # no guessing
    assert source["source_platform"] == "manual" and source["import_batch"] == str(batch)
    assert source["content_hash"] == sha(data) and source["width"] == 1080
    assert source["acquired_on"] == datetime.now(UTC).date().isoformat()
    [stored] = desk.files()
    assert stored.read_bytes() == data
    now = datetime.now(UTC)
    assert stored.relative_to(desk.world.root).as_posix() == (
        f"{desk.shop}/{now:%Y}/{now:%m}/{made['id']}.mp4"
    )
    job = db_session.scalar(
        select(StudioIngestJob).where(
            StudioIngestJob.studio_asset_id == uuid.UUID(done["source_id"])
        )
    )
    assert job.status.value == "queued"  # the existing Studio queue
    text_of = str(done) + str(source)
    assert str(desk.world.root) not in text_of and "staging" not in text_of
    assert desk.client.get("/api/v1/media/assets").json()["total"] == 0


def test_class_stated_once_for_the_whole_import(desk: Desk) -> None:
    made = desk.bring(
        payload(9_000, seed=2),
        item={
            "source_class": "seller_provided",
            "source_platform": "Douyin",
            "source_url": "https://example.com/v/1",
            "source_video_id": "77",
            "creator_name": "Creator",
        },
    )
    desk.work()
    source = desk.get(f"/sources/{desk.state(made)['source_id']}")
    assert (source["source_class"], source["classification_origin"]) == (
        "seller_provided", "import",
    )  # fmt: skip
    assert source["source_platform"] == "douyin" and source["source_video_id"] == "77"


def test_one_hundred_files_in_one_batch(desk: Desk, db_session, organization) -> None:
    """More than the upload slots, with the worker busy elsewhere until everything arrived."""
    batch = uuid.uuid4()
    begun = time.monotonic()
    for index in range(100):
        desk.bring(payload(CHUNK + index, seed=100 + index), name=f"v{index}.mp4", batch=batch)
    received = time.monotonic() - begun
    assert desk.get("/summary", workspace_id=desk.shop)["processing"] == 100
    begun = time.monotonic()
    assert desk.work() == 100
    finished = time.monotonic() - begun
    result = desk.get("/summary", workspace_id=desk.shop)
    assert (result["imported"], result["failed"], result["duplicate"]) == (100, 0, 0)
    assert (result["sources"], result["unclassified"], result["preparing"]) == (100, 100, 100)
    page = desk.get("/imports", workspace_id=desk.shop, batch_id=str(batch), page_size=100)
    assert page["total"] == 100 and {i["state"] for i in page["items"]} == {"imported"}
    library = [
        desk.get("/sources", workspace_id=desk.shop, page=p, page_size=48)["items"]
        for p in (1, 2, 3)
    ]
    assert [len(x) for x in library] == [48, 48, 4]
    assert len({i["id"] for x in library for i in x}) == 100
    print(f"\n100 files: received in {received:.1f}s, finished in {finished:.1f}s")  # noqa: T201
    # Again, exactly the same: nothing new.
    for index in range(100):
        desk.bring(payload(CHUNK + index, seed=100 + index), name=f"v{index}.mp4")
    desk.work()
    again = desk.get("/summary", workspace_id=desk.shop)
    assert (again["imported"], again["duplicate"], again["sources"]) == (100, 100, 100)
    assert len(desk.files()) == 100


def test_duplicates_are_found_in_the_same_workspace_only(desk: Desk) -> None:
    data = payload(9_000, seed=3)
    first = desk.bring(data, item={"source_platform": "douyin", "source_video_id": "5"})
    desk.work()
    original = desk.state(first)["source_id"]
    same_bytes = desk.bring(data, name="other name.mp4")
    # A video id already here is refused before any byte is sent (R1); a race still ends as a
    # duplicate at registration (test_known_platform_video_is_not_uploaded_again).
    same_id = desk.start(
        payload(9_001, seed=4),
        item={"source_platform": "douyin", "source_video_id": "5"},
        expect=409,
    )
    assert same_id["error"]["code"] == "source_exists"
    private = desk.bring(data, workspace=desk.private)
    desk.work()
    for made in (same_bytes,):
        state = desk.state(made)
        assert (state["state"], state["source_id"]) == ("duplicate", original)
        assert state["message"] == "Already in this workspace" and not state["can_retry"]
    other = desk.state(private)
    assert other["state"] == "imported" and other["source_id"] != original
    assert len(desk.files()) == 2


def test_concurrent_imports_of_one_video_give_one_source(
    desk: Desk, schema: Engine, db_session
) -> None:
    data = payload(CHUNK * 3, seed=6)
    made = [desk.bring(data, name=f"copy{i}.mp4") for i in range(4)]
    factory = sessionmaker(bind=schema, autoflush=False, expire_on_commit=False)
    start, errors = threading.Barrier(4), []

    def worker() -> None:
        try:
            start.wait()
            with factory() as session:
                while desk.importer(session).run_next() is not None:
                    pass
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    desk.work()
    states = sorted(desk.state(m)["state"] for m in made)
    assert states == ["duplicate", "duplicate", "duplicate", "imported"]
    assert desk.get("/summary", workspace_id=desk.shop)["sources"] == 1
    assert len(desk.files()) == 1


# ------------------------------------------------------------------------ bad material


@pytest.mark.parametrize("name", ["a.txt", "a.exe", "noextension", ".mp4", "a.mp4.zip", "a.jpg"])
def test_other_file_types_are_refused_at_once(desk: Desk, name: str) -> None:
    desk.start(b"x" * 100, name=name, expect=422)
    assert desk.files() == []


def test_names_never_become_paths(desk: Desk) -> None:
    for index, name in enumerate(("../../etc/evil.mp4", "/abs/x.mp4", "a\\..\\b.mp4", "..mp4.mp4")):
        desk.bring(payload(9_000 + index, seed=20 + index), name=name)
    desk.work()
    for path in desk.files():
        assert path.relative_to(desk.world.root).parts[0] == desk.shop
        assert uuid.UUID(path.stem)


def test_wrong_content_fails_for_good_and_says_why(desk: Desk) -> None:
    data = payload(9_000, seed=30)
    garbage = desk.bring(b"BAD!" + b"\0" * 9_000)
    lied = desk.bring(data, sha256="0" * 64)
    good = desk.bring(data)
    desk.work()
    for made, message in ((garbage, "not a video"), (lied, "damaged")):
        state = desk.state(made)
        assert state["state"] == "failed" and message in state["message"]
        assert not state["can_retry"]
    assert desk.state(good)["state"] == "imported"
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 0
    assert len(desk.files()) == 1


@pytest.mark.parametrize(
    "item",
    [
        {"source_url": "javascript:alert(1)"},
        {"source_url": "ftp://x/y"},
        {"source_class": "licensed"},
        {"source_platform": "a b/c"},
        {"manifest": "affilio.reup.manifest/2"},
        {"usage_confirmed": True},
        {"workspace_id": str(uuid.uuid4())},
    ],
)
def test_metadata_is_validated(desk: Desk, item: dict) -> None:
    desk.start(b"x" * 100, item=item, expect=422)


def test_limits_and_damaged_chunks(desk: Desk) -> None:
    desk.post(
        "/imports",
        {
            "workspace_id": desk.shop,
            "filename": "a.mp4",
            "size": 10**14,
            "batch_id": str(uuid.uuid4()),
        },
        422,
    )
    data = payload(CHUNK * 2, seed=31)
    made = desk.start(data)
    path = f"/api/v1/media/uploads/{made['id']}/chunk"
    wrong = desk.client.patch(
        path,
        content=data[:CHUNK],
        headers={"Upload-Offset": "0", "X-Upload-Chunk-Sha256": "0" * 64},
    )
    assert wrong.status_code in (400, 409, 422)
    assert desk.state(made)["committed_offset"] == 0
    desk.post(f"/imports/{made['id']}/complete", expect=409)  # bytes are missing
    desk.send(made, data)
    desk.post(f"/imports/{made['id']}/complete")
    desk.post(f"/imports/{made['id']}/complete")  # asked twice
    desk.work()
    assert desk.state(made)["state"] == "imported"


def test_symlinks_are_never_followed(desk: Desk, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")
    (desk.world.root / desk.shop).symlink_to(outside)
    made = desk.bring(payload(9_000, seed=40))
    desk.work()
    assert desk.state(made)["state"] == "failed"
    assert sorted(p.name for p in outside.rglob("*")) == ["keep.txt"]
    (desk.world.root / desk.shop).unlink()
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 1
    desk.work()
    assert desk.state(made)["state"] == "imported"

    data = payload(9_000, seed=41)
    made = desk.start(data)
    [part] = list((desk.world.root / "staging").rglob("*.part"))
    part.unlink()
    part.symlink_to(outside / "keep.txt")
    desk.send(made, data, expect=503)
    assert (outside / "keep.txt").read_text() == "keep"


# ---------------------------------------------------------------- interruption and retry


@pytest.mark.parametrize("point", ["before_place", "after_place", "before_commit"])
def test_interrupted_import_continues(desk: Desk, db_session, monkeypatch, point) -> None:
    class Died(BaseException):
        pass

    made = desk.bring(payload(CHUNK * 2, seed=50))
    importer = desk.importer(db_session)

    def die(*_args, **_kw):
        raise Died

    if point == "before_place":
        monkeypatch.setattr(Finalizer, "_place", die)
    elif point == "after_place":
        monkeypatch.setattr(imports.SourceImporter, "_register", die)
    else:
        monkeypatch.setattr(imports.ingest, "enqueue", die)
    with pytest.raises(Died):
        importer.run_next()
    db_session.rollback()
    monkeypatch.undo()
    monkeypatch.setattr(reup, "FFprobe", lambda *_: ContentProber())
    assert desk.state(made)["state"] == "processing"
    assert desk.work() == 0  # its lease is still running
    db_session.execute(
        update(MediaUpload).values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
    )
    db_session.commit()
    assert desk.work() == 1
    assert desk.state(made)["state"] == "imported"
    assert len(desk.files()) == 1
    assert desk.get("/summary", workspace_id=desk.shop)["sources"] == 1


def test_failed_items_are_retried_and_finished_ones_left_alone(
    desk: Desk, db_session, monkeypatch, organization
) -> None:
    good = desk.bring(payload(9_000, seed=60))
    desk.work()
    [stored] = desk.files()
    before = (stored.stat().st_mtime_ns, desk.state(good))

    def outage(*_args):
        raise imports.RetryableError("the sources folder is not available")

    monkeypatch.setattr(imports.SourceImporter, "_stores", outage)
    lost = [desk.bring(payload(9_100 + i, seed=61 + i)) for i in range(3)]
    for _ in range(30):  # bounded: it gives up by itself
        desk.importer(db_session).run_next()
    monkeypatch.undo()
    monkeypatch.setattr(reup, "FFprobe", lambda *_: ContentProber())
    db_session.expire_all()
    states = [desk.state(m) for m in lost]
    assert {x["state"] for x in states} == {"failed"}, states
    assert all(x["can_retry"] and "Try again" in x["message"] for x in states)
    assert desk.get("/summary", workspace_id=desk.shop)["retryable"] == 3
    one = desk.post(
        "/retry", {"workspace_id": desk.shop, "import_ids": [lost[0]["id"], good["id"]]}
    )
    assert one == {"retried": 1, "skipped": 1}
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 2  # one click
    assert desk.work() == 3
    assert {desk.state(m)["state"] for m in lost} == {"imported"}
    assert (stored.stat().st_mtime_ns, desk.state(good)) == before
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 0
    assert len(audits(db_session, organization, "reup.retried")) == 3


def test_failed_preparation_is_retried_with_the_same_button(desk: Desk, db_session) -> None:
    made = desk.bring(payload(9_000, seed=70))
    desk.work()
    source_id = uuid.UUID(desk.state(made)["source_id"])
    db_session.execute(
        update(StudioAsset)
        .where(StudioAsset.id == source_id)
        .values(processing_status=StudioProcessingStatus.FAILED, processing_error="/secret/path")
    )
    db_session.execute(
        update(StudioIngestJob)
        .where(StudioIngestJob.studio_asset_id == source_id)
        .values(status="failed")
    )
    db_session.commit()
    shown = desk.get(f"/sources/{source_id}")
    assert shown["problem"] and "secret" not in str(shown)
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 1
    assert desk.get(f"/sources/{source_id}")["processing_status"] == "queued"


def test_retry_of_a_video_that_arrived_meanwhile_is_a_duplicate(desk: Desk, db_session) -> None:
    data = payload(9_000, seed=71)
    slow = desk.bring(data)
    db_session.execute(
        update(MediaUpload)
        .where(MediaUpload.id == uuid.UUID(slow["id"]))
        .values(
            status="failed",
            failure_code="placement_failed",
            verified_sha256=sha(data),
            final_relative_path=f"{desk.shop}/2026/12/{slow['id']}.mp4",
        )
    )
    db_session.commit()
    desk.bring(data)
    desk.work()
    assert desk.post("/retry", {"workspace_id": desk.shop})["retried"] == 0
    state = desk.state(slow)
    assert state["state"] == "duplicate" and state["source_id"]


def test_file_chosen_again_after_a_reload_replaces_its_own_remainder(
    desk: Desk, db_session
) -> None:
    data = payload(CHUNK * 3, seed=72)
    first = desk.start(data)
    desk.send(first, data[:CHUNK])
    db_session.execute(
        update(MediaUpload).values(last_chunk_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    db_session.commit()
    second = desk.bring(data)
    desk.work()
    assert desk.state(second)["state"] == "imported"
    assert desk.get("/summary", workspace_id=desk.shop)["uploading"] == 0
    assert len(desk.files()) == 1


def test_maintenance_expires_idle_imports(desk: Desk, db_session) -> None:
    data = payload(CHUNK * 2, seed=73)
    made = desk.start(data)
    desk.send(made, data[:CHUNK])
    settings = desk.settings()
    registry = MediaRootRegistry.from_settings(settings)
    later = datetime.now(UTC) + timedelta(days=5)
    counts = expire_and_clean(db_session, registry, settings, now=later)
    assert counts["expired"] == 1 and counts["staging_removed"] == 1
    state = desk.state(made)
    assert state["state"] == "failed" and "Import it again" in state["message"]
    assert desk.files() == []


def test_released_editor_uploads_are_taken_up_again(
    upload_api,  # noqa: F811
    upload_world,  # noqa: F811
    db_session,
    media_dirs,
) -> None:
    """A storage outage used to leave the upload leased to nobody for good."""
    data = payload(CHUNK * 2, seed=74)
    made = editor_uploads.create(upload_api, upload_world, filename="v.mp4", size=len(data))
    editor_uploads.upload_all(upload_api, made, data)
    worker = editor_uploads.finalizer(db_session, media_dirs)
    real = worker.registry
    worker.registry = MediaRootRegistry.from_paths(originals=media_dirs.originals)
    assert worker.run_next().code == "retry"
    worker.registry = real
    assert worker.run_next().status == UploadStatus.COMPLETED


# ---------------------------------------------------------------------- access and privacy


def test_roles(desk: Desk, db_session, organization) -> None:
    made = desk.bring(payload(9_000, seed=80))
    desk.work()
    source = desk.state(made)["source_id"]
    viewer = create_member(db_session, organization, role=MembershipRole.VIEWER)
    login(desk.client, viewer)
    assert desk.get("/sources", workspace_id=desk.shop)["total"] == 1
    assert desk.get("/summary", workspace_id=desk.shop)["imported"] == 1
    assert desk.client.get(f"/api/v1/studio/assets/{source}/preview").status_code == 200
    desk.start(b"x" * 100, expect=403)
    desk.post(f"/imports/{made['id']}/complete", expect=403)
    desk.post("/retry", {"workspace_id": desk.shop}, 403)
    desk.post("/sources/classify", {"ids": [source], "source_class": "owned"}, 403)
    refused = desk.client.patch(f"{API}/sources/{source}", json={"title": "x"})
    assert refused.status_code == 403
    desk.client.cookies.clear()
    for path in ("/sources", "/imports", "/summary", "/platforms"):
        desk.get(path, 401, workspace_id=desk.shop)


def test_other_workspaces_do_not_exist(desk: Desk, db_session, organization) -> None:
    data = payload(CHUNK * 2, seed=81)
    secret = desk.bring(data, workspace=desk.private)
    desk.work()
    source = desk.state(secret)["source_id"]
    login(desk.client, create_member(db_session, organization, role=MembershipRole.EDITOR))
    for path in ("/sources", "/imports", "/summary", "/platforms"):
        desk.get(path, 404, workspace_id=desk.private)
    desk.get(f"/imports/{secret['id']}", 404)
    desk.get(f"/sources/{source}", 404)
    desk.start(b"x" * 100, workspace=desk.private, expect=404)
    desk.post(f"/imports/{secret['id']}/complete", expect=404)
    desk.post("/retry", {"workspace_id": desk.private}, 404)
    desk.post("/retry", {"workspace_id": desk.shop, "import_ids": [secret["id"]]})
    assert desk.client.get(f"/api/v1/studio/assets/{source}/preview").status_code == 404
    assert desk.client.get(f"/api/v1/studio/assets/{source}/thumbnail").status_code == 404
    denied = desk.client.patch(f"{API}/sources/{source}", json={"title": "x"})
    assert denied.status_code == 404
    mine = desk.bring(payload(9_000, seed=82))
    desk.work()
    own = desk.state(mine)["source_id"]
    # All or nothing: an id they may not use changes nothing at all.
    desk.post("/sources/classify", {"ids": [own, source], "source_class": "owned"}, 404)
    everything = {"unclassified_in": desk.private, "source_class": "owned"}
    desk.post("/sources/classify", everything, 404)
    desk.post("/sources/classify", {**everything, "unclassified_in": str(uuid.uuid4())}, 404)
    assert desk.get(f"/sources/{own}")["source_class"] == "unknown"
    assert desk.get("/sources", workspace_id=desk.shop, q="clip")["total"] == 1
    # The very same video is simply imported; nothing tells that the client has it.
    copy = desk.bring(data)
    desk.work()
    state = desk.state(copy)
    assert (state["state"], state["message"]) == ("imported", None)


def test_access_withdrawn_during_an_import_ends_it(desk: Desk, db_session, organization) -> None:
    editor = create_member(db_session, organization, role=MembershipRole.EDITOR)
    db_session.add(WorkspaceMember(workspace_id=desk.world.client.id, user_id=editor.id))
    db_session.commit()
    login(desk.client, editor)
    data = payload(CHUNK * 2, seed=83)
    partial = desk.start(data, workspace=desk.private)
    desk.send(partial, data[:CHUNK])
    received = desk.bring(payload(CHUNK, seed=84), workspace=desk.private)
    db_session.execute(text("DELETE FROM workspace_members"))
    db_session.commit()
    again = editor_uploads.send_chunk(desk.client, partial["id"], CHUNK, data[CHUNK:])
    assert again.status_code == 404
    desk.work()
    row = db_session.get(MediaUpload, uuid.UUID(received["id"]))
    assert (row.status, row.failure_code) == (UploadStatus.FAILED, "workspace_unavailable")
    assert (
        db_session.scalar(
            select(StudioAsset.id).where(StudioAsset.workspace_id == desk.world.client.id)
        )
        is None
    )


def test_imports_of_others_cannot_be_written_to(desk: Desk, db_session, organization) -> None:
    login(desk.client, create_member(db_session, organization, role=MembershipRole.EDITOR))
    data = payload(CHUNK, seed=85)
    made = desk.start(data)
    login(desk.client, create_member(db_session, organization, role=MembershipRole.EDITOR))
    desk.send(made, data, expect=403)
    desk.post(f"/imports/{made['id']}/complete", expect=403)


def test_editor_upload_routes_never_show_imports(desk: Desk) -> None:
    data = payload(CHUNK, seed=86)
    made = desk.start(data)
    base = "/api/v1/media/uploads"
    assert desk.client.get(base).json() == []
    for method, path in (
        ("GET", f"{base}/{made['id']}"),
        ("GET", f"{base}/{made['id']}/manifest"),
        ("POST", f"{base}/{made['id']}/complete"),
        ("DELETE", f"{base}/{made['id']}"),
    ):
        assert desk.client.request(method, path).status_code == 404, path
    # And the editor finalizer never touches them.
    desk.send(made, data)
    desk.post(f"/imports/{made['id']}/complete")
    worker = editor_uploads.finalizer(desk.world.session, desk.world.dirs)
    assert worker.run_next() is None


def test_identical_final_of_a_client_is_never_disclosed(
    upload_api,  # noqa: F811
    upload_world,  # noqa: F811
    reup_world: Reup,  # noqa: F811
    db_session,
    media_dirs,
    organization,
) -> None:
    """R0A-1 answered 'duplicate' with the client's asset. Now it is an ordinary upload."""
    data = payload(CHUNK * 2, seed=90)
    source = reup_world.source("client_provided", workspace=reup_world.client)
    secret = deliver(
        upload_api, upload_world, db_session, media_dirs, 90, data=data,
        source_asset_ids=[str(source.media_asset_id)],
    )  # fmt: skip
    before = db_session.scalar(select(func.count()).select_from(AuditEvent))
    for user in (upload_world["editor"], upload_world["admin"]):
        login(upload_api, user)
        made = editor_uploads.create(upload_api, upload_world, filename="mine.mp4", size=len(data))
        editor_uploads.upload_all(upload_api, made, data)
        editor_uploads.finalizer(db_session, media_dirs).run_next()
        seen = upload_api.get(f"/api/v1/media/uploads/{made['id']}").json()
        if user is upload_world["editor"]:
            own = seen
            assert seen["status"] == "completed" and seen["duplicate_of_asset_id"] is None
            assert seen["media_asset_id"] not in (None, str(secret.id))
        else:  # the second copy duplicates the first ordinary one, never the client's
            assert seen["status"] == "duplicate"
            assert seen["duplicate_of_asset_id"] == own["media_asset_id"]
        assert str(secret.id) not in str(seen) and "client" not in str(seen).lower()
    assert db_session.scalar(select(func.count()).select_from(AuditEvent)) > before
    for event in audits(db_session, organization, "upload.duplicate"):
        assert str(secret.id) not in str(event.data)
    # It still cannot be published, and is not told why.
    db_session.expire_all()
    found = usage.problem(db_session, uuid.UUID(own["media_asset_id"]))
    assert found is usage.RESTRICTED and "client" not in found.message.lower()
    # Inside the client's own scope a duplicate is still recognised.
    login(upload_api, upload_world["admin"])
    same = deliver(
        upload_api, upload_world, db_session, media_dirs, 91, data=data, expect="duplicate",
        source_asset_ids=[str(source.media_asset_id)],
    )  # fmt: skip
    assert same.id == secret.id


def test_final_given_to_a_client_later_leaves_the_library_s_comparison(
    upload_api,  # noqa: F811
    upload_world,  # noqa: F811
    reup_world: Reup,  # noqa: F811
    db_session,
    media_dirs,
) -> None:
    data = payload(CHUNK * 2, seed=92)
    final = deliver(upload_api, upload_world, db_session, media_dirs, 92, data=data)
    source = reup_world.source("client_provided", workspace=reup_world.client)
    reup_world.link(final, source)
    mine = deliver(upload_api, upload_world, db_session, media_dirs, 93, data=data)
    assert mine.id != final.id
    with pytest.raises(usage.LineageInvalidError):  # a client's video keeps a source
        reup_world.link(final)
    db_session.rollback()
    # Both cannot end up in the same workspace.
    with pytest.raises(usage.LineageInvalidError):
        reup_world.link(mine, source)
    db_session.rollback()


# ------------------------------------------------------------------------------ library


def test_search_filters_and_pages(desk: Desk, db_session) -> None:
    items = [
        ("Red dress.mp4", {"source_platform": "douyin", "source_class": "third_party"}),
        ("Blue coat.mp4", {"source_platform": "douyin", "creator_name": "Lan 100%"}),
        ("Áo khoác.mp4", {"source_platform": "tiktok", "acquired_on": "2026-01-05"}),
    ]
    batch = uuid.uuid4()
    for index, (name, item) in enumerate(items):
        desk.bring(payload(9_000 + index, seed=200 + index), name=name, item=item, batch=batch)
    desk.work()

    def titles(**params) -> set[str]:
        page = desk.get("/sources", workspace_id=desk.shop, **params)
        assert page["total"] == len(page["items"])
        return {i["title"] for i in page["items"]}

    assert titles() == {"Red dress", "Blue coat", "Áo khoác"}
    assert titles(q="dress") == {"Red dress"} and titles(q="khoác") == {"Áo khoác"}
    assert titles(q="red_dress.mp4") == {"Red dress"} and titles(q="_") == set()
    assert titles(q="100%") == {"Blue coat"} and titles(q="%") == {"Blue coat"}
    assert titles(platform="douyin") == {"Red dress", "Blue coat"}
    assert titles(source_class="third_party") == {"Red dress"}
    assert titles(unclassified=True) == {"Blue coat", "Áo khoác"}
    assert titles(status="queued") == titles() and titles(status="ready") == set()
    assert titles(date_to="2026-01-31") == {"Áo khoác"}
    assert titles(batch=str(batch)) == titles() and titles(batch="other") == set()
    assert desk.get("/platforms", workspace_id=desk.shop) == ["douyin", "tiktok"]
    page = desk.get("/sources", workspace_id=desk.shop, page_size=2)
    assert len(page["items"]) == 2 and page["total"] == 3
    desk.get("/sources", 422, workspace_id=desk.shop, page_size=101)


def test_bulk_classification_is_one_request_and_fully_audited(
    desk: Desk, db_session, organization
) -> None:
    for index in range(50):
        desk.bring(payload(9_000 + index, seed=300 + index))
    desk.work()
    ids = [
        i["id"]
        for i in desk.get("/sources", workspace_id=desk.shop, unclassified=True, page_size=100)[
            "items"
        ]
    ]
    done = desk.post("/sources/classify", {"ids": ids, "source_class": "seller_provided"})
    assert done == {"changed": 50, "remaining": 0}
    assert desk.get("/summary", workspace_id=desk.shop)["unclassified"] == 0
    events = audits(db_session, organization, "reup.source_classified")
    assert len(events) == 50
    assert {(e.data["before"], e.data["after"]) for e in events} == {("unknown", "seller_provided")}
    desk.post("/sources/classify", {"ids": [], "source_class": "owned"}, 422)


def test_everything_unclassified_in_one_action(desk: Desk, monkeypatch) -> None:
    stated = desk.bring(payload(9_000, seed=380), item={"source_class": "owned"})
    for index in range(5):
        desk.bring(payload(9_001 + index, seed=381 + index))
    desk.work()
    monkeypatch.setattr(reup, "BULK", 3)
    body = {"unclassified_in": desk.shop, "source_class": "third_party"}
    assert desk.post("/sources/classify", body) == {"changed": 3, "remaining": 2}
    assert desk.post("/sources/classify", body) == {"changed": 2, "remaining": 0}
    assert desk.get(f"/sources/{desk.state(stated)['source_id']}")["source_class"] == "owned"
    desk.post("/sources/classify", {**body, "ids": [str(uuid.uuid4())]}, 422)


def test_details_can_be_corrected(desk: Desk, db_session, organization) -> None:
    first = desk.bring(payload(9_000, seed=400), item={"source_video_id": "1"})
    second = desk.bring(payload(9_001, seed=401))
    desk.work()
    ids = [desk.state(x)["source_id"] for x in (first, second)]
    path = f"{API}/sources/{ids[1]}"
    body = {"title": "New", "source_url": "https://e.com/2", "creator_name": "C",
            "source_platform": "douyin", "source_class": "owned"}  # fmt: skip
    saved = desk.client.patch(path, json=body)
    assert saved.status_code == 200, saved.text
    assert (saved.json()["title"], saved.json()["source_class"]) == ("New", "owned")
    clash = desk.client.patch(path, json={"source_platform": "manual", "source_video_id": "1"})
    assert clash.status_code == 409 and clash.json()["error"]["code"] == "duplicate_source"
    assert desk.get(f"/sources/{ids[1]}")["source_platform"] == "douyin"
    for bad in ({"source_url": "file:///etc"}, {"source_platform": None}, {"content_hash": "x"}):
        assert desk.client.patch(path, json=bad).status_code == 422
    assert audits(db_session, organization, "reup.source_updated")


@requires_ffmpeg
def test_preview_thumbnail_and_preparation_use_the_existing_pipeline(
    desk: Desk, db_session, schema: Engine, media_dirs, monkeypatch, tmp_path
) -> None:
    monkeypatch.undo()
    from affilio.modules.media.probe import FFprobe

    monkeypatch.setattr(reup, "FFprobe", FFprobe)
    clip = cut_video(tmp_path / "clip.mp4").read_bytes()
    root = desk.world.root
    target = root / desk.shop / "2026"
    target.mkdir(parents=True)
    (target / "clip.mp4").write_bytes(clip)
    world = desk.world
    studio = media_dirs.originals.parent / "studio"
    settings = build_settings(
        media_dirs, media_sources_path=root, media_studio_path=studio,
        studio_min_free_bytes=0, studio_nice=0, studio_max_load_per_cpu=1000.0,
        studio_min_available_memory_mb=0, studio_yield_to_exports=False,
    )  # fmt: skip
    registry = MediaRootRegistry.from_settings(settings)
    row, _ = reup.register_source(
        db_session, world.actor, world.shop.id,
        s.SourceRegistration(relative_path=f"{desk.shop}/2026/clip.mp4", source_platform="manual"),
        settings=settings, registry=registry,
    )  # fmt: skip
    imports.ingest.enqueue(db_session, row, max_attempts=3)
    db_session.commit()
    before = (sha((target / "clip.mp4").read_bytes()), (target / "clip.mp4").stat().st_mtime_ns)
    # Watchable before anything was prepared: the source itself.
    path, kind = service.preview_path(db_session, world.actor, row.id, registry)
    assert path == target / "clip.mp4" and kind == "video/mp4"
    factory = sessionmaker(bind=schema, autoflush=False, expire_on_commit=False)
    assert ThumbnailGenerator(settings, registry).process_pending(factory) == 1
    (target / "clip.mp4").chmod(0o444)
    env = StudioEnv(media_dirs, studio, settings)
    worker = make_worker(env, factory)
    assert worker.run_once()
    worker.close()
    db_session.expire_all()
    row = db_session.get(StudioAsset, row.id)
    assert row.processing_status == StudioProcessingStatus.READY, row.processing_error
    assert "slates_seconds" not in row.job.stats  # sources have none
    assert row.shoot_id is None and row.review_notes == []
    path, _ = service.preview_path(db_session, world.actor, row.id, registry)
    assert path.name.startswith("studio-wc-v1-")
    assert service.thumbnail_path(db_session, world.actor, row.id, registry).is_file()
    after = (sha((target / "clip.mp4").read_bytes()), (target / "clip.mp4").stat().st_mtime_ns)
    assert after == before
    # A different file under the same name is never processed as this source.
    (target / "clip.mp4").chmod(0o644)
    (target / "clip.mp4").write_bytes(clip + b"more")
    imports.ingest.enqueue(db_session, row, max_attempts=3, restart=True)
    db_session.commit()
    worker = make_worker(env, factory)
    worker.run_once()
    worker.close()
    db_session.expire_all()
    assert db_session.get(StudioAsset, row.id).job.error_code == "source_changed"


def test_without_a_sources_folder_nothing_else_changes(desk: Desk, monkeypatch, db_session) -> None:
    monkeypatch.setenv("MEDIA_SOURCES_PATH", "")
    get_settings.cache_clear()
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        sign_in(client, db_session, desk.world.organization, role=MembershipRole.ADMIN)
        shown = client.get(f"{API}/summary", params={"workspace_id": desk.shop}).json()
        assert shown["can_import"] is False
        body = {"workspace_id": desk.shop, "filename": "a.mp4", "size": 5,
                "batch_id": str(uuid.uuid4())}  # fmt: skip
        assert client.post(f"{API}/imports", json=body).status_code == 503


def test_worker_places_sources_only_where_it_may(desk: Desk, db_session, media_dirs) -> None:
    made = desk.bring(payload(9_000, seed=500))
    read_only = build_settings(media_dirs, media_sources_path=desk.world.root)
    idle = imports.SourceImporter.build(
        db_session, MediaRootRegistry.from_settings(read_only), read_only, prober=ContentProber()
    )
    assert idle.run_next() is None
    assert desk.state(made)["state"] == "processing"
    assert os.access(desk.world.root, os.W_OK)


def test_downgrade_keeps_files_and_finals(
    desk: Desk, schema: Engine, db_session, test_database_url, organization
) -> None:
    made = desk.bring(payload(9_000, seed=600))
    desk.work()
    files = desk.files()
    source_media = db_session.scalar(
        select(StudioAsset.media_asset_id).where(
            StudioAsset.id == uuid.UUID(desk.state(made)["source_id"])
        )
    )
    org_id = organization.id
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", test_database_url)
    config.attributes["configure_logger"] = False
    db_session.commit()
    db_session.close()
    try:
        command.downgrade(config, "0031_reup_lineage")
        with schema.connect() as connection:
            kinds = connection.scalars(
                text("SELECT asset_kind FROM media_assets WHERE id = :i"), {"i": source_media}
            ).all()
            assert kinds == [MediaAssetKind.SOURCE.value]  # the registered source stays
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM media_uploads WHERE organization_id = :o"),
                    {"o": org_id},
                )
                == 0
            )
        assert desk.files() == files
    finally:
        command.upgrade(config, "head")
    assert upload_finalize.Finalizer.purpose.value == "final"
    assert db_session.get(MediaAsset, source_media) is not None


# ------------------------------------------------------------- platform videos (R1)


def test_known_platform_video_is_not_uploaded_again(desk: Desk) -> None:
    """The Chrome extension's import: one video id, never two uploads in a workspace."""
    video = "7706127554326903360"
    item = {
        "source_platform": "douyin",
        "source_video_id": video,
        "source_url": f"https://www.douyin.com/video/{video}",
        "source_class": "third_party",
    }
    raced = desk.start(payload(9_201, seed=402), item=item)  # started before the first finished
    first = desk.bring(payload(9_200, seed=401), item=item)
    desk.work()
    done = desk.state(first)
    source = desk.get(f"/sources/{done['source_id']}")
    assert (source["source_platform"], source["source_video_id"], source["source_class"]) == (
        "douyin", video, "third_party",
    )  # fmt: skip
    assert source["source_url"] == item["source_url"]
    refused = desk.start(payload(9_202, seed=403), item=item, expect=409)
    assert refused["error"]["code"] == "source_exists"
    assert desk.start(
        payload(9_202, seed=403), item={**item, "source_platform": "DOUYIN"}, expect=409
    )
    # The upload that started earlier still ends as a duplicate, not as a second source.
    desk.send(raced, payload(9_201, seed=402))
    desk.post(f"/imports/{raced['id']}/complete")
    desk.work()
    assert desk.state(raced)["state"] == "duplicate"
    # Another workspace knows nothing of it and may import its own copy.
    desk.start(payload(9_203, seed=404), item=item, workspace=desk.private)
