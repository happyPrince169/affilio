"""The Synology compose file must hand the D2.1 settings to every API-image service, with
defaults equal to the application's own, and the application must reject bad values.

Background (D2.2A): the compose file passes settings one by one, so a variable missing from
it is silently ignored even when the NAS `.env` sets it. No Docker daemon, database or network
is needed, except for the rendering test, which is skipped without `docker compose`.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from affilio.core.config import Settings

REPO = Path(__file__).resolve().parents[3]
COMPOSE = REPO / "infrastructure" / "docker" / "synology" / "docker-compose.yml"
ENV_EXAMPLE = COMPOSE.parent / ".env.example"

# name -> (Settings field, default expected in the compose file)
D21 = {
    "META_COMMENT_AUTOMATION_ENABLED": ("meta_comment_automation_enabled", "false"),
    "META_COMMENT_TARGET_STRATEGY": ("meta_comment_target_strategy", "video_id"),
    "META_COMMENT_REQUIRED_SCOPES": ("meta_comment_required_scopes", "pages_manage_engagement"),
    "META_COMMENT_OAUTH_SCOPES": (
        "meta_comment_oauth_scopes",
        "pages_manage_engagement,pages_read_user_content",
    ),
    "META_COMMENT_REQUEST_ON_LOGIN": ("meta_comment_request_on_login", "false"),
    "LINK_AUTOMATION_BUDGET_SECONDS": ("link_automation_budget_seconds", "300"),
    "LINK_TASK_SLA_SECONDS": ("link_task_sla_seconds", "900"),
    "LINK_VERIFY_DELAYS_SECONDS": ("link_verify_delays_seconds", "5,15,45,120"),
    "LINK_MAX_COMMENT_SENDS": ("link_max_comment_sends", "2"),
    "LINK_LEASE_SECONDS": ("link_lease_seconds", "60"),
    "LINK_COMMENT_GAP_SECONDS": ("link_comment_gap_seconds", "30"),
    "AUTOPILOT_LEAD_MINUTES": ("autopilot_lead_minutes", "30"),
}
API_IMAGE_SERVICES = ("api", "worker", "publisher", "exporter")
PASSTHROUGH = re.compile(r"^\$\{(?P<name>[A-Z0-9_]+):-(?P<default>[^}]*)\}$")


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text())


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in D21:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def _settings() -> Settings:
    return Settings(_env_file=None)


# ---------------------------------------------------------------------------- compose file


def test_d21_settings_exist_in_the_application():
    """Every setting the feature reads is covered here (guards against a new, unlisted one)."""
    fields = {
        name
        for name in Settings.model_fields
        if name.startswith(("meta_comment_", "link_", "autopilot_"))
    }
    assert fields == {field for field, _ in D21.values()}


@pytest.mark.parametrize("name", sorted(D21))
def test_compose_passes_each_setting_with_an_optional_default(compose, name):
    entry = str(compose["x-api-env"][name])
    match = PASSTHROUGH.match(entry)
    assert match, f"{name} must be '${{{name}:-default}}', got {entry!r}"
    assert match["name"] == name  # not wired to some other variable
    assert match["default"] == D21[name][1]


@pytest.mark.parametrize("service", API_IMAGE_SERVICES)
def test_every_api_image_service_receives_the_settings(compose, service):
    environment = compose["services"][service]["environment"]
    for name in D21:
        assert name in environment, f"{service} does not receive {name}"


def test_web_and_postgres_do_not_receive_them(compose):
    for service in ("web", "postgres"):
        environment = compose["services"][service].get("environment") or {}
        assert not set(D21) & set(environment)


def test_existing_meta_flags_are_unchanged(compose):
    env = compose["x-api-env"]
    assert env["META_PROVIDER_MODE"] == "live"
    assert env["META_LIVE_PUBLISHING_ENABLED"] == "${META_LIVE_PUBLISHING_ENABLED:-false}"
    assert env["META_OAUTH_SCOPES"] == (
        "${META_OAUTH_SCOPES:-pages_show_list,pages_read_engagement,pages_manage_posts}"
    )
    assert env["META_GRAPH_API_VERSION"] == "${META_GRAPH_API_VERSION:-v26.0}"


def test_new_entries_carry_no_credential(compose):
    for name in D21:
        assert not re.search(r"SECRET|TOKEN|PASSWORD|KEY", name)
        default = PASSTHROUGH.match(str(compose["x-api-env"][name]))["default"]
        assert re.fullmatch(r"[A-Za-z0-9_,/]+", default), default


def test_env_example_documents_the_same_safe_defaults():
    lines = dict(
        line.split("=", 1)
        for line in ENV_EXAMPLE.read_text().splitlines()
        if line and not line.startswith("#") and "=" in line
    )
    for name, (_, default) in D21.items():
        assert lines.get(name) == default


# ---------------------------------------------------------------------------- application


def test_compose_defaults_equal_the_application_defaults(compose, clean_env):
    """A deployment whose .env sets none of them behaves exactly like the built-in defaults."""
    baseline = _settings()
    for name in D21:
        clean_env.setenv(name, PASSTHROUGH.match(str(compose["x-api-env"][name]))["default"])
    from_compose = _settings()
    for field, _ in D21.values():
        assert getattr(from_compose, field) == getattr(baseline, field), field
    assert from_compose.meta_comment_automation_enabled is False
    assert from_compose.meta_live_publishing_enabled is False


def test_default_configuration_is_safe(clean_env):
    settings = _settings()
    assert settings.meta_comment_automation_enabled is False
    assert settings.meta_comment_target_strategy == "video_id"
    assert settings.meta_comment_required_scopes == ["pages_manage_engagement"]
    assert settings.meta_comment_request_on_login is False
    assert settings.meta_login_scopes == settings.meta_oauth_scopes  # login unchanged
    assert settings.link_max_comment_sends == 2


def test_application_receives_operator_values(clean_env):
    clean_env.setenv("META_COMMENT_AUTOMATION_ENABLED", "true")
    clean_env.setenv("META_COMMENT_TARGET_STRATEGY", "post_id")
    clean_env.setenv(
        "META_COMMENT_REQUIRED_SCOPES", "pages_manage_engagement, pages_read_user_content"
    )
    clean_env.setenv("LINK_AUTOMATION_BUDGET_SECONDS", "240")
    clean_env.setenv("LINK_TASK_SLA_SECONDS", "600")
    clean_env.setenv("LINK_VERIFY_DELAYS_SECONDS", "2, 4,8")
    clean_env.setenv("LINK_MAX_COMMENT_SENDS", "1")
    clean_env.setenv("LINK_LEASE_SECONDS", "45")
    settings = _settings()
    assert settings.meta_comment_automation_enabled is True
    assert settings.meta_comment_target_strategy == "post_id"
    assert settings.meta_comment_required_scopes == [
        "pages_manage_engagement",
        "pages_read_user_content",
    ]
    assert settings.link_automation_budget_seconds == 240
    assert settings.link_task_sla_seconds == 600
    assert settings.link_verify_delays_seconds == [2, 4, 8]
    assert settings.link_max_comment_sends == 1
    assert settings.link_lease_seconds == 45
    # Turning comments on does not turn live publishing on.
    assert settings.meta_live_publishing_enabled is False


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("META_COMMENT_AUTOMATION_ENABLED", "maybe"),
        ("META_COMMENT_AUTOMATION_ENABLED", ""),
        ("META_COMMENT_TARGET_STRATEGY", "comment_id"),
        ("META_COMMENT_TARGET_STRATEGY", "VIDEO_ID"),
        ("META_COMMENT_TARGET_STRATEGY", ""),
        ("META_COMMENT_REQUIRED_SCOPES", ""),
        ("META_COMMENT_OAUTH_SCOPES", ""),
        ("META_COMMENT_OAUTH_SCOPES", "pages_read_user_content"),  # lacks the required scope
        ("META_COMMENT_REQUEST_ON_LOGIN", "perhaps"),
        ("META_COMMENT_REQUIRED_SCOPES", "pages manage; drop"),
        ("LINK_AUTOMATION_BUDGET_SECONDS", "0"),
        ("LINK_AUTOMATION_BUDGET_SECONDS", "soon"),
        ("LINK_TASK_SLA_SECONDS", "-5"),
        ("LINK_VERIFY_DELAYS_SECONDS", ""),
        ("LINK_VERIFY_DELAYS_SECONDS", "5,x"),
        ("LINK_VERIFY_DELAYS_SECONDS", "-1"),
        ("LINK_MAX_COMMENT_SENDS", "3"),
        ("LINK_MAX_COMMENT_SENDS", "0"),
        ("LINK_LEASE_SECONDS", "1"),
        ("AUTOPILOT_LEAD_MINUTES", "-5"),
    ],
)
def test_invalid_values_stop_start_up_instead_of_being_guessed(clean_env, name, value):
    """Fail closed: the service refuses to start; it never falls back to 'enabled' or to a
    different target."""
    clean_env.setenv(name, value)
    with pytest.raises(ValidationError):
        _settings()


# ---------------------------------------------------------------------------- rendered config

REQUIRED = re.compile(r"\$\{([A-Z0-9_]+):\?")


def _safe_render_env() -> dict[str, str]:
    """A placeholder for every variable the compose file insists on. None is a real value."""
    env: dict[str, str] = {}
    for name in sorted(set(REQUIRED.findall(COMPOSE.read_text()))):
        if name.endswith("_HOST_PATH"):
            env[name] = f"/srv/affilio-render/{name.lower()}"
        elif name == "TRUSTED_PROXY_IPS":
            env[name] = "172.30.0.0/16"
        else:
            env[name] = "render-only-placeholder"
    env.setdefault("AFFILIO_INGEST_NETWORK", "render-only")
    return env


def _render(tmp_path: Path, extra: dict[str, str]) -> dict:
    if shutil.which("docker") is None:
        pytest.skip("docker is not installed")
    env_file = tmp_path / "render.env"
    env_file.write_text("".join(f"{k}={v}\n" for k, v in {**_safe_render_env(), **extra}.items()))
    result = subprocess.run(  # noqa: S603 - fixed arguments, local file only
        [  # noqa: S607
            "docker",
            "compose",
            "--env-file",
            str(env_file),
            "-f",
            str(COMPOSE),
            "--profile",
            "exports",
            "config",
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(tmp_path)},
        check=False,
    )
    if (
        result.returncode != 0
        and "compose" in result.stderr
        and "not a docker command" in result.stderr
    ):
        pytest.skip("docker compose is not available")
    assert result.returncode == 0, result.stderr[-2000:]
    return json.loads(result.stdout)


def test_rendered_config_without_the_settings_uses_safe_defaults(tmp_path):
    rendered = _render(tmp_path, {})
    for service in API_IMAGE_SERVICES:
        environment = rendered["services"][service]["environment"]
        for name, (_, default) in D21.items():
            assert environment[name] == default, (service, name)
        assert environment["META_LIVE_PUBLISHING_ENABLED"] == "false"


def test_rendered_config_carries_env_values_to_the_application(tmp_path, clean_env):
    chosen = {
        "META_COMMENT_AUTOMATION_ENABLED": "true",
        "META_COMMENT_TARGET_STRATEGY": "post_id",
        "LINK_VERIFY_DELAYS_SECONDS": "3,9",
        "LINK_MAX_COMMENT_SENDS": "1",
    }
    rendered = _render(tmp_path, chosen)
    publisher = rendered["services"]["publisher"]["environment"]
    for name, value in chosen.items():
        assert publisher[name] == value
    assert publisher["META_LIVE_PUBLISHING_ENABLED"] == "false"
    # What the container would receive is what the application ends up with.
    for name in D21:
        clean_env.setenv(name, publisher[name])
    settings = _settings()
    assert settings.meta_comment_automation_enabled is True
    assert settings.meta_comment_target_strategy == "post_id"
    assert settings.link_verify_delays_seconds == [3, 9]
    assert settings.link_max_comment_sends == 1
    assert settings.link_automation_budget_seconds == 300


def test_ai_caption_settings_reach_the_api_image_without_a_default_key(compose):
    """R1.11: the key is passed through empty by default (no AI); the model has a safe default."""
    env = compose["x-api-env"]
    assert env["ANTHROPIC_API_KEY"] == "${ANTHROPIC_API_KEY:-}"
    assert env["AI_CAPTION_MODEL"] == "${AI_CAPTION_MODEL:-claude-opus-5-5}"
    assert env["AI_CAPTIONS_PER_RUN"] == "${AI_CAPTIONS_PER_RUN:-5}"
    for service in ("web", "postgres"):
        environment = compose["services"][service].get("environment") or {}
        assert "ANTHROPIC_API_KEY" not in environment
