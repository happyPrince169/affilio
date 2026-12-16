# ruff: noqa: RUF001 - Chinese punctuation in what a reader finds on screen
"""Automatic Vietnamese localization (S1.2): trigger, stages, artifacts, fitting, fallbacks.
Providers are stand-ins: no model and no network is used here."""

from __future__ import annotations

import dataclasses
import itertools
import math
import struct
import wave
from datetime import timedelta
from itertools import pairwise
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, update

from affilio.core.enums import (
    HandoffStatus,
    StudioArtifactKind,
    StudioLocalizationStage,
    StudioLocalizationState,
    StudioProviderCallStatus,
)
from affilio.modules.media.models import MediaAsset
from affilio.modules.media.probe import FFprobe
from affilio.modules.studio import edits, localize, providers, screen_text, service, voice
from affilio.modules.studio import schemas as s
from affilio.modules.studio.models import (
    StudioArtifact,
    StudioEdit,
    StudioLocalization,
    StudioProviderCall,
)
from affilio.modules.studio.providers import Phrase, ProviderError, Script, Transcript
from affilio.modules.studio.providers_local import phrases_from_words
from affilio.modules.studio.recipes import load_recipe
from affilio.modules.studio.screen_text import Found, Place, Region, places_of, regions_of
from tests.media_helpers import FFPROBE, requires_ffmpeg
from tests.test_studio_edits import Crash, World, needs_font, restricted  # noqa: F401

pytestmark = [pytest.mark.database, requires_ffmpeg]
State, Stage = StudioLocalizationState, StudioLocalizationStage

ZH = Transcript(
    language="zh",
    phrases=(Phrase(200, 1500, "从十个俯卧撑开始"), Phrase(1900, 3400, "二十个深蹲撑过去")),
    speech_ms=2800,
    duration_ms=4000,
)


class FakeTranscriber:
    name, model = "fake-asr", "v1"

    def __init__(self, transcript: Transcript = ZH, error: ProviderError | None = None) -> None:
        self.transcript, self.error, self.calls = transcript, error, 0

    def transcribe(self, audio: Path) -> Transcript:
        self.calls += 1
        assert audio.is_file()
        if self.error is not None:
            raise self.error
        return self.transcript


class FakeWriter:
    name, model = "fake-llm", "v1"

    def __init__(self, lines=None, *, tokens=(1000, 200), bad: int = 0) -> None:
        self.lines, self.tokens, self.bad = lines, tokens, bad
        self.kinds: tuple[str, ...] | None = None  # what it says each place is
        self.content_type: str | None = None  # the content type it names
        self.looks: list[providers.LookRequest] = []
        self.requests: list[providers.ScriptRequest] = []

    def write(self, request: providers.ScriptRequest) -> Script:
        self.requests.append(request)
        if len(self.requests) <= self.bad:
            return Script(lines=("仍然是中文",) * len(request.phrases))
        if request.shorten:
            # Shorter every time it is asked, as the rules demand.
            lines = tuple(
                ("Ngắn" if len(old) > 4 else old[:-1]) if n in request.shorten else old
                for n, old in enumerate(request.previous, 1)
            )
        else:
            lines = tuple(self.lines or [f"Câu số {n}" for n in range(1, len(request.phrases) + 1)])
        return Script(
            lines=lines,
            omitted=("giá 99 tệ",),
            screen_text="subtitles",
            content_type=self.content_type,
            input_tokens=self.tokens[0],
            output_tokens=self.tokens[1],
        )


def _look(self, request: providers.LookRequest) -> providers.Look:
    self.looks.append(request)
    kinds = self.kinds if self.kinds is not None else ("text",) * len(request.places)
    return providers.Look(kinds=tuple(kinds), input_tokens=500, output_tokens=50)


FakeWriter.look = _look


class FakeReader:
    """Finds, in every frame it is shown, the text a test put on the screen."""

    name, model = "fake-ocr", "v1"

    def __init__(self) -> None:
        self.on_screen: list[tuple] = []  # (text, left, top, right, bottom)
        self.read_frames = 0

    def read(self, frames):
        self.read_frames += len(frames)
        return [[Found(text, 0.97, *box) for text, *box in self.on_screen] for _ in frames]


class FakeSpeaker:
    """Speaks at 60 ms a character, so a test decides by its words how long a line is."""

    name, model = "fake-tts", "v1"

    def __init__(self, ms_per_char: int = 60) -> None:
        self.ms_per_char, self.spoken = ms_per_char, []

    def speak(self, text: str, voice_name: str, target: Path) -> None:
        self.spoken.append((text, voice_name))
        frames = int(48_000 * len(text) * self.ms_per_char / 1000)
        with wave.open(str(target), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(48_000)
            handle.writeframes(
                b"".join(struct.pack("<h", int(9000 * math.sin(i * 0.06))) for i in range(frames))
            )


class Bench:
    """A world, three stand-in providers, and the steps a worker would take."""

    def __init__(self, world: World, **settings) -> None:
        self.world = world
        self.settings = world.settings.model_copy(
            update={
                "studio_localization_font": "DejaVu Sans",
                "studio_auto_localization_enabled": True,
                **settings,
            }
        )
        self.asr, self.llm, self.tts = FakeTranscriber(), FakeWriter(), FakeSpeaker()
        self.ocr = FakeReader()

    def ask(
        self, source=None, *, mode=None, speed=None, any_cost=False, **kw
    ) -> StudioLocalization:
        source = source or self.world.source(**kw)
        row, _ = localize.request(
            self.world.session, self.settings, source, mode=mode, speed=speed, any_cost=any_cost
        )
        self.world.session.commit()
        return row

    def localizer(self, **kw) -> localize.Localizer:
        return localize.Localizer(
            self.settings,
            self.world.registry,
            self.world.factory,
            providers.Providers(self.asr, self.llm, self.tts, self.ocr),
            worker_id="gpu/1/x",
            **kw,
        )

    def claim(self):
        with self.world.factory() as session:
            row = localize.claim_next(
                session,
                "gpu/1/x",
                host="gpu",
                daily_limit=self.settings.studio_localization_daily_limit,
            )
            session.commit()
            return row

    def step(self, **kw) -> StudioLocalization:
        """Claim and run the localization stages (not the render)."""
        claimed = self.claim()
        assert claimed is not None
        self.localizer(**kw).run(claimed.id)
        return self.fresh(claimed.id)

    def render(self) -> None:
        self.world.run()
        with self.world.factory() as session:
            localize.sync_edits(session)
            session.commit()

    def fresh(self, row_id) -> StudioLocalization:
        self.world.session.expire_all()
        return self.world.session.get(StudioLocalization, row_id)

    def calls(self, stage: str | None = None) -> list[StudioProviderCall]:
        stmt = select(StudioProviderCall).order_by(StudioProviderCall.created_at)
        if stage:
            stmt = stmt.where(StudioProviderCall.stage == stage)
        return list(self.world.session.scalars(stmt))

    def count(self, kind: StudioArtifactKind) -> int:
        return self.world.session.scalar(
            select(func.count()).select_from(StudioArtifact).where(StudioArtifact.kind == kind)
        )


def agree(bench: Bench, row: StudioLocalization, numbers: list[int]) -> StudioLocalization:
    """The video stopped to ask about lines `numbers`; a person agrees to leave them unspoken
    and it is run again to the end."""
    asked = bench.step()
    assert asked.id == row.id and asked.state == StudioLocalizationState.AWAITING_APPROVAL
    assert [line["number"] for line in localize.lines_question(asked)] == numbers
    [notice] = [
        n for n in localize.notices_of(asked, bench.settings) if n["code"] == "lines_approval"
    ]
    assert [line["number"] for line in notice["lines"]] == numbers
    assert bench.count(StudioArtifactKind.VOICE_TRACK) == 0 and asked.edit is None
    localize.approve_unspoken(bench.world.session, asked)
    bench.world.session.commit()
    return bench.step()


def in_place(bench: Bench) -> None:
    """Lines may not leave their slots, as before 2026-12-15: a line that runs long then has
    to be said in fewer words, which is what the tests that call this are about."""
    bench.settings = bench.settings.model_copy(
        update={
            "studio_voice_max_early_ms": 0,
            "studio_voice_max_late_ms": 0,
            "studio_voice_wide_late_ms": 0,
            "studio_voice_top_speed": voice.MAX_SPEED,
        }
    )


@pytest.fixture
def bench(db_session, organization, media_dirs, tmp_path) -> Bench:
    return Bench(World(db_session, organization, media_dirs, tmp_path))


# ------------------------------------------------------------------------------ trigger


def test_an_import_asks_only_when_both_switches_are_on(bench: Bench) -> None:
    world, org = bench.world, bench.world.organization
    source = world.source()
    session = world.session
    assert not localize.on_import(session, bench.settings, source)  # the organization's is off
    org.auto_localization_enabled = True
    capped = bench.settings.model_copy(update={"studio_auto_localization_enabled": False})
    assert not localize.on_import(session, capped, source)  # the server's cap is off
    assert localize.on_import(session, bench.settings, source)
    assert not localize.on_import(session, bench.settings, source)  # asked once
    session.commit()
    row = session.scalars(select(StudioLocalization)).one()
    assert (row.state, row.stage, row.policy_version) == (State.WAITING, Stage.QUEUED, 1)
    # A client's material is never sent anywhere.
    client = service.create_workspace(
        session, world.actor, s.WorkspaceCreate(name="C", type="client", source_prefix="c/x")
    )
    session.commit()
    theirs = world.source(workspace=client, seconds=5.0)
    assert not localize.on_import(session, bench.settings, theirs)
    assert session.scalar(select(func.count()).select_from(StudioLocalization)) == 1


def test_the_import_itself_carries_the_request() -> None:
    from affilio.modules.studio import imports

    body = Path(imports.__file__).read_text()
    register = body[body.index("def _register") :]
    assert register.index("localize.on_import") < register.index("self.session.commit()")


# ------------------------------------------------------------------------------ the run


@needs_font
def test_a_source_becomes_a_voiced_over_final_awaiting_review(bench: Bench) -> None:
    row = bench.ask()
    done = bench.step()
    assert (done.state, done.stage) == (State.PROCESSING, Stage.REQUESTED), done.error
    edit = bench.world.session.get(StudioEdit, done.edit_id)
    assert edit.origin.value == "auto" and edit.request_key == f"loc-{row.id}-over"
    recipe = load_recipe(edit.recipe.body)
    # The owner's default (2026-12-10): the Vietnamese voice over the source's own sound,
    # which stays, quieter. Larger subtitles on a plate of one colour.
    assert localize.options_of(done) == ("voiceover", 1.0) and recipe.schema_version == 4
    assert recipe.audio.original == "keep" and recipe.audio.voice.mode == "track"
    # How much quieter is measured: the original ends up 10 dB under the voice, however
    # loud each of them was.
    quiet, loud = done.stats["original_lufs"], done.stats["voice_lufs"]
    assert quiet is not None and loud is not None and recipe.speed == 1
    after = (quiet + recipe.audio.original_gain_db) - (loud + recipe.audio.voice.gain_db)
    assert after <= -localize.UNDER_VOICE_DB + 0.11
    assert -30 <= recipe.audio.original_gain_db <= 0
    assert (recipe.subtitles.background, recipe.subtitles.box_colour) == ("box", "#FFD60A")
    assert recipe.subtitles.size_pct > 3.6 and recipe.subtitles.centre_pct is None
    assert [c["text"] for c in edit.subtitle_track.body["cues"]] == ["Câu số 1", "Câu số 2"]
    assert bench.tts.spoken == [("Câu số 1", "Hải Đăng"), ("Câu số 2", "Hải Đăng")]
    # The writer got the phrases, a character limit for each, and frames; nothing else.
    asked = bench.llm.requests[0]
    assert [p.text for p in asked.phrases] == [p.text for p in ZH.phrases]
    assert all(b >= 6 for b in asked.budgets) and len(asked.frames_jpeg) == 3
    # Every request is on record, settled, with what it cost.
    stages = [(c.stage, c.status, c.cost_micro_usd) for c in bench.calls()]
    ok = StudioProviderCallStatus.SUCCEEDED
    assert stages == [
        ("transcribe", ok, 0),
        ("script", ok, 4000),
        ("read", ok, 0),  # the picture read for Chinese text: none, so nobody is asked
        ("voice", ok, 0),
        ("voice", ok, 0),
    ]
    assert done.cost_micro_usd == 4000
    assert done.stats["language"] == "zh" and done.stats["lines"] == 2
    assert any("left out: giá 99 tệ" in n for n in done.notes)
    assert recipe.blur_rects == ()  # no Chinese text was found on the picture
    # Two kept with the scripts: the script, and what was found in the picture.
    for kind, n in (("TRANSCRIPT", 1), ("SCRIPT", 2), ("VOICE_LINE", 2), ("VOICE_TRACK", 1)):
        assert bench.count(StudioArtifactKind[kind]) == n
    # The render is an ordinary edit; its outcome settles the localization.
    bench.render()
    ready = bench.fresh(row.id)
    assert ready.state == State.READY and ready.finished_at is not None
    final = bench.world.session.get(MediaAsset, ready.edit.final_asset_id)
    assert final.handoff_status == HandoffStatus.PENDING_REVIEW and final.audio_codec == "aac"
    path = bench.world.registry.resolve_variant(final.main_variant())
    assert FFprobe(FFPROBE).probe(path).width == 1080
    assert bench.claim() is None  # nothing is left to do, and asking again asks nothing
    again, created = localize.request(bench.world.session, bench.settings, row.source)
    assert not created and again.id == row.id


def test_nothing_is_asked_twice_after_a_crash(bench: Bench) -> None:
    row = bench.ask()

    def die(stage) -> None:
        if stage == Stage.SCRIPTED:
            raise Crash

    with pytest.raises(Crash):
        bench.step(after_stage=die)
    assert bench.fresh(row.id).state == State.PROCESSING
    with bench.world.factory() as session:
        assert [r.id for r in localize.release(session, "gpu/1/")] == [row.id]
        session.commit()
    done = bench.step()
    assert done.stage == Stage.REQUESTED and done.attempt == 2
    assert bench.asr.calls == 1 and len(bench.llm.requests) == 1  # read from their artifacts
    assert len(bench.calls("transcribe")) == 1 and len(bench.calls("script")) == 1
    # The same words in the same voice are spoken once, also for another video.
    before = len(bench.tts.spoken)
    bench.ask(seconds=5.0)
    bench.step()
    assert len(bench.tts.spoken) == before and bench.count(StudioArtifactKind.VOICE_LINE) == 2


def test_a_call_that_never_came_back_stays_on_record(bench: Bench) -> None:
    bench.ask()
    bench.asr.error = ProviderError("asr_down", "no answer", retry=True)
    waiting = bench.step()
    assert (waiting.state, waiting.error_code) == (State.WAITING, "asr_down")
    assert waiting.next_attempt_at is not None
    [call] = bench.calls()
    assert call.status == StudioProviderCallStatus.FAILED and "no answer" in call.error
    bench.asr.error = ProviderError("asr_refused", "bad file", retry=False)
    with bench.world.factory() as session:
        session.get(StudioLocalization, waiting.id).next_attempt_at = None
        session.commit()
    failed = bench.step()
    assert (failed.state, failed.error_code) == (State.FAILED, "asr_refused")
    again = localize.retry(bench.world.session, failed)
    assert (again.state, again.attempt) == (State.WAITING, 0)


# ------------------------------------------------------------------------------- cases


@needs_font
def test_a_video_nobody_speaks_in_is_reframed_its_text_blurred_and_done(bench: Bench) -> None:
    """Owner, 2026-12-11: nothing to translate is not something to look into. The short way:
    no script, no voice; the Chinese text on the picture is blurred like on any video."""
    bench.asr.transcript = Transcript(None, (), 0, 4000)
    bench.ocr.on_screen = [("动作一：准备姿势", 15, 10, 85, 18)]
    row = bench.ask()
    done = bench.step()
    assert (done.reason, done.stage) == ("no_speech", Stage.REQUESTED)
    edit = bench.world.session.get(StudioEdit, done.edit_id)
    assert edit.recipe.schema_version == 4 and edit.voice_artifact_id is None
    recipe = load_recipe(edit.recipe.body)
    assert recipe.audio.original == "keep" and not recipe.subtitles.enabled
    assert len(recipe.blur_rects) == 1 and edit.subtitle_track is None
    assert not bench.llm.requests and not bench.tts.spoken  # nothing is written or said
    assert len(bench.llm.looks) == 1  # only what the text on screen is
    assert any("1 place(s) blurred" in n for n in done.notes)
    bench.render()
    assert bench.fresh(row.id).state == State.READY


def test_vietnamese_speech_and_silent_files_are_left_as_they_are(bench: Bench) -> None:
    bench.asr.transcript = Transcript("vi", (Phrase(0, 900, "Xin chào"),), 900, 4000)
    spoken = bench.ask()
    done = bench.step()
    assert done.reason == "already_vietnamese" and not bench.llm.requests
    assert done.reason not in localize.ATTENTION  # a note, not a reason to hold it back
    silent = bench.ask(audio=False, seconds=5.0)
    with bench.world.factory() as session:  # past the first one's place in the queue
        session.get(StudioLocalization, spoken.id).worker_host = "elsewhere"
        session.commit()
    done = bench.step()
    assert done.id == silent.id and done.reason == "no_audio" and bench.asr.calls == 1


def test_a_long_line_is_sped_up_then_rewritten_then_given_up(bench: Bench) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    # 1.3 s and 1.5 s slots at 60 ms a character: 26 characters need 1.56 s, 1.2 times faster.
    bench.llm.lines = ["Hai mươi sáu ký tự cho vừa", "Ngắn thôi"]
    first = bench.ask()
    done = bench.step()
    assert done.stats["sped_up"] == 1 and 1.0 < done.stats["fastest"] <= voice.MAX_SPEED
    assert done.stats["shortened"] == 0 and done.reason is None
    # 60 characters cannot be said in time even 1.3 times faster: one shorter rewrite.
    bench.llm.lines = ["x" * 20 + " " + "y" * 39, "Ngắn thôi nhé"]
    bench.llm.requests.clear()
    bench.asr.transcript = Transcript(
        "zh", (Phrase(200, 1500, "一"), Phrase(1600, 3400, "二")), 3000, 5000
    )
    second = bench.ask(seconds=5.0)
    with bench.world.factory() as session:
        session.get(StudioLocalization, first.id).worker_host = "elsewhere"
        session.commit()
    done = bench.step()
    assert done.id == second.id and done.stats["shortened"] == 1 and done.reason is None
    assert [r.shorten for r in bench.llm.requests] == [(), (1,)]
    assert bench.llm.requests[1].budgets[0] < bench.llm.requests[0].budgets[0]
    assert load_recipe(done.edit.recipe.body).audio.voice.mode == "track"


def test_lines_that_never_fit_are_asked_about_and_never_cost_the_others_their_voice(
    bench: Bench,
) -> None:
    """Owner, 2026-12-15: when every measure was tried, a person is asked before a line is
    left out, and the video never loses its whole voice for it (it used to fall back to
    subtitles on the original sound)."""
    in_place(bench)
    bench.tts.ms_per_char = 3000  # every line takes far too long, however short it gets
    row = bench.ask()
    asked = bench.step()
    assert asked.state == StudioLocalizationState.AWAITING_APPROVAL and asked.reason is None
    question = localize.lines_question(asked)
    assert [line["number"] for line in question] == [1, 2]
    assert question[0]["source"] and question[0]["text"] and question[0]["end_ms"] > 0
    # It was not asked at once: three rounds of shorter words came first.
    assert [bool(r.shorten) for r in bench.llm.requests] == [False, True, True, True]
    # The estimate is not what is being asked: approving a cost is refused here.
    with pytest.raises(localize.ApprovalRefused):
        localize.approve_cost(bench.world.session, bench.settings, asked, None)
    bench.world.session.rollback()
    localize.approve_unspoken(bench.world.session, bench.fresh(row.id))
    bench.world.session.commit()
    waiting = bench.fresh(row.id)
    assert waiting.state == StudioLocalizationState.WAITING
    assert waiting.options[localize.UNSPOKEN_OK] is True and not localize.lines_question(waiting)
    spent = len(bench.llm.requests)
    done = bench.step()
    assert done.id == row.id and done.reason is None and done.stage == Stage.REQUESTED
    assert len(bench.llm.requests) == spent  # nothing is written again
    assert done.stats["unspoken"] == 2 and done.edit.request_key != f"loc-{row.id}-subs"
    assert any("left unspoken, as agreed" in note for note in done.notes)
    assert len(done.edit.subtitle_track.body["cues"]) == 2  # their subtitles stay
    # A video that is not asking about any line has nothing to agree to.
    with pytest.raises(localize.ApprovalRefused):
        localize.approve_unspoken(bench.world.session, done)


def test_a_line_no_words_can_fit_is_left_unspoken_and_the_voice_is_kept(bench: Bench) -> None:
    """Production, 2026-12-11: "什么", a fifth of a second long. The shortest Vietnamese the
    voice can say takes half a second, and the whole video lost its voice for it. Since
    2026-12-15 a person is asked before it is left out."""
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    bench.asr.transcript = Transcript(
        language="zh",
        phrases=(
            Phrase(200, 1500, "从十个俯卧撑开始"),
            Phrase(1600, 1700, "什么"),
            Phrase(1750, 3400, "二十个深蹲撑过去"),
        ),
        speech_ms=3050,
        duration_ms=4000,
    )
    spoken_ms = FakeSpeaker.speak

    class Floor(FakeSpeaker):  # no voice says anything in under 0.6 s
        def speak(self, text, voice_name, target):
            spoken_ms(self, text.ljust(10, "."), voice_name, target)

    bench.tts = Floor()
    row = bench.ask()
    done = agree(bench, row, [2])
    assert (done.reason, done.stage) == (None, Stage.REQUESTED), done.error
    edit = done.edit
    assert edit.request_key == f"loc-{row.id}-over" and edit.voice_artifact_id is not None
    # Asked three times for shorter words first; then left out of the voice, not the video.
    assert done.stats["rewrite_rounds"] == 3 and done.stats["unspoken"] == 1
    assert any("1 line(s) left unspoken" in n and "line 2" in n for n in done.notes)
    voice_track = bench.world.session.get(StudioArtifact, edit.voice_artifact_id)
    assert voice_track.meta["lines"] == 2
    # Its subtitle still shows, for as long as the source said it.
    cues = edit.subtitle_track.body["cues"]
    assert len(cues) == 3 and (cues[1]["start_ms"], cues[1]["end_ms"]) == (1600, 1900)


def test_the_original_is_set_under_the_voice_by_what_was_measured() -> None:
    # Production, 2026-12-11: a source at -6.4 LUFS under a voice at -20: a fixed cut of
    # 16 dB left them 2.4 dB apart.
    assert localize.balance(-6.43, -19.99) == (-23.6, 0.0)
    assert localize.balance(-13.58, -19.77) == (-16.2, 0.0)
    # A source already quieter than that is left as it is, and the voice too.
    assert localize.balance(-35.0, -20.0) == (0.0, 0.0)
    assert localize.balance(-60.0, -15.0) == (0.0, 0.0)
    # Louder than a recipe's 30 dB can cut: the voice is raised for the rest, by 6 at most.
    assert localize.balance(-2.0, -25.0) == (-30.0, 3.0)
    assert localize.balance(-2.0, -40.0) == (-30.0, 6.0)
    # Nothing measured: the fixed cut.
    assert localize.balance(None, -20.0) == (localize.ORIGINAL_UNDER_DB, 0.0)


# ------------------------------------------------- for choosing its Pages (P1, ADR 0024)


@needs_font
def test_a_final_takes_its_sources_category_and_the_content_type_the_writer_names(
    bench: Bench,
) -> None:
    from affilio.core.enums import CategoryAssignmentSource, CategoryFacet
    from affilio.modules.media import classification
    from affilio.modules.taxonomy import service as taxonomy
    from affilio.modules.taxonomy.schemas import CategoryCreate

    session, org = bench.world.session, bench.world.organization

    def new(name: str, **more):
        return taxonomy.create_category(session, org.id, CategoryCreate(name=name, **more))

    pets, toys = new("Pets"), new("Toys")
    types = new("Content type", facet=CategoryFacet.CONTENT_TYPE)
    fun = new("Entertainment", parent_id=types.id)
    review = new("Review", parent_id=types.id)
    source = bench.world.source()
    source.category_id = pets.id
    session.commit()
    bench.llm.content_type = "Entertainment"
    row = bench.ask(source)
    done = bench.step()
    # The writer was offered the organization's own content types, by name, and named one.
    assert bench.llm.requests[0].content_types == ("Entertainment", "Review")
    assert done.stats["content_type"] == "Entertainment"
    bench.render()
    ready = bench.fresh(row.id)
    assert ready.state == State.READY, ready.error
    final = session.get(MediaAsset, ready.edit.final_asset_id)
    klass = classification.classification_of(final)
    assert klass.primary.category_id == pets.id
    assert klass.primary.assignment_source == CategoryAssignmentSource.LINEAGE
    assert classification.facet_ids(final, CategoryFacet.CONTENT_TYPE) == [fun.id]
    [named] = [a for a in klass.secondary if a.category_id == fun.id]
    assert named.assignment_source == CategoryAssignmentSource.AI_FUTURE
    # A person's choices stand: over the inherited category and over the writer's type.
    classification.set_manual_categories(
        session, org.id, final, primary_category_id=toys.id, secondary_category_ids=[]
    )
    assert classification.classification_of(final).primary.category_id == toys.id
    assert classification.facet_ids(final, CategoryFacet.CONTENT_TYPE) == [fun.id]  # kept
    classification.set_facets(
        session, org.id, final, changes={CategoryFacet.CONTENT_TYPE: review.id}
    )
    assert classification.facet_ids(final, CategoryFacet.CONTENT_TYPE) == [review.id]
    assert not classification.suggest_facet(session, final, CategoryFacet.CONTENT_TYPE, fun.id)
    assert not classification.inherit_category(session, final, pets.id)
    session.commit()
    # Primacy handed back: the source's category again.
    classification.set_manual_categories(
        session, org.id, final, primary_category_id=None, secondary_category_ids=[]
    )
    assert classification.classification_of(final).primary.category_id == pets.id


def test_a_content_type_that_is_not_the_organizations_is_not_taken(bench: Bench) -> None:
    # No content types in the organization: the writer is not asked for one at all.
    bench.ask()
    bench.step()
    assert bench.llm.requests[0].content_types == ()
    asked = providers.ScriptRequest(ZH.phrases, (20, 20), content_types=("Review", "Tutorial"))
    schema = providers.script_schema(2, asked.content_types)
    assert schema["properties"]["content_type"]["enum"] == ["Review", "Tutorial", "none"]
    assert "content_type" in schema["required"]
    assert "content_type" not in providers.script_schema(2)["properties"]
    # What it names is used only when it was on the list it was given.
    assert providers.named_type(Script(lines=(), content_type="Review"), asked) == "Review"
    assert providers.named_type(Script(lines=(), content_type="none"), asked) is None
    assert providers.named_type(Script(lines=(), content_type="Memes"), asked) is None


# ------------------------------------------------- how it is made, and making it again


def test_the_one_who_asks_chooses_voice_over_dub_or_subtitles(bench: Bench) -> None:
    dub = bench.ask(mode="dub")
    done = bench.step()
    recipe = load_recipe(done.edit.recipe.body)
    assert done.edit.request_key == f"loc-{dub.id}-dub" and done.stats["mode"] == "dub"
    assert recipe.audio.original == "mute" and recipe.audio.voice.mode == "track"
    # Subtitles only: the source's sound, no voice asked for, spoken or mixed.
    spoken = len(bench.tts.spoken)
    only = bench.ask(mode="subtitles", seconds=5.0)
    done = bench.step()
    recipe = load_recipe(done.edit.recipe.body)
    assert done.edit.request_key == f"loc-{only.id}-subs" and done.reason is None
    assert recipe.audio.original == "keep" and recipe.audio.voice.mode == "none"
    assert done.edit.voice_artifact_id is None and len(bench.tts.spoken) == spoken
    assert [c["text"] for c in done.edit.subtitle_track.body["cues"]] == ["Câu số 1", "Câu số 2"]
    assert not bench.calls("voice")[spoken:]
    for wrong in ({"mode": "karaoke"}, {"speed": 3.0}, {"speed": 0.2}):
        with pytest.raises(ValueError):
            localize.clean_options(**wrong)


@needs_font
def test_the_output_may_run_faster_or_slower_than_the_source(bench: Bench) -> None:
    row = bench.ask(speed=1.25)
    done = bench.step()
    assert load_recipe(done.edit.recipe.body).speed == 1.25 and done.stats["speed"] == 1.25
    assert any("Output speed 1.25" in n for n in done.notes)
    bench.render()
    ready = bench.fresh(row.id)
    assert ready.state == State.READY, ready.error
    final = bench.world.session.get(MediaAsset, ready.edit.final_asset_id)
    source = ready.source.media_asset
    # Picture and sound together: a fifth shorter, mixed voice-over included.
    assert final.duration_seconds == pytest.approx(source.duration_seconds / 1.25, abs=0.15)
    assert final.audio_codec == "aac"


@needs_font
def test_chinese_text_on_the_picture_is_blurred_where_it_is(bench: Bench) -> None:
    bench.ocr.on_screen = [
        ("动作一：准备姿势", 15, 10, 85, 18),
        ("在完全不感觉到疼痛的", 20, 70, 80, 78),
        ("某某工作室", 80, 2, 98, 6),  # a studio's name in the corner
        ("@handle_01", 2, 2, 20, 6),  # not Chinese: never a reason to blur
    ]
    bench.llm.kinds = ("keep", "text", "captions")  # in reading order: top to bottom
    row = bench.ask()  # a landscape source: kept whole in the middle of the portrait frame
    done = bench.step()
    recipe = load_recipe(done.edit.recipe.body)
    assert recipe.schema_version == 4 and len(recipe.blur_rects) == 2
    media = row.source.media_asset
    assert media.width > media.height
    # Found in the source's frame, blurred in the output frame: the picture is a band in the
    # middle of it, so both rectangles are inside that band.
    band = 1080 * media.height / media.width / 1920 * 100
    low, high = 50 - band / 2, 50 + band / 2
    title, spoken = recipe.blur_rects
    assert (
        low - 2 < title.top_pct < title.bottom_pct < spoken.top_pct < spoken.bottom_pct < high + 2
    )
    assert title.top_pct == pytest.approx(low + band * 0.10 - localize.BLUR_MARGIN, abs=0.1)
    assert (title.left_pct, title.right_pct) == (13.5, 86.5)
    # Captions are centred and change length: a little wider than the line that was seen.
    assert (spoken.left_pct, spoken.right_pct) == (14.5, 85.5)
    # The Vietnamese subtitles sit over the captions, not over the title.
    assert spoken.top_pct < recipe.subtitles.centre_pct < spoken.bottom_pct
    assert any("2 place(s) blurred" in n for n in done.notes)
    # The writer was asked about the three Chinese places only, with a few frames to see.
    [seen] = bench.llm.looks
    assert [p.samples[0] for p in seen.places] == [
        "某某工作室",
        "动作一：准备姿势",
        "在完全不感觉到疼痛的",
    ]
    assert 1 <= len(seen.frames_jpeg) <= providers.MAX_LOOK_FRAMES
    assert bench.ocr.read_frames == localize.LOOK_FRAMES[0]  # a 4 s video: the fewest frames
    assert [c.cost_micro_usd for c in bench.calls("look")] == [1500]
    assert [c.cost_micro_usd for c in bench.calls("read")] == [0] and done.cost_micro_usd == 5500
    bench.render()  # the rectangles are real filters: the render runs and passes its checks
    assert bench.fresh(row.id).state == State.READY, bench.fresh(row.id).error
    # Made again: the picture is not read and the writer not asked a second time.
    localize.rework(bench.world.session, bench.fresh(row.id), mode="subtitles")
    bench.world.session.commit()
    again = bench.step()
    assert len(bench.llm.looks) == 1 and bench.ocr.read_frames == localize.LOOK_FRAMES[0]
    assert len(load_recipe(again.edit.recipe.body).blur_rects) == 2


def test_no_text_no_question_and_a_writer_that_cannot_sort_it_is_asked_again(bench: Bench) -> None:
    bench.ask()
    done = bench.step()  # nothing on screen: the writer is not asked, nothing is blurred
    recipe = load_recipe(done.edit.recipe.body)
    assert bench.llm.looks == [] and recipe.blur_rects == ()
    assert recipe.subtitles.centre_pct is None and not bench.calls("look")
    # A wrong count, twice: the video waits for another try instead of going out unblurred.
    bench.ocr.on_screen = [("动作一：准备姿势", 15, 10, 85, 18)]
    bench.llm.kinds = ("text", "text")
    bench.ask(seconds=5.0)
    stuck = bench.step()
    assert (stuck.state, stuck.error_code) == (State.WAITING, "look_failed")
    assert len(bench.llm.looks) == 2


def test_findings_become_places_and_places_become_regions() -> None:
    """The findings of a real video (production, 2026-12-11): a title that changes, captions
    at two heights, a four-line disclaimer; and a symbol that is not text."""
    note = [
        ("仅为个案效果建议线下就医", 31, 92, 69, 94),
        ("结合舌诊，脉象，问诊等详细辨证后得出", 23, 94, 77, 96),
        ("代茶饮、食疗、穴位推拿不能代替药物治疗、只能起到辅助作用", 8, 96, 92, 98),
        ("如有不适，请及时线下就医，中医需专业辨证，一人一方", 12, 98, 88, 100),
    ]
    frames = [
        [("动作一：准备姿势", 21, 12, 79, 16), *note],
        [("动作二：手肘支撑", 20, 12, 80, 16), ("在完全不感觉到疼痛的", 14, 34, 86, 38), *note],
        [("动作三：手掌支撑", 21, 12, 79, 16), ("尽可能的将我们上半身推高", 7, 25, 93, 28), *note],
        [("动作四：仰面环抱双腿", 13, 12, 87, 16), ("®", 46, 28, 49, 32), *note],
        [("动作四：仰面环抱双腿", 13, 12, 87, 16), ("轻柔的牵拉我们的腰椎", 14, 25, 86, 28), *note],
        [("动作四：仰面环抱双腿", 13, 12, 87, 16), ("可以舒缓久坐劳损", 21, 24, 79, 29), *note],
    ]
    frames += [[("香", 44, 14, 53, 29)]] + [[]] * 5  # a character on a wall, once; then nothing
    places = places_of([[Found(text, 0.98, *box) for text, *box in frame] for frame in frames])
    boxes = [(p.left, p.top, p.right, p.bottom, p.frames) for p in places]
    assert boxes == [
        (13, 12, 87, 16, 6),  # the title, as wide as its longest wording
        (7, 24, 93, 29, 3),  # captions, upper line
        (14, 34, 86, 38, 1),  # captions, lower line
        (31, 92, 69, 94, 6),
        (23, 94, 77, 96, 6),
        (8, 96, 92, 98, 6),
        (12, 98, 88, 100, 6),
    ]
    assert places[0].samples[0] == "动作四：仰面环抱双腿" and places[0].of == 12
    assert places[1].seen == (2, 4, 5)
    told = Place.from_json(places[1].to_json())  # what a writer is told: not when
    assert (told.samples, told.frames, told.seen) == (places[1].samples, 3, ())
    # 12 frames of a 12 s video: one a second. Text that is there in half the frames or more
    # is blurred all the time; the rest while it shows, a second before and after.
    regions = regions_of(places, ["text", "captions", "captions", *["text"] * 4], 12_000)
    assert regions == (
        Region("text", 13, 12, 87, 16),
        Region("captions", 3, 24, 97, 29, ((1500, 6500),)),
        Region("captions", 10, 34, 90, 38, ((500, 2500),)),
        Region("text", 8, 92, 92, 100),  # four steady lines that touch: one block
    )
    assert Region.from_json(regions[1].to_json()) == regions[1]
    assert Region.from_json(["text", 1, 2, 3, 4]).spans == ()  # as stored before there were times
    # What a writer holds back is not blurred, whatever else it calls it.
    kept = regions_of(places, ["keep", "captions", "logo", *["keep"] * 4], 12_000)
    assert [r.kind for r in kept] == ["captions"]
    with pytest.raises(ValueError):
        regions_of(places, ["text"], 12_000)
    # Many short appearances are joined, the nearest first, to what a recipe takes.
    often = Place(10, 10, 90, 20, 60, 600, ("字幕",), tuple(range(0, 600, 10)))
    spans = screen_text.spans_of(often, 600_000)
    assert len(spans) == screen_text.MAX_SPANS and spans[0][0] == 0 and spans[-1][1] <= 600_000
    # A weak reading and text that is not Chinese are no places at all.
    assert places_of([[Found("动作", 0.3, 1, 1, 9, 9), Found("SALE 50%", 0.99, 1, 1, 9, 9)]]) == []
    # Outside the picture after reframing: nothing to blur.
    profile = localize.PROFILES["reels-1080x1920-h264-v1"]
    edge = Region("text", 0, 40, 3, 60)  # the left edge of a landscape source
    assert localize.output_rect(edge, 1920, 1080, profile, "fill") is None
    assert localize.output_rect(edge, 1920, 1080, profile, "fit") is not None
    # A portrait source of the frame's own shape: the same place, a little larger.
    same = localize.output_rect(Region("captions", 10, 70, 90, 78), 1080, 1920, profile, "fill")
    assert same == ("captions", 8.5, 68.5, 91.5, 79.5)


@needs_font
def test_a_finished_version_can_be_made_again_another_way(bench: Bench) -> None:
    row = bench.ask(mode="subtitles")
    bench.step()
    with pytest.raises(ValueError):  # not while it is being made
        localize.rework(bench.world.session, bench.fresh(row.id), mode="dub")
    bench.world.session.rollback()
    bench.render()
    first = bench.fresh(row.id)
    assert first.state == State.READY
    first_edit, first_final = first.edit_id, first.edit.final_asset_id
    asked = (len(bench.llm.requests), bench.asr.calls)
    again = localize.rework(bench.world.session, first, mode="voiceover", speed=1.1)
    bench.world.session.commit()
    assert (again.state, again.stage, again.revision) == (State.WAITING, Stage.QUEUED, 1)
    assert again.edit_id is None and again.notes == [] and again.reason is None
    done = bench.step()
    # What was heard and written is used again; only the voice is new work.
    assert (len(bench.llm.requests), bench.asr.calls) == asked
    assert done.edit_id != first_edit and done.edit.request_key == f"loc-{row.id}-over-r1"
    recipe = load_recipe(done.edit.recipe.body)
    assert recipe.speed == 1.1 and recipe.audio.voice.mode == "track"
    bench.render()
    ready = bench.fresh(row.id)
    assert ready.state == State.READY, ready.error
    # A new final; the one made before is still there for a person to keep or reject.
    assert ready.edit.final_asset_id != first_final
    assert bench.world.session.get(MediaAsset, first_final) is not None
    # The same way once more is still its own edit and renders.
    localize.rework(bench.world.session, ready, mode="voiceover", speed=1.1)
    bench.world.session.commit()
    assert bench.step().edit.request_key == f"loc-{row.id}-over-r2"
    bench.render()
    assert bench.fresh(row.id).state == State.READY, bench.fresh(row.id).error


def test_a_rewrite_that_is_not_shorter_is_refused() -> None:
    """Seen on production (2026-12-10): asked three times for a shorter line, the writer gave
    the same one back each time and the video lost its voice."""
    phrases = (Phrase(0, 900, "撑起我们的上半身"), Phrase(1000, 2000, "保持"))
    previous = ("Chống nửa thân trên lên.", "Giữ nguyên.")
    ask = providers.ScriptRequest(
        phrases=phrases, budgets=(21, 30), shorten=(1,), previous=previous
    )
    same = providers.check_script(Script(lines=previous), ask)
    assert same == ["line 1 was not made shorter"]
    assert providers.check_script(Script(lines=("Chống thân trên lên.", "Giữ nguyên.")), ask) == []


def test_lines_that_run_long_are_rewritten_to_a_measured_length(bench: Bench) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    """Shorter words, as near the meaning as fits: the limit comes from how fast the voice
    spoke that very line, and it is asked again while a line still runs long."""

    class Trimmer(FakeWriter):
        def write(self, request):
            if not request.shorten:
                return super().write(request)
            self.requests.append(request)
            # A careless writer: six characters over the limit the first time it is asked.
            over = 6 if sum(bool(r.shorten) for r in self.requests) == 1 else 0
            lines = tuple(
                old[: request.budgets[n - 1] + over] if n in request.shorten else old
                for n, old in enumerate(request.previous, 1)
            )
            return Script(lines=lines)

    bench.llm = Trimmer(lines=["a" * 30 + " " + "b" * 29, "Ngắn thôi nhé"])
    bench.asr.transcript = Transcript(
        "zh", (Phrase(200, 1500, "一"), Phrase(1600, 3400, "二")), 3000, 5000
    )
    bench.ask(seconds=5.0)
    done = bench.step()
    assert done.reason is None and done.stats["shortened"] == 1
    first, second = bench.llm.requests[1], bench.llm.requests[2]
    # 1.3 s of room (the next line starts at 1.6 s, less the gap), 60 ms a character, 1.3 times
    # faster at most, 8 % kept in hand: 26 characters, far below the 60 that were written.
    assert first.budgets[0] == int((1600 - voice.GAP_MS - 200) * 1.3 / 60 * 0.92) == 26
    assert first.budgets[1] == bench.llm.requests[0].budgets[1]  # the other line is left alone
    assert second.shorten == (1,) and second.budgets[0] <= first.budgets[0]
    assert done.stats["rewrite_rounds"] >= 2 and done.stats["fastest"] <= voice.MAX_SPEED
    spoken = done.edit.subtitle_track.body["cues"][0]["text"].replace(" ", "")
    assert len(spoken) <= 26  # (the subtitle breaks the long "word" with a space)
    assert "max_characters" in providers.SHORTEN_NOTE and "meaning" in providers.SHORTEN_NOTE


def test_a_script_that_breaks_the_rules_is_asked_once_more_then_dropped(bench: Bench) -> None:
    bench.llm.bad = 1  # Chinese left in the first answer
    done = bench.step() if bench.ask() else None
    assert done.reason is None and len(bench.llm.requests) == 2
    bench.llm = FakeWriter(bad=5)
    other = bench.ask(seconds=5.0)
    bench.asr.transcript = Transcript("zh", (Phrase(0, 2000, "不同"),), 2000, 5000)
    with bench.world.factory() as session:
        session.get(StudioLocalization, done.id).worker_host = "elsewhere"
        session.commit()
    dropped = bench.step()
    assert dropped.id == other.id and dropped.reason == "script_failed"
    assert len(bench.llm.requests) == 2 and not bench.count(StudioArtifactKind.VOICE_TRACK) > 1


def test_limits_hold_before_money_is_spent(bench: Bench) -> None:
    bench = Bench(bench.world, studio_localization_daily_limit=1)
    first = bench.ask()
    second = bench.ask(seconds=5.0)
    assert bench.claim().id == first.id
    with bench.world.factory() as session:
        session.get(StudioLocalization, first.id).worker_host = "elsewhere"
        session.commit()
    assert bench.claim() is None  # tomorrow
    assert localize.waiting_for_tomorrow(bench.world.session, first.organization_id, 1)
    assert bench.fresh(second.id).state == State.WAITING
    # More than one video is meant to cost: nothing is paid for until a person approves the
    # estimate (owner, 2026-12-14).
    costly = Bench(bench.world, studio_localization_max_cost_micro_usd=1000)
    costly.llm = FakeWriter(tokens=(100_000, 5_000))
    asked = costly.step()
    assert asked.id == second.id and asked.state == State.AWAITING_APPROVAL
    assert not costly.llm.requests and not costly.tts.spoken and asked.cost_micro_usd == 0
    assert asked.attempt == 1 and asked.error is None
    estimate = asked.stats["cost_estimate_micro_usd"]
    assert estimate == providers.estimate_script_micro_usd(2, 2.0, 10.0, look=True) == 32_850
    assert costly.claim() is None  # it waits for a person, not for a worker
    with costly.world.factory() as session:
        row = session.get(StudioLocalization, asked.id)
        shown = localize.response(session, costly.settings, row)
        assert shown["notices"] == [
            {
                "code": "cost_approval",
                "cost_micro_usd": 0,
                "estimate_micro_usd": 32_850,
                "limit_micro_usd": 1000,
                "stop_micro_usd": 5_000_000,
            }
        ]
        localize.approve_cost(session, costly.settings, row, None)
        session.commit()
    approved = costly.fresh(asked.id)
    assert approved.state == State.WAITING and approved.attempt == 0
    assert approved.cost_approved_micro_usd == 49_275  # the estimate and half again
    done = costly.step()
    assert done.reason is None and costly.tts.spoken and done.cost_micro_usd == 250_000
    assert done.notes[0] == "Cost 0.25 USD: over the 0.00 USD of one video"
    with costly.world.factory() as session:
        shown = localize.response(
            session, costly.settings, session.get(StudioLocalization, done.id)
        )
    assert shown["notices"] == [
        {"code": "over_cost_limit", "cost_micro_usd": 250_000, "limit_micro_usd": 1000}
    ]
    assert shown["cost_estimate_micro_usd"] == 32_850
    assert shown["cost_approved_micro_usd"] == 49_275


def test_approval_is_for_what_waits_and_never_above_the_servers_stop(bench: Bench) -> None:
    bench = Bench(
        bench.world,
        studio_localization_max_cost_micro_usd=1000,
        studio_localization_stop_cost_micro_usd=20_000,
    )
    row = bench.ask()
    with bench.world.factory() as session, pytest.raises(localize.ApprovalRefused) as early:
        localize.approve_cost(
            session, bench.settings, session.get(StudioLocalization, row.id), None
        )
    assert early.value.code == "not_awaiting_approval"

    asked = bench.step()
    assert asked.state == State.AWAITING_APPROVAL
    with bench.world.factory() as session, pytest.raises(localize.ApprovalRefused) as over:
        localize.approve_cost(
            session, bench.settings, session.get(StudioLocalization, row.id), None
        )
    assert over.value.code == "over_server_stop"
    with bench.world.factory() as session, pytest.raises(localize.ApprovalRefused) as still:
        localize.approve_cost(
            session,
            bench.settings,
            session.get(StudioLocalization, row.id),
            None,
            any_cost=True,
        )
    assert still.value.code == "over_server_stop"

    # Saying no is cancelling: it can be asked for again later.
    with bench.world.factory() as session:
        localize.cancel(session, session.get(StudioLocalization, row.id))
        session.commit()
    assert bench.fresh(row.id).state == State.CANCELLED


def test_whatever_it_costs_is_the_servers_stop_and_is_not_asked_about_again(bench: Bench) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    """Owner, 2026-12-14: a person may agree to a video at any cost; the stop stays 5 USD."""
    bench = Bench(bench.world, studio_localization_max_cost_micro_usd=1000)
    in_place(bench)
    bench.llm = FakeWriter(
        lines=["Đây là một câu rất dài không thể nói kịp trong thời gian của nó", "Ngắn gọn"],
        tokens=(15_000, 500),
    )
    row = bench.ask()
    assert bench.step().state == State.AWAITING_APPROVAL
    with bench.world.factory() as session:
        asked = session.get(StudioLocalization, row.id)
        shown = localize.response(session, bench.settings, asked)
        assert shown["notices"][0]["stop_micro_usd"] == 5_000_000
        localize.approve_cost(session, bench.settings, asked, None, any_cost=True)
        session.commit()
    assert bench.fresh(row.id).cost_approved_micro_usd == 5_000_000

    # The estimate and half again would have asked a second time at the rewrite; this does not.
    done = bench.step()
    assert done.state == State.PROCESSING and done.edit_id is not None
    assert done.cost_micro_usd == 70_000 > 49_275
    assert [bool(r.shorten) for r in bench.llm.requests] == [False, True]

    # With no stop on the server, whatever means whatever.
    free = Bench(
        bench.world,
        studio_localization_max_cost_micro_usd=1000,
        studio_localization_stop_cost_micro_usd=0,
    )
    other = free.ask(seconds=5.0)
    assert free.step().state == State.AWAITING_APPROVAL
    with free.world.factory() as session:
        waiting = session.get(StudioLocalization, other.id)
        assert (
            localize.response(session, free.settings, waiting)["notices"][0]["stop_micro_usd"]
            is None
        )
        localize.approve_cost(session, free.settings, waiting, None, any_cost=True)
        session.commit()
    assert free.fresh(other.id).cost_approved_micro_usd == localize.NO_CEILING_MICRO_USD


def test_ticked_at_the_start_it_runs_to_the_end_without_asking(bench: Bench) -> None:
    """Owner, 2026-12-14: the choice is made when the video is asked for, not halfway."""
    bench = Bench(bench.world, studio_localization_max_cost_micro_usd=1000)
    bench.llm = FakeWriter(tokens=(100_000, 5_000))
    row = bench.ask(any_cost=True)
    assert row.cost_approved_micro_usd == 5_000_000 and row.cost_approved_at is not None

    done = bench.step()

    assert done.state == State.PROCESSING and done.edit_id is not None
    assert done.cost_micro_usd == 250_000 and bench.tts.spoken
    with bench.world.factory() as session:
        shown = localize.response(session, bench.settings, session.get(StudioLocalization, row.id))
    assert shown["any_cost"] is True
    assert [n["code"] for n in shown["notices"]] == ["over_cost_limit"]  # told, as every video is

    # Asked for without the tick, the same video stops to ask.
    plain = bench.ask(seconds=5.0)
    assert plain.cost_approved_micro_usd is None
    assert bench.step().state == State.AWAITING_APPROVAL


def test_a_rework_answers_the_cost_question_again(bench: Bench) -> None:
    row = bench.ask(any_cost=True)
    bench.step()
    bench.render()
    ready = bench.fresh(row.id)
    assert ready.state == State.READY and ready.cost_approved_micro_usd == 5_000_000

    # Not ticked this time: back to the limit of one video, over all its revisions.
    localize.rework(bench.world.session, ready, mode="dub", settings=bench.settings)
    bench.world.session.commit()
    again = bench.fresh(row.id)
    assert again.cost_approved_micro_usd is None and again.cost_approved_at is None
    spent = again.cost_micro_usd
    bench.step()
    bench.render()

    localize.rework(
        bench.world.session,
        bench.fresh(row.id),
        mode="voiceover",
        any_cost=True,
        settings=bench.settings,
    )
    bench.world.session.commit()
    ticked = bench.fresh(row.id)
    assert ticked.cost_approved_micro_usd == 5_000_000 and ticked.revision == 2
    assert ticked.cost_micro_usd >= spent  # what the earlier revisions cost stays on it


def test_videos_localized_by_themselves_follow_the_organizations_switch(bench: Bench) -> None:
    world = bench.world
    world.organization.auto_localization_enabled = True
    world.session.commit()
    first = world.source()
    assert localize.on_import(world.session, bench.settings, first)
    world.organization.auto_localization_any_cost = True
    world.session.commit()
    second = world.source(seconds=5.0)
    assert localize.on_import(world.session, bench.settings, second)
    world.session.commit()

    approved = {
        row.source_asset_id: row.cost_approved_micro_usd
        for row in world.session.scalars(select(StudioLocalization))
    }
    assert approved == {first.id: None, second.id: 5_000_000}


def test_the_costs_of_a_day_and_a_month_are_read_from_what_was_paid(bench: Bench) -> None:
    from affilio.modules.studio import costs

    bench.llm = FakeWriter(tokens=(10_000, 1_000))  # 30,000 micro-USD a script
    cheap = bench.ask()
    bench.step()
    dear = bench.ask(seconds=5.0)
    bench.step()
    session = bench.world.session
    # The second video's script was paid for 40 days ago, in another month.
    session.execute(
        update(StudioProviderCall)
        .where(StudioProviderCall.localization_id == dear.id)
        .values(created_at=func.now() - timedelta(days=40))
    )
    session.commit()
    organization = bench.world.organization
    organization.timezone = "Asia/Ho_Chi_Minh"
    session.commit()

    summary = costs.summary(session, organization, bench.settings)

    assert summary["timezone"] == "Asia/Ho_Chi_Minh"
    assert summary["today_micro_usd"] == summary["month_micro_usd"] == 30_000
    assert (summary["month_videos"], summary["month_average_micro_usd"]) == (1, 30_000)
    assert len(summary["days"]) == 30 and summary["days"][-1]["day"] == summary["today"]
    assert summary["days"][-1] == {"day": summary["today"], "cost_micro_usd": 30_000, "videos": 1}
    assert sum(d["cost_micro_usd"] for d in summary["days"]) == 30_000  # 40 days ago is outside
    assert [(v["localization_id"], v["month_micro_usd"]) for v in summary["top"]] == [
        (cheap.id, 30_000)
    ]
    assert summary["limit_micro_usd"] == 200_000 and summary["stop_micro_usd"] == 5_000_000
    assert summary["awaiting_approval"] == 0

    # Nothing paid for: zeros, and no average rather than a made-up one.
    session.execute(update(StudioProviderCall).values(cost_micro_usd=0))
    session.commit()
    empty = costs.summary(session, organization, bench.settings)
    assert (empty["month_micro_usd"], empty["month_average_micro_usd"], empty["top"]) == (
        0,
        None,
        [],
    )


def test_a_rewrite_that_would_pass_the_limit_asks_first(bench: Bench) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    """The estimate was under the limit, the rewrites take it over: asked then, with what was
    written and spoken kept."""
    bench = Bench(bench.world, studio_localization_max_cost_micro_usd=40_000)
    in_place(bench)
    bench.llm = FakeWriter(
        lines=["Đây là một câu rất dài không thể nói kịp trong thời gian của nó", "Ngắn gọn"],
        tokens=(15_000, 500),  # 35,000 micro-USD: the first script fits, a second does not
    )
    row = bench.ask()

    asked = bench.step()

    assert asked.state == State.AWAITING_APPROVAL and asked.cost_micro_usd == 35_000
    assert len(bench.llm.requests) == 1 and bench.tts.spoken
    assert asked.stats["cost_estimate_micro_usd"] >= 35_000 + 8_740
    spoken = len(bench.tts.spoken)
    with bench.world.factory() as session:
        localize.approve_cost(
            session, bench.settings, session.get(StudioLocalization, row.id), None
        )
        session.commit()
    done = bench.step()
    assert done.state == State.PROCESSING and done.edit_id is not None
    assert [bool(r.shorten) for r in bench.llm.requests] == [False, True]  # the script was kept
    assert len(bench.tts.spoken) == spoken + 1  # only the rewritten line was spoken again


def test_the_estimate_follows_what_was_measured() -> None:
    """Eight first requests on production, 25 to 193 phrases: within a quarter of each."""
    measured = {25: 16_118, 26: 17_322, 99: 40_528, 103: 36_610, 193: 69_020}
    for phrases, cost in measured.items():
        estimate = providers.estimate_request_micro_usd(phrases, 2.0, 10.0)
        assert abs(estimate - cost) / cost < 0.25, (phrases, estimate, cost)
    # A long video: every part, and the rewrites that usually follow.
    long = providers.estimate_script_micro_usd(1200, 2.0, 10.0, look=True)
    assert 1_000_000 < long < 1_200_000


def test_a_video_that_runs_away_is_stopped_before_more_is_paid(bench: Bench) -> None:
    bench = Bench(bench.world, studio_localization_stop_cost_micro_usd=1000)
    bench.llm = FakeWriter(tokens=(100_000, 5_000))
    bench.ask()

    done = bench.step()

    assert done.reason == "over_budget" and not bench.tts.spoken
    assert "Stopped at 0.00 USD" in done.notes[0]
    assert len(bench.llm.requests) == 1  # the script that passed the stop was the last paid for


def test_a_long_video_is_scripted_and_mixed_in_parts(bench: Bench, monkeypatch) -> None:
    """Seen on production (2026-12-14): 47 minutes, cut at 400 phrases and then refused."""
    monkeypatch.setattr(providers, "SCRIPT_PART", 3)
    monkeypatch.setattr(localize.voice, "MAX_LINES", 4)
    monkeypatch.setattr(localize.voice, "MIX_PART", 2)
    phrases = tuple(Phrase(n * 1000, n * 1000 + 800, f"第{n}句") for n in range(8))
    bench.asr = FakeTranscriber(
        Transcript(language="zh", phrases=phrases, speech_ms=6400, duration_ms=9000)
    )
    bench.ask(seconds=9.0)

    done = bench.step()

    assert done.reason is None and done.edit_id is not None
    assert [len(r.phrases) for r in bench.llm.requests] == [3, 3, 2]
    assert [bool(r.frames_jpeg) for r in bench.llm.requests] == [True, False, False]
    assert done.stats["lines"] == 8 and done.stats["script_parts"] == 3
    assert done.stats["voice_parts"] == 4
    assert done.notes[0].startswith("A long video:") and "8 phrases" in done.notes[0]
    assert len(bench.calls("script")) == 3 and bench.count(StudioArtifactKind.SCRIPT) >= 3
    with bench.world.factory() as session:
        shown = localize.response(session, bench.settings, session.get(StudioLocalization, done.id))
    assert {"code": "long_video", "parts": 3, "phrases": 8, "duration_ms": 9000} in shown["notices"]
    # A second run asks the writer nothing: each part was kept.
    asked = len(bench.llm.requests)
    bench.render()
    assert bench.fresh(done.id).state == State.READY and len(bench.llm.requests) == asked


def test_only_the_parts_with_long_lines_are_rewritten(bench: Bench, monkeypatch) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    monkeypatch.setattr(providers, "SCRIPT_PART", 2)
    phrases = tuple(Phrase(n * 1000, n * 1000 + 800, f"第{n}句") for n in range(4))
    bench.asr = FakeTranscriber(
        Transcript(language="zh", phrases=phrases, speech_ms=3200, duration_ms=5000)
    )
    # Line 4 cannot be said in its second at any speed; the others fit.
    bench.llm = FakeWriter(lines=None)
    bench.llm.lines = None
    long_line = "Một câu nói dài hơn nhiều so với chỗ của nó trong video này"
    original = bench.llm.write

    def write(request):
        script = original(request)
        if not request.shorten and len(bench.llm.requests) == 2:
            return dataclasses.replace(script, lines=(script.lines[0], long_line))
        return script

    bench.llm.write = write
    bench.ask(seconds=5.0)

    bench.step()

    shorter = [r for r in bench.llm.requests if r.shorten]
    assert shorter and all(len(r.phrases) == 2 and r.shorten == (2,) for r in shorter)
    assert all(r.previous[1] != "" and r.phrases[0].start_ms == 2000 for r in shorter)


def test_trailing_silence_does_not_make_a_budget_the_server_refuses() -> None:
    last = Phrase(933_280, 935_560, "最后一句")
    room = 2_806_552 - last.start_ms  # half an hour of music after the last word

    assert providers.budget_for(last, room, 1.3) == providers.MAX_BUDGET
    ask = s.ScriptAsk(
        worker_id="w", attempt=1, phrases=[(0, 1, "a")], budgets=[providers.MAX_BUDGET]
    )
    assert ask.budgets == [2000]
    with pytest.raises(ValueError):
        s.ScriptAsk(worker_id="w", attempt=1, phrases=[(0, 1, "a")], budgets=[2001])
    assert providers.SCRIPT_PART <= providers.MAX_ASK_PHRASES == 400


def test_a_malformed_request_is_reported_as_what_the_server_said(bench: Bench) -> None:
    """The server answers 422 with a list of fields; the worker used to crash reading it."""

    class Answer:
        status_code = 422

        def json(self):
            return {
                "error": {
                    "code": "validation_error",
                    "message": "Request validation failed",
                    "details": [{"loc": ["body", "budgets", 399], "msg": "too big", "type": "x"}],
                }
            }

    settings = bench.settings.model_copy(
        update={"studio_api_url": "http://server", "studio_api_key": SecretStr("afk_test")}
    )
    writer = providers.ApiScriptWriter(settings, lambda *a, **k: Answer())
    ask = providers.ScriptRequest(
        phrases=(Phrase(0, 800, "你好"),), budgets=(20,), job=("row", "worker", 1)
    )

    with pytest.raises(ProviderError) as caught:
        writer.write(ask)

    assert caught.value.code == "validation_error" and caught.value.retry is False
    assert caught.value.message == "Request validation failed: body.budgets.399 too big"


def test_cancel_and_retry(bench: Bench) -> None:
    row = bench.ask()
    assert localize.cancel(bench.world.session, row).state == State.CANCELLED
    bench.world.session.commit()
    assert bench.claim() is None
    assert localize.retry(bench.world.session, row).state == State.WAITING
    bench.world.session.commit()

    def stop(stage) -> None:
        if stage == Stage.TRANSCRIBED:
            with bench.world.factory() as session:
                localize.cancel(session, session.get(StudioLocalization, row.id))
                session.commit()

    done = bench.step(after_stage=stop)
    assert done.state == State.CANCELLED and done.edit_id is None and not bench.tts.spoken


# ------------------------------------------------------------------------ small pieces


def test_a_window_of_speech_comes_back_as_no_more_than_could_be_said() -> None:
    from affilio.modules.studio import providers_local

    # 0.6 s of noise answered with 448 tokens of "G-g-g-g" took the whole GPU (production,
    # 2026-12-11): a window is bounded by its length, and a video with next to no speech is
    # not transcribed at all.
    assert providers_local.token_cap(0.6) == 31
    assert providers_local.token_cap(10) == 144
    assert providers_local.token_cap(28) == 360
    assert providers_local.token_cap(600) == 440  # never past the model's own limit
    assert providers_local.MIN_SPEECH_MS == 1500
    body = Path(providers_local.__file__).read_text()
    assert "if speech_ms < MIN_SPEECH_MS:" in body
    # The card is freed after every window, and after a failure (the two `free()` in
    # `recognise`, tested with a recogniser that runs out of memory).
    assert body.count("torch.cuda.empty_cache") >= 2 and body.count("free()") >= 2


def test_recognised_phrases_are_made_safe_to_build_on() -> None:
    speech = [(1000, 2500), (5000, 6000), (9000, 9800)]
    raw = [
        Phrase(0, 2300, "起步早"),  # starts a second before the speech
        Phrase(4000, 18_000, "丢丢"),  # two characters stretched over 14 s
        Phrase(5900, 5950, " 快 "),  # overlaps the one before, almost no length
        Phrase(9000, 9800, "   "),  # nothing
    ]
    tidy = providers.tidy_phrases(raw, speech, duration_ms=10_000)
    assert [(p.start_ms, p.end_ms, p.text) for p in tidy] == [
        (1000, 2300, "起步早"),
        (5000, 5900, "丢丢"),
        (5900, 6100, "快"),
    ]
    assert all(a.end_ms <= b.start_ms for a, b in itertools.pairwise(tidy))
    # A phrase spoken across a short pause keeps both stretches of speech (as measured on a
    # real source, where snapping to one stretch cut a 9 s sentence down to 1.8 s).
    across = providers.tidy_phrases(
        [Phrase(900, 6200, "二十个深蹲撑过去三十个登山跑")], speech, 10_000
    )
    assert [(p.start_ms, p.end_ms) for p in across] == [(1000, 6000)]
    words = [(0, 300, "你"), (300, 600, "好"), (1200, 1500, "再"), (1500, 1800, "见")]
    assert [p.text for p in phrases_from_words(words)] == ["你好", "再见"]
    # The recogniser's Chinese "words" are short phrases already: they are not glued together.
    spoken = [
        (2090, 3530, "二十个深蹲撑过去"),
        (3650, 5810, "三十个登山跑冲过去"),
        (6030, 7910, "四十个开合跳"),
    ]
    assert [(p.start_ms, p.text) for p in phrases_from_words(spoken)] == [
        (2090, "二十个深蹲撑过去"),
        (3650, "三十个登山跑冲过去"),
        (6030, "四十个开合跳"),
    ]
    assert [p.text for p in phrases_from_words([(0, 200, "hello"), (220, 400, "world")])] == [
        "hello world"
    ]
    assert providers.language_of("二十个深蹲撑过去 ok") == "zh"
    assert providers.language_of("Bắt đầu từ mười cái chống đẩy") == "vi"
    assert providers.language_of("hello world") is None and providers.language_of("123 !") is None


def test_spoken_lines_become_cues_that_fit_the_screen() -> None:
    style = load_recipe({"schema_version": 1, "engine": "translate-reel@1"}).subtitles
    short = localize.subtitle_cues("Xin chào các bạn", 1000, 3000, style)
    assert short == [{"start_ms": 1000, "end_ms": 3000, "text": "Xin chào các bạn"}]
    long = "Đây chính là bài tập kim tự tháp của bạn, một vòng thôi là đủ thở dốc rồi đấy nhé"
    cues = localize.subtitle_cues(long, 0, 6000, style)
    assert len(cues) == 2 and " ".join(c["text"] for c in cues) == long
    assert cues[0]["start_ms"] == 0 and cues[-1]["end_ms"] == 6000
    assert cues[0]["end_ms"] == cues[1]["start_ms"]
    # One character over the screen (seen in the first real run): two even cues, no orphan.
    over = localize.subtitle_cues("Một vòng là tim phổi hoạt động hết công suất.", 0, 2000, style)
    assert [c["text"] for c in over] == ["Một vòng là tim phổi", "hoạt động hết công suất."]
    assert min(c["end_ms"] - c["start_ms"] for c in over) > 700
    odd = localize.subtitle_cues("xem tại " + "w" * 50, 0, 3000, style)  # a word wider than a line
    assert all(len(w) <= style.max_chars_per_line for c in odd for w in c["text"].split(" "))
    assert "".join(c["text"] for c in odd).replace(" ", "").count("w") == 50
    track = localize.subtitle_track([long, "Hết"], [(0, 6000), (5000, 7000)], style, 6500)
    assert [c.start_ms for c in track.cues][-1] >= 6000 and track.cues[-1].end_ms == 6500
    from affilio.modules.studio import subtitles

    assert subtitles.layout_problems(track, style) == []


def test_the_script_is_checked_like_anyones() -> None:
    ask = providers.ScriptRequest(phrases=ZH.phrases, budgets=(20, 20))
    assert providers.check_script(Script(lines=("Một", "Hai")), ask) == []
    assert "1 lines for 2" in providers.check_script(Script(lines=("Một",)), ask)[0]
    problems = providers.check_script(Script(lines=(" ", "含有中文")), ask)
    assert "line 1 is empty" in problems and "line 2 still has Chinese in it" in problems
    assert providers.budget_for(Phrase(0, 1000, "x"), 1000, 1.3) == 22
    content = providers.script_user_content(ask)
    assert content[-1]["type"] == "text" and '"max_characters": 20' in content[-1]["text"]
    lines = providers.script_schema(2)["properties"]["lines"]
    assert "Exactly 2 lines" in lines["description"] and "maxItems" not in lines
    with pytest.raises(ProviderError):
        providers.parse_script("not json")
    assert edits.wants_voice(
        load_recipe(
            {
                "schema_version": 2,
                "engine": "translate-reel@2",
                "audio": {"voice": {"mode": "track"}},
            }
        )
    )


# ------------------------------------------------------------ the PC's own account


def test_the_restricted_account_can_localize_and_nothing_more(bench: Bench, restricted) -> None:  # noqa: F811
    from sqlalchemy import text
    from sqlalchemy.exc import ProgrammingError
    from sqlalchemy.orm import sessionmaker

    row = bench.ask()
    bench.world.factory = sessionmaker(bind=restricted, autoflush=False, expire_on_commit=False)
    done = bench.step()
    assert (done.stage, done.error) == (Stage.REQUESTED, None)
    assert done.edit_id is not None and bench.count(StudioArtifactKind.VOICE_TRACK) == 1
    with bench.world.factory() as session:  # and it may settle what its renders finished
        assert localize.sync_edits(session) == 0
        session.commit()

    def denied(sql: str) -> None:
        with restricted.connect() as connection, pytest.raises(ProgrammingError) as caught:
            connection.execute(text(sql))
        assert "permission denied" in str(caught.value)

    denied("SELECT 1 FROM organizations")
    denied("UPDATE organizations SET auto_localization_enabled = true")
    denied("INSERT INTO studio_localizations DEFAULT VALUES")
    denied("UPDATE studio_localizations SET source_asset_id = source_asset_id")
    denied("UPDATE studio_localizations SET cancel_requested = false")
    denied("DELETE FROM studio_provider_calls")
    denied("UPDATE studio_edits SET final_asset_id = NULL")
    denied("DELETE FROM studio_edits")
    assert row.id == done.id


# ---------------------------------------------------------------------------------- API


def test_an_admin_approves_the_estimate_and_an_editor_may_not(
    bench: Bench, monkeypatch, media_dirs
) -> None:
    from fastapi.testclient import TestClient

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.core.enums import MembershipRole
    from affilio.db.session import dispose_engine
    from affilio.modules.identity.models import AuditEvent
    from tests.auth_helpers import sign_in
    from tests.engine_helpers import engine_env

    costly = Bench(bench.world, studio_localization_max_cost_micro_usd=1000)
    row = costly.ask()
    assert costly.step().state == State.AWAITING_APPROVAL
    world = bench.world
    engine_env(monkeypatch, media_dirs, world.organization)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(world.sources))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(world.studio))
    monkeypatch.setenv("STUDIO_LOCALIZATION_MAX_COST_MICRO_USD", "1000")
    get_settings.cache_clear()
    url = f"/api/v1/studio/localizations/{row.id}"
    try:
        with TestClient(create_app(), raise_server_exceptions=False) as api:
            sign_in(api, world.session, world.organization, role=MembershipRole.EDITOR)
            shown = api.get(url).json()
            assert shown["state"] == "awaiting_approval"
            assert shown["cost_estimate_micro_usd"] == 32_850
            assert shown["notices"][0]["code"] == "cost_approval"
            assert api.post(f"{url}/approve-cost").status_code == 403
            listed = api.get(
                "/api/v1/studio/localizations",
                params={"workspace_id": str(world.shop.id), "attention_only": True},
            ).json()
            assert [item["id"] for item in listed] == [str(row.id)]  # it needs someone

            assert api.get("/api/v1/studio/costs").status_code == 403

            sign_in(api, world.session, world.organization, role=MembershipRole.ADMIN)
            costs_now = api.get("/api/v1/studio/costs")
            assert costs_now.status_code == 200, costs_now.text
            assert costs_now.json()["awaiting_approval"] == 1
            assert len(costs_now.json()["days"]) == 30
            switches = api.put(
                "/api/v1/autopilot/switches", json={"auto_localization_any_cost": True}
            ).json()
            assert switches["auto_localization_any_cost"] is True
            assert switches["localization_cost_limit_micro_usd"] == 1000
            assert switches["localization_cost_stop_micro_usd"] == 5_000_000
            other = world.source(seconds=5.0)
            ticked = api.post(
                "/api/v1/studio/localizations",
                json={"source_ids": [str(other.id)], "any_cost": True},
            )
            assert ticked.status_code == 200, ticked.text
            assert ticked.json()[0]["any_cost"] is True
            approved = api.post(f"{url}/approve-cost")
            assert approved.status_code == 200, approved.text
            assert approved.json()["state"] == "waiting"
            assert approved.json()["cost_approved_micro_usd"] == 49_275
            assert approved.json()["notices"] == []
            assert api.post(f"{url}/approve-cost", json={"any": 1}).status_code == 422
            again = api.post(f"{url}/approve-cost", json={"any_cost": True})
            assert again.status_code == 409
            assert again.json()["error"]["details"]["code"] == "not_awaiting_approval"
        world.session.expire_all()
        event = world.session.scalars(
            select(AuditEvent).where(AuditEvent.action == "studio.localization_cost_approved")
        ).one()
        assert event.data == {
            "estimate_micro_usd": 32_850,
            "approved_micro_usd": 49_275,
            "any_cost": False,
        }
        assert costly.fresh(row.id).cost_approved_by_user_id is not None
    finally:
        dispose_engine()
        get_settings.cache_clear()


def test_api_shows_states_and_admins_ask_for_existing_sources(
    bench: Bench, monkeypatch, media_dirs
) -> None:
    from fastapi.testclient import TestClient

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.core.enums import MembershipRole
    from affilio.db.session import dispose_engine
    from tests.auth_helpers import sign_in
    from tests.engine_helpers import engine_env

    world = bench.world
    source = world.source()
    engine_env(monkeypatch, media_dirs, world.organization)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(world.sources))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(world.studio))
    monkeypatch.setenv("STUDIO_AUTO_LOCALIZATION_ENABLED", "true")
    get_settings.cache_clear()
    try:
        with TestClient(create_app(), raise_server_exceptions=False) as api:
            sign_in(api, world.session, world.organization, role=MembershipRole.ADMIN)
            switches = api.get("/api/v1/autopilot/switches").json()
            assert switches["auto_localization"] is False and switches["auto_localization_allowed"]
            on = api.put("/api/v1/autopilot/switches", json={"auto_localization": True})
            assert on.status_code == 200 and on.json()["auto_localization"] is True
            base = "/api/v1/studio/localizations"
            listed = api.get(base, params={"workspace_id": str(world.shop.id)})
            assert listed.json() == []  # the switch alone starts nothing for old sources
            made = api.post(base, json={"source_ids": [str(source.id)]})
            assert made.status_code == 200, made.text
            [row] = made.json()
            assert (row["state"], row["stage"], row["final_asset_id"]) == (
                "waiting",
                "queued",
                None,
            )
            assert (
                api.post(base, json={"source_ids": [str(source.id)]}).json()[0]["id"] == row["id"]
            )
            assert row["source_title"] and row["source_seconds"] == pytest.approx(4.0, abs=0.2)
            # The library says where each video's Vietnamese version stands.
            library = api.get(
                "/api/v1/studio/reup/sources", params={"workspace_id": str(world.shop.id)}
            ).json()
            assert [i["localization_state"] for i in library["items"]] == ["waiting"]
            one = api.get(f"{base}/{row['id']}").json()
            assert one["calls"] == [] and one["cost_micro_usd"] == 0
            assert api.post(f"{base}/{row['id']}/cancel").json()["state"] == "cancelled"
            assert api.post(f"{base}/{row['id']}/retry").json()["state"] == "waiting"
            # Asked without options: the voice-over at the source's speed.
            assert (row["mode"], row["speed"], row["revision"]) == ("voiceover", 1.0, 0)
            # Only what is finished can be made again; then the way is the one given.
            rework = api.post(f"{base}/{row['id']}/rework", json={"mode": "dub"})
            assert rework.status_code == 409, rework.text
            assert api.post(f"{base}/{row['id']}/cancel").json()["state"] == "cancelled"
            rework = api.post(f"{base}/{row['id']}/rework", json={"mode": "dub", "speed": 1.2})
            assert rework.status_code == 200, rework.text
            again = rework.json()
            assert (again["state"], again["mode"], again["speed"], again["revision"]) == (
                "waiting",
                "dub",
                1.2,
                1,
            )
            bad = api.post(f"{base}/{row['id']}/rework", json={"mode": "dub", "speed": 9})
            assert bad.status_code == 422
            attention = api.get(
                base, params={"workspace_id": str(world.shop.id), "attention_only": True}
            )
            assert attention.json() == []
            assert api.post(base, json={"source_ids": []}).status_code == 422
    finally:
        dispose_engine()
        get_settings.cache_clear()


# ------------------------------------------------- the script, written on the server


def test_another_machine_asks_the_server_for_its_script(
    bench: Bench, monkeypatch, media_dirs
) -> None:
    from fastapi.testclient import TestClient
    from pydantic import SecretStr

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.core.enums import CategoryFacet
    from affilio.db.session import dispose_engine
    from affilio.modules.identity import service as identity_service
    from affilio.modules.studio import router as studio_router
    from affilio.modules.taxonomy import service as taxonomy
    from affilio.modules.taxonomy.schemas import CategoryCreate
    from tests.engine_helpers import engine_env

    world = bench.world
    types = taxonomy.create_category(
        world.session,
        world.organization.id,
        CategoryCreate(name="Content type", facet=CategoryFacet.CONTENT_TYPE),
    )
    taxonomy.create_category(
        world.session, world.organization.id, CategoryCreate(name="Tutorial", parent_id=types.id)
    )
    row = bench.ask()
    bench.ocr.on_screen = [("动作一：准备姿势", 15, 10, 85, 18)]
    engine_env(monkeypatch, media_dirs, world.organization)
    get_settings.cache_clear()
    _, secret = identity_service.create_api_key(
        world.session, world.organization, name="pc", scopes=["studio:register"], created_by=None
    )
    world.session.commit()
    server_writer = FakeWriter()  # stands in for Claude, on the server
    plain_write = server_writer.write
    # It names the video, as the real writer does: the name has to cross the wire too.
    server_writer.write = lambda request: dataclasses.replace(
        plain_write(request), title="Bài tập buổi sáng"
    )
    app = create_app()
    app.dependency_overrides[studio_router.get_script_writer] = lambda: server_writer
    try:
        with TestClient(app, raise_server_exceptions=False) as server:
            pc = bench.settings.model_copy(
                update={"studio_api_url": "http://affilio", "studio_api_key": SecretStr(secret)}
            )
            bench.llm = providers.ApiScriptWriter(
                pc, lambda url, **kw: server.post(url.removeprefix("http://affilio"), **kw)
            )
            done = bench.step()
            assert (done.stage, done.error) == (Stage.REQUESTED, None)
            # The server's writer got the same request the worker built, frames included.
            [asked] = server_writer.requests
            assert [p.text for p in asked.phrases] == [p.text for p in ZH.phrases]
            # The worker may not read the category tree: the server added the content types.
            assert asked.content_types == ("Tutorial",)
            assert len(asked.frames_jpeg) == 3 and asked.frames_jpeg[0][:2] == b"\xff\xd8"
            # Tokens came back and were costed by the worker: the script and the look.
            assert done.cost_micro_usd == 5500
            assert done.stats["title_vi"] == "Bài tập buổi sáng"  # it came through the API
            [looked] = server_writer.looks
            assert [p.samples for p in looked.places] == [("动作一：准备姿势",)]
            assert looked.places[0].of == localize.LOOK_FRAMES[0]
            assert looked.frames_jpeg and looked.frames_jpeg[0][:2] == b"\xff\xd8"
            look_url = f"/api/v1/studio/localizations/{row.id}/look"
            place = {"box": [15, 10, 85, 18], "frames": 3, "of": 12, "samples": ["动作"]}
            ask = {"worker_id": "gpu/1/x", "attempt": 1, "places": [place]}
            key = {"Authorization": f"Bearer {secret}"}
            # As the script: only for a localization its worker is running now.
            assert server.post(look_url, json=ask, headers=key).status_code == 409
            assert server.post(look_url, json=ask).status_code == 401
            none = server.post(look_url, json={**ask, "places": []}, headers=key)
            assert none.status_code == 422
            [call] = bench.calls("script")
            assert (call.provider, call.status.value) == ("affilio-api", "succeeded")
            # The key writes scripts only for a localization its worker is running now.
            url = f"/api/v1/studio/localizations/{row.id}/script"
            body = {
                "worker_id": "gpu/1/x",
                "attempt": 1,
                "phrases": [[0, 900, "你好"]],
                "budgets": [20],
            }
            headers = {"Authorization": f"Bearer {secret}"}
            late = server.post(url, json=body, headers=headers)  # its render was asked for
            assert (
                late.status_code == 409
                and late.json()["error"]["details"]["code"] == "not_your_localization"
            )
            assert server.post(url, json=body).status_code == 401
            other = bench.ask(seconds=5.0)
            url2 = f"/api/v1/studio/localizations/{other.id}/script"
            assert server.post(url2, json=body, headers=headers).status_code == 409  # not claimed
            claimed = bench.claim()
            assert claimed.id == other.id
            stolen = {**body, "worker_id": "someone/1/else"}
            assert server.post(url2, json=stolen, headers=headers).status_code == 409
            assert (
                server.post(url2, json={**body, "budgets": [20, 20]}, headers=headers).status_code
                == 409
            )
            assert server.post(url2, json={**body, "extra": 1}, headers=headers).status_code == 422
            fine = server.post(url2, json=body, headers=headers)
            assert fine.status_code == 200 and fine.json()["lines"] == ["Câu số 1"]
            assert len(server_writer.requests) == 2  # the refusals never reached the writer
            # A provider's failure comes back as one, with whether to try again.
            server_writer.write = lambda _r: (_ for _ in ()).throw(
                ProviderError("script_failed", "down", retry=True)
            )
            down = server.post(url2, json=body, headers=headers)
            assert down.status_code == 409 and down.json()["error"]["details"]["retry"] is True
            with pytest.raises(ProviderError) as caught:
                bench.llm.write(
                    providers.ScriptRequest(ZH.phrases, (20, 20), job=(str(other.id), "gpu/1/x", 1))
                )
            assert caught.value.retry and caught.value.code == "script_failed"
            unreachable = providers.ApiScriptWriter(
                pc, lambda *_a, **_k: (_ for _ in ()).throw(OSError("x"))
            )
            with pytest.raises(ProviderError) as caught:
                unreachable.write(providers.ScriptRequest(ZH.phrases, (20, 20), job=("x", "w", 1)))
            assert caught.value.code == "script_unavailable" and caught.value.retry
    finally:
        dispose_engine()
        get_settings.cache_clear()
    # Which process needs what: a worker elsewhere needs no Anthropic key of its own.
    assert providers.configured(
        pc.model_copy(
            update={"studio_transcriber": "whisper-local", "studio_speaker": "vieneu-local"}
        )
    )
    assert not providers.configured(bench.settings)


def test_one_line_the_writer_will_not_shorten_does_not_cost_the_video_its_voice(
    bench: Bench,
) -> None:
    in_place(bench)  # these lines keep their slots: what is tested is the rewrite
    """Seen on production (2026-12-15): six lines ran long, the writer shortened five and
    left one as it was, the rewrite was refused whole and the video got subtitles only."""

    class Stubborn(FakeWriter):
        def write(self, request: providers.ScriptRequest) -> Script:
            script = super().write(request)
            if not request.shorten:
                return script
            lines = list(script.lines)
            lines[1] = request.previous[1]  # line 2 comes back exactly as it was
            return Script(lines=tuple(lines), input_tokens=1000, output_tokens=200)

    long_line = "x" * 20 + " " + "y" * 39
    bench.llm = Stubborn([long_line, long_line, "Ngắn thôi"])
    bench.asr.transcript = Transcript(
        "zh",
        (Phrase(200, 1500, "一"), Phrase(1600, 2900, "二"), Phrase(3000, 4600, "三")),
        4000,
        5000,
    )
    row = bench.ask(seconds=5.0)
    done = agree(bench, row, [2])  # only the stubborn line is asked about
    assert done.id == row.id and done.reason is None  # not "voice_fallback"
    assert load_recipe(done.edit.recipe.body).audio.voice.mode == "track"
    # The line that was shortened is spoken; the stubborn one is left to its subtitle.
    assert done.stats["shortened"] == 1 and done.stats["unspoken"] == 1
    assert any("left unspoken" in note and "line 2" in note for note in done.notes)
    assert bench.llm.requests[1].shorten == (1, 2)
    assert bench.llm.requests[-1].shorten == (2,)  # asked again for that line alone


def test_a_rewrite_keeps_the_old_words_of_a_line_that_did_not_get_shorter() -> None:
    request = providers.ScriptRequest(
        phrases=(Phrase(0, 1, "一"), Phrase(1, 2, "二")),
        budgets=(10, 10),
        shorten=(1, 2),
        previous=("Câu thứ nhất dài", "Câu thứ hai dài"),
    )
    answer = Script(lines=("Ngắn", "Câu thứ hai rất dài"))
    assert providers.check_script(answer, request) == ["line 2 was not made shorter"]
    kept = providers.keep_unshortened(answer, request)
    assert kept.lines == ("Ngắn", "Câu thứ hai dài")


def test_a_long_line_takes_the_silence_around_it_instead_of_fewer_words(bench: Bench) -> None:
    """Owner, 2026-12-15: "just dub it and let the lines move; it can take the space before
    and the space after". Nothing is rewritten, nothing is left unspoken."""
    # Line 2 needs about 2.8 s at the top speed and has 1.3 s before line 3 begins.
    bench.llm.lines = ["Ngắn", "x" * 20 + " " + "y" * 39, "Ngắn thôi"]
    bench.asr.transcript = Transcript(
        "zh",
        (Phrase(200, 700, "一"), Phrase(1600, 2900, "二"), Phrase(3000, 3600, "三")),
        2400,
        8000,
    )
    row = bench.ask(seconds=8.0)
    done = bench.step()
    assert done.id == row.id and done.reason is None
    assert done.stats["shortened"] == 0 and done.stats["unspoken"] == 0
    assert [r.shorten for r in bench.llm.requests] == [()]  # the writer was asked once
    assert done.stats["moved"] == 2 and done.stats["earliest_ms"] < 0 < done.stats["latest_ms"]
    assert done.stats["latest_ms"] <= bench.settings.studio_voice_max_late_ms
    # The subtitles follow the voice: no cue begins before the one before it ends.
    cues = done.edit.subtitle_track.body["cues"]
    assert [c["start_ms"] for c in cues] == sorted(c["start_ms"] for c in cues)
    assert all(a["end_ms"] <= b["start_ms"] for a, b in pairwise(cues))


def test_the_heavier_measures_are_said_to_the_reviewer(bench: Bench) -> None:
    """A line too long even for the ordinary limits: the lines after it begin later, it is
    spoken faster if that is still not enough, and the reviewer is told. No rewrite."""
    bench.llm.lines = ["x" * 40 + " " + "y" * 59, "Ngắn", "Ngắn thôi"]  # 6 s spoken
    bench.asr.transcript = Transcript(
        "zh",
        (Phrase(1000, 2000, "一"), Phrase(2100, 3000, "二"), Phrase(3100, 4000, "三")),
        2800,
        20_000,
    )
    row = bench.ask(seconds=20.0)
    done = bench.step()
    assert done.id == row.id and done.reason is None
    assert done.stats["voice_step"] in ("later", "faster")
    assert done.stats["shortened"] == 0 and done.stats["unspoken"] == 0
    assert [r.shorten for r in bench.llm.requests] == [()]
    assert voice.MAX_LATE_MS < done.stats["latest_ms"] <= voice.WIDE_LATE_MS
    assert done.stats["fastest"] <= voice.TOP_SPEED
    assert any("To keep every line spoken" in note for note in done.notes)


def test_an_editor_agrees_through_the_api_to_leave_a_line_unspoken(
    bench: Bench, monkeypatch, media_dirs
) -> None:
    from fastapi.testclient import TestClient

    from affilio.app import create_app
    from affilio.core.config import get_settings
    from affilio.core.enums import MembershipRole
    from affilio.db.session import dispose_engine
    from affilio.modules.identity.models import AuditEvent
    from tests.auth_helpers import sign_in
    from tests.engine_helpers import engine_env

    in_place(bench)
    bench.tts.ms_per_char = 3000  # no line can be spoken in its time
    row = bench.ask()
    assert bench.step().state == State.AWAITING_APPROVAL
    world = bench.world
    engine_env(monkeypatch, media_dirs, world.organization)
    monkeypatch.setenv("MEDIA_SOURCES_PATH", str(world.sources))
    monkeypatch.setenv("MEDIA_STUDIO_PATH", str(world.studio))
    get_settings.cache_clear()
    url = f"/api/v1/studio/localizations/{row.id}"
    try:
        with TestClient(create_app(), raise_server_exceptions=False) as api:
            sign_in(api, world.session, world.organization, role=MembershipRole.VIEWER)
            assert api.post(f"{url}/approve-unspoken").status_code == 403
            sign_in(api, world.session, world.organization, role=MembershipRole.EDITOR)
            shown = api.get(url).json()
            [notice] = shown["notices"]
            assert notice["code"] == "lines_approval"
            assert [line["number"] for line in notice["lines"]] == [1, 2]
            assert set(notice["lines"][0]) == {"number", "text", "source", "start_ms", "end_ms"}
            agreed = api.post(f"{url}/approve-unspoken")
            assert agreed.status_code == 200, agreed.text
            assert agreed.json()["state"] == "waiting" and agreed.json()["notices"] == []
            again = api.post(f"{url}/approve-unspoken")
            assert again.status_code == 409
            assert again.json()["error"]["details"]["code"] == "not_awaiting_lines"
        world.session.expire_all()
        event = world.session.scalars(
            select(AuditEvent).where(AuditEvent.action == "studio.localization_unspoken_approved")
        ).one()
        assert event.data == {"lines": [1, 2]}
    finally:
        dispose_engine()
        get_settings.cache_clear()


def test_the_coarser_pass_gets_a_request_of_its_own_when_word_times_do_not_fit() -> None:
    """Production, 2026-12-15: a ten-minute video ran out of GPU memory on word timestamps,
    the fallback asked again with the dictionary the recogniser had already emptied, and the
    video failed three times with "needs a raw key"."""
    from affilio.modules.studio import providers_local

    class FullError(Exception):
        pass

    freed: list[int] = []
    asked: list[object] = []

    def free() -> None:
        freed.append(1)

    def recogniser(clip, *, return_timestamps, generate_kwargs):
        samples = clip.pop("raw")  # as the real one does: it takes the audio out
        clip.pop("sampling_rate")
        asked.append(return_timestamps)
        if return_timestamps == "word":
            raise FullError("CUDA out of memory")
        return {"chunks": [{"timestamp": (0.0, 1.0), "text": "好"}], "samples": len(samples)}

    out = providers_local.recognise(
        recogniser, [0.0] * 16, {"task": "transcribe"}, out_of_memory=FullError, free=free
    )
    assert asked == ["word", True] and out["samples"] == 16 and len(freed) == 1

    def never(clip, *, return_timestamps, generate_kwargs):
        clip.pop("raw")
        raise FullError("CUDA out of memory")

    with pytest.raises(ProviderError) as failed:
        providers_local.recognise(never, [0.0], {}, out_of_memory=FullError, free=free)
    assert failed.value.code == "gpu_out_of_memory" and failed.value.retry
    assert len(freed) == 3  # freed after each failure


def test_the_gpu_is_given_back_between_videos(bench: Bench) -> None:
    """Production, 2026-12-15: an idle worker sat on 15 of 16 GB and the next long video ran
    out of memory. After every video, done or failed, the providers are asked to let go."""
    freed: list[str] = []
    bench.asr.free = lambda: freed.append("asr")
    bench.ask()
    assert bench.step().reason is None and freed == ["asr"]
    bench.asr.error = ProviderError("asr_down", "no GPU", retry=True)
    bench.ask(seconds=6.0)
    bench.step()
    assert freed == ["asr", "asr"]  # after a failure too


def test_no_window_of_speech_is_longer_than_the_recogniser_hears_at_once() -> None:
    """Production, 2026-12-15: ten minutes of talk over music was one stretch of speech with
    no pause; given whole to the recogniser it took the entire GPU, twice."""
    from affilio.modules.studio import providers_local

    rate = providers_local.SAMPLE_RATE
    limit = providers_local.WINDOW_SECONDS * rate
    # Stretches close together share a window, as before.
    assert providers_local.windows_of([(0, 5 * rate), (6 * rate, 20 * rate)]) == [(0, 20 * rate)]
    # Too far apart for one window: two.
    near = providers_local.windows_of([(0, 20 * rate), (25 * rate, 40 * rate)])
    assert near == [(0, 20 * rate), (25 * rate, 40 * rate)]
    # One stretch of ten minutes: cut into pieces, every sample kept, none over the limit.
    long = providers_local.windows_of([(3 * rate, 603 * rate)])
    assert len(long) == 22 and long[0][0] == 3 * rate and long[-1][1] == 603 * rate
    assert all(b - a <= limit for a, b in long)
    assert all(a[1] == b[0] for a, b in pairwise(long))
    # After a long stretch the next short one starts a window of its own or joins the last
    # piece, and still nothing is over the limit.
    mixed = providers_local.windows_of([(0, 70 * rate), (71 * rate, 75 * rate)])
    assert all(b - a <= limit for a, b in mixed) and mixed[-1][1] == 75 * rate
    assert providers_local.windows_of([]) == [] and providers_local.windows_of([(5, 5)]) == []


def test_the_writer_gives_the_video_a_vietnamese_title_and_it_names_the_final(
    bench: Bench,
) -> None:
    """Owner, 2026-12-16: "the caption must have the Vietnamese title of the film"."""
    assert providers.clean_title("  Nhị Đản   cứu Đậu Đậu  #phim ") == "Nhị Đản cứu Đậu Đậu phim"
    assert providers.clean_title("二蛋救豆豆") is None  # still Chinese: no title
    assert providers.clean_title("") is None and providers.clean_title(None) is None
    assert len(providers.clean_title("a" * 300)) == providers.TITLE_MAX
    schema = providers.script_schema(2)
    assert "title" in schema["required"] and schema["properties"]["title"] == {"type": "string"}
    kept = Script.from_json({"lines": ["a"], "title": " Mèo  cam đi giao hàng "})
    assert kept.title == "Mèo cam đi giao hàng" and kept.to_json()["title"] == kept.title
    assert Script.from_json({"lines": ["a"]}).title is None  # a script made before titles

    class Titled(FakeWriter):
        def write(self, request: providers.ScriptRequest) -> Script:
            return dataclasses.replace(super().write(request), title="Nhị Đản cứu Đậu Đậu")

    bench.llm = Titled()
    row = bench.ask()
    done = bench.step()
    assert done.reason is None and done.stats["title_vi"] == "Nhị Đản cứu Đậu Đậu"
    bench.render()
    final = bench.world.session.get(MediaAsset, bench.fresh(row.id).edit.final_asset_id)
    assert final.title == "Nhị Đản cứu Đậu Đậu"  # not the source's name
