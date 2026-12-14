"""AI1: one layer talks to the provider, the server lists the choices, an admin picks per job."""

from __future__ import annotations

import json
from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from affilio.core import llm
from affilio.core.config import Settings
from affilio.core.enums import MembershipRole
from affilio.modules.ai import service
from affilio.modules.ai.models import AiJobChoice
from affilio.modules.autopilot.captions import ClaudeCaptionWriter, _writer_for
from affilio.modules.identity.models import AuditEvent
from affilio.modules.studio import cut_plans
from tests.auth_helpers import sign_in
from tests.autopilot_helpers import autopilot_client

HAIKU = "anthropic:claude-haiku-5-5"
LISTED = f"{HAIKU}@0.10/0.50, anthropic:text-only@1/2!text, openai:gpt-x@1/5"


def _settings(**extra) -> Settings:
    return Settings(anthropic_api_key="k", ai_choices=LISTED, **extra)


# ------------------------------------------------------------------------------ the layer


class FakeMessages:
    def __init__(self, reply=None, error=None) -> None:
        self.reply, self.error, self.kwargs = reply, error, None

    def create(self, **kwargs):
        self.kwargs = kwargs
        if self.error is not None:
            raise self.error
        return self.reply


def _reply(text: str, stop: str = "end_turn", usage=(120, 30)):
    return SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1]),
    )


def _client(messages: FakeMessages) -> llm.AnthropicLlm:
    client = llm.AnthropicLlm(_settings(), timeout=5.0, max_retries=0)
    client.client = SimpleNamespace(beta=SimpleNamespace(messages=messages))
    return client


REQUEST = llm.LlmRequest("be brief", "hello", {"type": "object"}, max_tokens=100)


def test_the_layer_asks_by_schema_and_reports_tokens_and_who_answered():
    messages = FakeMessages(_reply('{"a": 1}'))
    answer = _client(messages).ask("claude-x", REQUEST)
    assert (answer.text, answer.input_tokens, answer.output_tokens) == ('{"a": 1}', 120, 30)
    assert (answer.provider, answer.model, answer.cut_short) == ("anthropic", "claude-x", False)
    sent = messages.kwargs
    assert sent["model"] == "claude-x" and sent["max_tokens"] == 100
    assert sent["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert sent["fallbacks"] == "default"


def test_a_refusal_is_an_error_and_a_short_answer_is_marked():
    with pytest.raises(llm.LlmError) as refused:
        _client(FakeMessages(_reply("", stop="refusal"))).ask("m", REQUEST)
    assert (refused.value.code, refused.value.retry) == ("declined", False)
    assert _client(FakeMessages(_reply("{", stop="max_tokens"))).ask("m", REQUEST).cut_short


def test_a_provider_error_says_whether_to_retry():
    import anthropic
    import httpx2

    request = httpx2.Request("POST", "https://example.invalid")

    def status(code: int) -> anthropic.APIStatusError:
        return anthropic.APIStatusError(
            "x", response=httpx2.Response(code, request=request), body=None
        )

    for code, retry in ((529, True), (429, True), (400, False)):
        with pytest.raises(llm.LlmError) as failed:
            _client(FakeMessages(error=status(code))).ask("m", REQUEST)
        assert (failed.value.code, failed.value.retry) == ("failed", retry)
    with pytest.raises(llm.LlmError) as lost:
        _client(FakeMessages(error=anthropic.APIConnectionError(request=request))).ask("m", REQUEST)
    assert lost.value.retry


def test_no_key_no_adapter():
    with pytest.raises(llm.LlmError) as missing:
        llm.AnthropicLlm(Settings(), timeout=1.0, max_retries=0)
    assert missing.value.code == "not_configured"


# ---------------------------------------------------------------------------- the choices


def test_the_server_lists_its_defaults_and_what_ai_choices_adds():
    listed = llm.choices(_settings())
    # The two models named in settings, then the listed ones; a provider without an adapter
    # or a key (openai here) is not a choice.
    assert list(listed) == [
        "anthropic:claude-opus-5-5",
        "anthropic:claude-sonnet-5-5",
        HAIKU,
        "anthropic:text-only",
    ]
    haiku = listed[HAIKU]
    assert (haiku.input_micro_usd_per_token, haiku.output_micro_usd_per_token) == (0.10, 0.50)
    assert haiku.cost_micro_usd(1_000_000, 100_000) == 150_000
    assert llm.choices(Settings(ai_choices=LISTED)) == {}  # no key: nothing may be used


def test_a_job_that_sends_images_is_not_offered_a_model_without_them():
    assert "anthropic:text-only" not in {c.key for c in llm.choices_for(_settings(), "caption")}
    assert "anthropic:text-only" in {c.key for c in llm.choices_for(_settings(), "cut")}


@pytest.mark.parametrize("bad", ["anthropic:x", "x@1/2", "anthropic:x@1", "anthropic:x@a/b"])
def test_a_malformed_list_stops_the_start(bad):
    with pytest.raises(ValueError):
        Settings(ai_choices=bad)


# ------------------------------------------------------------------------- per organization


@pytest.fixture
def api(monkeypatch, media_dirs, organization, db_session) -> Iterator[TestClient]:
    yield from autopilot_client(
        monkeypatch,
        media_dirs,
        organization,
        db_session,
        ANTHROPIC_API_KEY="k",
        AI_CHOICES=LISTED,
    )


def _jobs(api: TestClient) -> dict[str, dict]:
    response = api.get("/api/v1/ai/jobs")
    assert response.status_code == 200, response.text
    return {job["job"]: job for job in response.json()["jobs"]}


@pytest.mark.database
def test_every_job_starts_on_the_server_s_default(api):
    jobs = _jobs(api)
    assert list(jobs) == list(llm.JOBS)
    assert jobs["caption"]["current"]["key"] == "anthropic:claude-opus-5-5"
    assert jobs["cut"]["current"]["key"] == "anthropic:claude-sonnet-5-5"
    assert all(job["is_default"] for job in jobs.values())
    assert jobs["cut"]["switchable"] and not jobs["script"]["switchable"]
    assert jobs["script"]["fixed_reason"] == "worker_prices"
    assert "k" not in json.dumps(jobs["caption"]).split('"')  # no key in what is returned


@pytest.mark.database
def test_an_admin_picks_a_listed_model_and_it_is_audited(api, db_session, organization):
    response = api.put("/api/v1/ai/jobs/cut", json={"choice": HAIKU})
    assert response.status_code == 200, response.text
    cut = {job["job"]: job for job in response.json()["jobs"]}["cut"]
    assert (cut["current"]["key"], cut["is_default"]) == (HAIKU, False)
    db_session.expire_all()
    settings = _settings()
    assert service.choice_for(db_session, settings, organization.id, "cut").key == HAIKU
    assert service.choice_for(db_session, settings, organization.id, "caption").model == (
        "claude-opus-5-5"
    )
    event = db_session.scalar(
        select(AuditEvent).where(AuditEvent.action == "ai.job_choice_changed")
    )
    assert event.data == {"job": "cut", "before": None, "after": HAIKU}
    # Back to the default: the row goes.
    assert api.put("/api/v1/ai/jobs/cut", json={"choice": None}).status_code == 200
    db_session.expire_all()
    assert db_session.scalar(select(AiJobChoice)) is None


@pytest.mark.database
def test_what_the_server_does_not_offer_is_refused(api):
    for job, choice, code in (
        ("cut", "openai:gpt-x", "not_listed"),  # no adapter, no key
        ("cut", "anthropic:made-up", "not_listed"),
        ("caption", "anthropic:text-only", "not_listed"),  # the job sends images
        ("script", HAIKU, "worker_prices"),  # not switchable yet
    ):
        response = api.put(f"/api/v1/ai/jobs/{job}", json={"choice": choice})
        assert response.status_code == 409, (job, choice, response.text)
        assert response.json()["error"]["details"]["code"] == code
    assert api.put("/api/v1/ai/jobs/nothing", json={"choice": HAIKU}).status_code == 422


@pytest.mark.database
def test_a_choice_the_server_stopped_listing_gives_the_default_and_says_so(
    api, db_session, organization
):
    db_session.add(AiJobChoice(organization_id=organization.id, job="cut", choice="anthropic:gone"))
    db_session.commit()
    cut = _jobs(api)["cut"]
    assert cut["current"]["key"] == "anthropic:claude-sonnet-5-5"
    assert (cut["is_default"], cut["unavailable_key"]) == (True, "anthropic:gone")
    assert service.choice_for(db_session, _settings(), organization.id, "cut").model == (
        "claude-sonnet-5-5"
    )


@pytest.mark.database
def test_only_admins_see_or_change_the_choices(api, db_session, organization):
    sign_in(api, db_session, organization, role=MembershipRole.EDITOR)
    assert api.get("/api/v1/ai/jobs").status_code == 403
    assert api.put("/api/v1/ai/jobs/cut", json={"choice": HAIKU}).status_code == 403


@pytest.mark.database
def test_the_jobs_ask_the_model_their_organization_chose(db_session, organization):
    settings = _settings()
    service.set_choice(db_session, settings, organization.id, "caption", HAIKU, None)
    service.set_choice(db_session, settings, organization.id, "cut", HAIKU, None)
    db_session.flush()
    writer = _writer_for(settings, db_session, organization.id)
    assert isinstance(writer, ClaudeCaptionWriter) and writer._model == "claude-haiku-5-5"
    choice = service.choice_for(db_session, settings, organization.id, "cut")
    cutter = cut_plans.ClaudeCutter(settings, choice)
    assert (cutter.name, cutter.model) == ("anthropic", "claude-haiku-5-5")
    # The estimate follows the prices of the model that will be asked.
    assert cut_plans.estimate_micro_usd(settings, 100, choice) < cut_plans.estimate_micro_usd(
        settings, 100
    )
