"""Centralized, typed application configuration.

Values are read from (lowest to highest precedence):
  1. defaults declared below
  2. the repository-root `.env`
  3. `apps/api/.env`
  4. process environment variables

Nothing here should ever be returned from an HTTP endpoint verbatim; see `safe_summary()`.
"""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

API_DIR = Path(__file__).resolve().parents[3]  # apps/api (or /app inside the container)
# Repository root two levels up when running from the monorepo; inside the image /app has no
# such ancestor, so fall back to the API directory itself (its .env, if any, is still read).
REPO_ROOT = API_DIR.parents[1] if len(API_DIR.parents) > 1 else API_DIR

AppEnv = Literal["development", "test", "staging", "production"]
LogFormat = Literal["console", "json"]
MetaProviderMode = Literal["live", "mock"]

# Settings a live Meta connection needs. Names only; reported by the API when missing.
META_LIVE_REQUIRED = ("META_APP_ID", "META_APP_SECRET", "META_OAUTH_REDIRECT_URI")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", API_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- application ---
    app_name: str = "AFFILIO API"
    app_env: AppEnv = "development"
    debug: bool = False
    docs_enabled: bool = True
    api_v1_prefix: str = "/api/v1"

    # --- logging ---
    log_level: str = "INFO"
    log_format: LogFormat = "console"

    # --- http ---
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    # --- database ---
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://affilio:affilio@localhost:5440/affilio"
    )
    database_echo: bool = False
    database_pool_size: int = 5
    database_max_overflow: int = 5
    # Give up on a dead network connection after this long (0 = operating system default).
    database_tcp_user_timeout_ms: int = Field(default=0, ge=0)
    database_connect_timeout_seconds: int = 3

    # --- organization context (until authentication exists) ---
    # Requests may name an organization with the X-Organization-Slug header; otherwise this
    # slug is used. Replaced by authenticated membership resolution in M3.
    default_organization_slug: str = "demo-org"

    # --- media library (M1) ---
    # Container/host paths for the four logical media roots. Unset roots are "not configured".
    # Only the thumbnails and exports roots are ever written to.
    media_originals_path: Path | None = None
    media_proxies_path: Path | None = None
    # Finished videos uploaded by editors (read-only; indexed independently of originals).
    media_finals_path: Path | None = None
    media_thumbnails_path: Path | None = None
    media_exports_path: Path | None = None
    # Reup: external source videos, one folder per workspace id. Read-only; empty = off.
    media_sources_path: Path | None = None
    media_sources_writable: bool = False  # true on the worker only: places imported sources
    # AFFILIO Studio (F0): the only root Studio writes (CFR working copies). Unset = Studio
    # ingest is off; nothing else depends on it.
    media_studio_path: Path | None = None
    studio_working_long_edge: int = Field(default=1920, ge=320, le=3840)
    studio_working_crf: int = Field(default=23, ge=14, le=32)
    studio_working_preset: str = "veryfast"
    studio_threads: int = Field(default=2, ge=1, le=16)
    studio_nice: int = Field(default=10, ge=0, le=19)
    studio_scene_threshold: float = Field(default=0.30, gt=0.0, lt=1.0)
    studio_min_shot_seconds: float = Field(default=0.5, ge=0.0, le=10.0)
    studio_slate_samples_per_second: float = Field(default=2.0, gt=0.0, le=10.0)
    # Running jobs everywhere / on this machine. Both are enforced when a job is claimed, so
    # adding worker processes can never exceed them.
    studio_max_running: int = Field(default=1, ge=1, le=256)
    studio_max_running_per_host: int = Field(default=1, ge=1, le=64)
    studio_host_name: str = ""  # stable machine name; empty = the hostname
    # No new job starts above this 1-minute load per CPU, below this free memory, or (when
    # yielding) while a publish-ready export runs. Running jobs are never interrupted.
    studio_max_load_per_cpu: float = Field(default=0.75, gt=0)
    studio_min_available_memory_mb: int = Field(default=1024, ge=0)
    studio_yield_to_exports: bool = True
    studio_job_max_attempts: int = Field(default=3, ge=1, le=10)
    studio_heartbeat_seconds: int = Field(default=15, ge=1, le=300)
    studio_stale_after_seconds: int = Field(default=900, ge=10)
    studio_poll_interval_seconds: float = Field(default=10.0, gt=0)
    # A file written to more recently than this may still be copying: ingest waits.
    # A separate machine: needs a name, a local scratch folder, network mounts (originals and
    # proxies read-only), the marker file in the Studio folder, and an admin's approval.
    studio_dedicated: bool = False
    studio_scratch_path: Path | None = None  # local SSD; empty = work in place
    # Edits (S1.1): font files given to libass, so a render never depends on what a machine
    # happens to have installed. Empty = the system's fonts (development only).
    studio_fonts_path: Path | None = None
    # Does this worker render edits? Unset: yes where it can register its renders, that is on
    # the server itself or, on a dedicated machine, when the two settings below are given.
    studio_edits_enabled: bool | None = None
    # A dedicated machine hands its renders to the server instead of registering them itself
    # (ADR 0022): AFFILIO's address as that machine reaches it, and an integration key with the
    # `studio:register` scope. Both empty on the server.
    studio_api_url: str = ""
    studio_api_key: SecretStr | None = None
    # Localization (S1.2, ADR 0021). The cap: nothing is localized by itself unless this is on
    # AND the organization's switch is on.
    studio_auto_localization_enabled: bool = False
    # Which worker does the work, and with what. Empty = this process localizes nothing.
    studio_transcriber: Literal["", "whisper-local"] = ""
    studio_speaker: Literal["", "vieneu-local"] = ""
    studio_whisper_model: str = "openai/whisper-large-v3"
    studio_voice: str = "Hải Đăng"  # a preset voice of the speaker; never a cloned one
    studio_script_model: str = "claude-sonnet-5-5"
    # How far a spoken Vietnamese line may leave its place in the source (owner,
    # 2026-12-15): begin this much before it when nothing is said there, and begin at most
    # this much after it when the lines before ran long. Past that, shorter words are asked for.
    studio_voice_max_early_ms: int = Field(default=800, ge=0, le=5_000)
    studio_voice_max_late_ms: int = Field(default=1_500, ge=0, le=10_000)
    # Heavier measures, each used only where the lighter ones were not enough (owner,
    # 2026-12-15): a line may begin this late, and then the lines that still do not fit may
    # be spoken this fast. Equal to the ordinary limits, a measure is switched off.
    studio_voice_wide_late_ms: int = Field(default=3_000, ge=0, le=20_000)
    studio_voice_top_speed: float = Field(default=1.5, ge=1.0, le=2.0)
    # List price of the script model, micro-USD per token, to record what a script cost.
    studio_script_input_micro_usd_per_token: float = Field(default=2.0, ge=0)
    studio_script_output_micro_usd_per_token: float = Field(default=10.0, ge=0)
    # Limits: sources started per organization and day; the most one video may cost.
    studio_localization_daily_limit: int = Field(default=50, ge=0, le=10_000)
    # Past this a video is still finished, and AFFILIO says so on it (owner, 2026-12-14: a
    # long video may cost more, the user must be told). It stops nothing.
    studio_localization_max_cost_micro_usd: int = Field(default=200_000, ge=0)
    # Past this nothing more is paid for on one video: a guard against a job that runs away,
    # not a budget. 0 = no such stop.
    studio_localization_stop_cost_micro_usd: int = Field(default=5_000_000, ge=0)
    studio_localization_max_attempts: int = Field(default=3, ge=1, le=10)
    # Subtitle font of localized videos; must be one the render worker has (STUDIO_FONTS_PATH).
    studio_localization_font: Literal["Be Vietnam Pro", "Noto Sans", "DejaVu Sans"] = (
        "Be Vietnam Pro"
    )
    studio_edit_max_attempts: int = Field(default=3, ge=1, le=10)
    studio_edit_timeout_factor: float = 30.0  # wall-clock budget: factor x output duration
    studio_edit_timeout_min_seconds: int = 300
    studio_settle_seconds: int = Field(default=60, ge=0)
    studio_min_free_bytes: int = Field(default=5 * 1024**3, ge=0)
    studio_timeout_min_seconds: int = 600
    studio_timeout_factor: float = 60.0
    studio_heartbeat_path: Path = Path("/tmp/affilio-studio-heartbeat")  # noqa: S108
    media_video_extensions: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            ".mp4",
            ".mov",
            ".m4v",
            ".mkv",
            ".avi",
            ".mts",
            ".m2ts",
            ".webm",
            ".mxf",
            ".3gp",
        ]
    )
    # Names skipped during scans. Synology creates @eaDir / #recycle / #snapshot everywhere.
    media_ignore_names: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["@eaDir", "#recycle", "#snapshot", ".DS_Store", "Thumbs.db"]
    )
    # Candidate proxy filenames relative to the SAME directory under the proxies root.
    # Placeholders: {stem} (filename without extension), {name} (full filename), {ext}.
    media_proxy_patterns: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["{stem}.mp4", "{stem}_proxy.mp4", "{name}.mp4", "{stem}.mov"]
    )
    media_ffprobe_path: str = "ffprobe"
    media_ffmpeg_path: str = "ffmpeg"
    media_probe_timeout_seconds: int = 60
    media_thumbnail_timeout_seconds: int = 120
    media_thumbnail_width: int = 640
    media_thumbnail_concurrency: int = 1
    media_thumbnail_max_attempts: int = 3
    media_scan_max_attempts: int = 3
    media_scan_max_errors: int = 200
    media_scan_commit_every: int = 200
    # Watchdog (M3C.1 step 1): a running scan refreshes `heartbeat_at` (and commits progress) at
    # least every MEDIA_SCAN_HEARTBEAT_SECONDS; a running job whose heartbeat is older than
    # MEDIA_SCAN_STALE_AFTER_SECONDS is treated as abandoned by a dead worker and re-queued
    # (or failed once max_attempts is spent). Stale must be at least 3x the heartbeat.
    media_scan_heartbeat_seconds: int = 30
    media_scan_stale_after_seconds: int = 600
    # Final handoff: a file is indexed only once its mtime is older than this (upload settled).
    media_final_settle_seconds: int = 120
    # --- editor uploads (ADR 0012, amendment 2: dedicated upload root) ---
    # AFFILIO_UPLOADS root (`staging/` and `ready/` inside it). The API needs `staging/`
    # writable; the worker needs the whole root writable and MEDIA_UPLOADS_WRITABLE=true to
    # finalize. Legacy finals (MEDIA_FINALS_PATH) stay read-only in every process.
    media_uploads_path: Path | None = None
    media_uploads_writable: bool = False
    upload_chunk_bytes: int = 8 * 1024 * 1024
    upload_max_file_bytes: int = 8 * 1024 * 1024 * 1024
    upload_max_active_sessions_per_user: int = 20
    upload_session_ttl_hours: int = 48
    upload_staging_max_bytes: int = 100 * 1024 * 1024 * 1024
    upload_free_space_headroom_bytes: int = 1024 * 1024 * 1024
    upload_finalize_max_attempts: int = 3
    upload_finalize_lease_seconds: int = 600
    media_temp_name_markers: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [".part", ".tmp", ".crdownload", ".partial", "~$", ".uploading"]
    )
    # Required (header X-Affilio-Admin-Token) for mutating media endpoints outside development.
    media_admin_token: SecretStr | None = None

    # --- authentication (M3A) ---
    session_cookie_name: str = "affilio_session"
    session_ttl_days: int = 14
    # None → secure cookies outside development/test. Set explicitly behind plain-HTTP LAN setups.
    session_cookie_secure: bool | None = None
    session_cookie_domain: str | None = None
    # Failed sign-in attempts allowed per client IP and per email within the window before
    # /auth/login answers 429. In-process; see affilio.core.ratelimit for the scope.
    auth_login_max_attempts_per_minute: int = 10
    auth_login_window_seconds: int = 60
    # Trust X-Forwarded-For for the client IP (rate limiting). Only behind the web proxy /
    # a reverse proxy that overwrites the header; off by default so clients cannot spoof it.
    trust_proxy_headers: bool = False
    # Which direct peers may set X-Forwarded-*: IPs or CIDR networks, comma separated. The same
    # value drives uvicorn's --forwarded-allow-ips (docker-entrypoint.sh). "*" trusts everyone
    # and is refused in production. Default: loopback (local `uv run` behind the Next.js proxy).
    trusted_proxy_ips: str = "127.0.0.1"
    # Development seed only (affilio.scripts.seed_dev refuses to run outside dev/test).
    seed_admin_email: str = "owner@affilio.local"
    seed_admin_password: SecretStr = SecretStr("affilio-dev-owner")

    # --- MeoScout product ingestion (M3.2-B.2 P1, ADR 0013) ---
    # Bounds for `POST /products/ingest`: items per batch, request body size, and the
    # per-credential sliding window (batches per window). In-process limiter, same scope as
    # the login limiter. Integration keys themselves live in `integration_api_keys`.
    ingest_max_items: int = 200
    ingest_max_body_bytes: int = 1024 * 1024
    ingest_max_batches_per_window: int = 30
    ingest_window_seconds: int = 300

    # --- publishing (M3A) ---
    publication_min_gap_minutes: int = 30

    # --- Meta / Facebook Page connection (M3B.1A) ---
    # `live` talks to the Graph API through the live provider (needs the app settings below);
    # `mock` uses the deterministic in-process provider for development and tests and is
    # refused outside development/test (validated below).
    meta_provider_mode: MetaProviderMode = "live"
    meta_app_id: str | None = None
    meta_app_secret: SecretStr | None = None
    meta_graph_api_version: str = "v26.0"
    # Browser-facing callback URL, byte-identical to the Meta app's "Valid OAuth Redirect URIs".
    # Never derived from request headers. Must be https outside development/test.
    meta_oauth_redirect_uri: str | None = None
    meta_oauth_scopes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]
    )
    # Facebook Login for Business configuration id (replaces `scope` when set).
    meta_login_config_id: str | None = None
    meta_oauth_state_ttl_seconds: int = 600
    # Where the OAuth callback sends the browser afterwards. Empty → relative to the API host
    # (correct behind the same-origin web proxy); set to the web origin in split-host dev.
    web_base_url: str | None = None

    # --- credential vault (M3B.1A) ---
    # Key ring: comma-separated `key_id:base64(32 bytes)` entries. Generate each key with
    # `openssl rand -base64 32`. Never committed; backed up separately from the database.
    credential_encryption_keys: SecretStr | None = None
    # Key used for new encryptions; defaults to the only key when exactly one is configured.
    credential_encryption_active_key_id: str | None = None

    # --- Reels publishing engine (M3B.2A) ---
    # Live Reels publishing stays off until the Meta app exists and the activation checklist
    # has been run; the engine fails closed for non-mock Pages while this is False.
    meta_live_publishing_enabled: bool = False
    meta_reels_daily_quota: int = 30  # documented: 30 API-published Reels per 24 h per Page
    # D2.1 affiliate comment automation. Off by default: nothing is created, sent or read.
    # Requires `pages_manage_engagement` on the Page token (not requested by default scopes).
    meta_comment_automation_enabled: bool = False
    # Which object id receives the comment. The comments edge is documented for Video and
    # Post, not for Reels by name; neither is verified live. No automatic fallback.
    meta_comment_target_strategy: Literal["video_id", "post_id"] = "video_id"
    meta_comment_required_scopes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pages_manage_engagement"]
    )
    # D2.2B.1: comment permissions are OPTIONAL per Page and never count against publishing.
    # Asked for at login (standard Facebook Login only) when META_COMMENT_REQUEST_ON_LOGIN is
    # true. Off by default: asking for a permission the Meta app does not have breaks the
    # login, so it is switched on only after the app has the permission (gate B). With
    # Facebook Login for Business (META_LOGIN_CONFIG_ID) the configuration decides instead.
    meta_comment_oauth_scopes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["pages_manage_engagement", "pages_read_user_content"]
    )
    meta_comment_request_on_login: bool = False
    # automation must finish within 5 min of publish
    link_automation_budget_seconds: int = Field(default=300, ge=30, le=3600)
    link_task_sla_seconds: int = Field(default=900, ge=60, le=86_400)  # proposed SLA (15 min)
    link_verify_delays_seconds: Annotated[list[int], NoDecode] = Field(
        default_factory=lambda: [5, 15, 45, 120]
    )
    # never more than one resend, and only after read-backs
    link_max_comment_sends: int = Field(default=2, ge=1, le=2)
    link_lease_seconds: int = Field(default=60, ge=10, le=600)
    # R1.9: delay between the comments of one Reel when it carries several links.
    link_comment_gap_seconds: int = Field(default=30, ge=0, le=600)
    # R1 autopilot planner. The daily run and its hour are switched in Settings per organization
    # (R1.7, `organizations.daily_plan_*`); only the lead time is a server setting.
    autopilot_lead_minutes: int = Field(default=30, ge=0, le=720)
    # R1.11 AI captions (Claude). No key = no AI: posts keep the Page's caption template.
    anthropic_api_key: SecretStr | None = None
    ai_caption_model: str = "claude-opus-5-5"
    # What a token of the caption model costs, USD per million (as the script model's below).
    ai_caption_input_micro_usd_per_token: float = Field(default=4.0, ge=0)
    ai_caption_output_micro_usd_per_token: float = Field(default=20.0, ge=0)
    # AI1: more provider:model pairs an admin may choose per job, each with its prices:
    # `anthropic:claude-haiku-5-5@0.10/0.50, ...` (USD per million tokens, in/out; `!text`
    # after the prices marks a model that takes no images). The models above are always listed.
    ai_choices: str = ""
    ai_captions_per_run: int = Field(default=5, ge=1, le=50)
    ai_caption_max_attempts: int = Field(default=3, ge=1, le=10)

    @field_validator("ai_choices")
    @classmethod
    def _ai_choices(cls, value: str) -> str:
        from affilio.core.llm import parse_choices

        parse_choices(value)  # a malformed list stops the start, it is never half-read
        return value

    @field_validator("meta_comment_required_scopes", "meta_comment_oauth_scopes")
    @classmethod
    def _comment_scopes(cls, value: list[str], info) -> list[str]:
        # An empty list would switch the permission pre-check off: refuse it.
        if not value or any(not scope.replace("_", "").isalnum() for scope in value):
            msg = f"{info.field_name.upper()} must list at least one permission name"
            raise ValueError(msg)
        return value

    @model_validator(mode="after")
    def _comment_scope_sets(self) -> Settings:
        # Asking at login for less than the comment check requires would make every new
        # connection fail the check: refuse the configuration instead.
        missing = set(self.meta_comment_required_scopes) - set(self.meta_comment_oauth_scopes)
        if missing:
            msg = (
                "META_COMMENT_OAUTH_SCOPES must include every META_COMMENT_REQUIRED_SCOPES entry; "
                f"missing: {', '.join(sorted(missing))}"
            )
            raise ValueError(msg)
        return self

    @field_validator("link_verify_delays_seconds")
    @classmethod
    def _verify_delays(cls, value: list[int]) -> list[int]:
        if not 1 <= len(value) <= 10 or any(d < 0 or d > 3600 for d in value):
            msg = "LINK_VERIFY_DELAYS_SECONDS must be 1-10 delays between 0 and 3600 seconds"
            raise ValueError(msg)
        return value

    publisher_poll_interval_seconds: float = 5.0
    publisher_max_concurrent_uploads: int = 2  # global step concurrency (thread pool size)
    publisher_lease_seconds: int = 120
    publisher_upload_chunk_bytes: int = 4 * 1024 * 1024
    publisher_max_retries: int = 5
    publisher_backoff_base_seconds: float = 30.0
    publisher_backoff_max_seconds: float = 900.0
    publisher_status_poll_seconds: float = 15.0
    publisher_publish_timeout_minutes: int = 30
    publisher_rate_limit_hold_minutes: int = 60
    # A post whose video is still being converted waits this long for the export before it
    # fails (the export is queued if it was not).
    publisher_export_wait_minutes: int = Field(default=240, ge=0, le=1440)
    # Scheduled jobs missed during downtime (restart policy): within the grace window they are
    # released after the usual revalidation; beyond it `review` flags them for an operator
    # (per-job "Release now"), `publish` releases them anyway. Every decision is audited.
    publisher_overdue_grace_minutes: int = 120
    publisher_overdue_policy: Literal["review", "publish"] = "review"
    publisher_heartbeat_path: Path = Path("/tmp/affilio-publisher-heartbeat")  # noqa: S108
    # Media acceptance for Reels (feasibility B3); the engine never transcodes.
    reels_min_duration_seconds: float = 3.0
    reels_max_duration_seconds: float = 90.0
    # The longest video AFFILIO sends through the Reels flow, when that is longer than a Reel
    # (owner's trial, 2026-12-17). Meta's Reels publishing guide says 3 to 90 seconds; whether
    # the API takes a longer video is NOT confirmed. 0: nothing longer than a Reel is sent.
    # Studio keeps cutting to `reels_max_duration_seconds`.
    publish_max_duration_seconds: float = Field(default=0.0, ge=0, le=14_400)
    # C1: each part of a cut after the first opens by saying again this many of the last
    # lines of the part before it, so a viewer picks the story up. 0: parts do not overlap.
    studio_cut_recap_lines: int = Field(default=1, ge=0, le=5)
    # AI may add a product category when a product fits none (ADR 0031). Off: it only
    # chooses from the list and leaves the others unfiled.
    product_categories_ai_adds: bool = True
    reels_min_width: int = 540
    reels_min_height: int = 960
    reels_max_file_bytes: int = 2 * 1024 * 1024 * 1024
    reels_min_frame_rate: float = 23.0
    reels_max_frame_rate: float = 61.0

    # --- publish-ready exports (Export pipeline E1) ---
    # The recipe is fixed and versioned in code (`media/exports.py`); these knobs only bound
    # CPU/time. No user-supplied ffmpeg arguments exist anywhere.
    export_threads: int = 2  # ffmpeg -threads (leave cores for the API and the NAS)
    export_nice: int = 10  # scheduling priority of ffmpeg (0 = normal, 19 = lowest)
    export_preset: Literal["ultrafast", "veryfast", "faster", "fast", "medium", "slow"] = "medium"
    export_crf: int = 18  # x264 constant quality (lower = larger/better), bounded 14..28
    export_max_bitrate_kbps: int = 12_000
    export_audio_bitrate_kbps: int = 160
    # Wall-clock budget per export: factor x media duration, never below the minimum.
    export_timeout_factor: float = 20.0
    export_timeout_min_seconds: int = 120
    export_heartbeat_seconds: float = 15.0  # fenced heartbeat/cancel check while ffmpeg runs
    export_stale_after_seconds: int = 900  # watchdog: re-queue running jobs silent this long
    export_max_attempts: int = 3
    export_poll_interval_seconds: float = 5.0
    exporter_heartbeat_path: Path = Path("/tmp/affilio-exporter-heartbeat")  # noqa: S108

    # --- storage lifecycle (L1, ADR 0025 decision 4) ---
    # Days a file stays on the NAS before it is proposed to leave it. Starting values, to be
    # set from measured intake. Proposing only: nothing here removes a file.
    retention_original_published_days: int = Field(default=90, ge=1, le=3650)
    retention_original_unused_days: int = Field(default=180, ge=1, le=3650)
    retention_source_approved_days: int = Field(default=30, ge=1, le=3650)
    retention_source_unused_days: int = Field(default=90, ge=1, le=3650)
    # An approved final still unpublished after this long is reported apart (it holds its
    # footage); it changes what is shown, not what is proposed.
    retention_unpublished_final_stale_days: int = Field(default=180, ge=1, le=3650)

    # --- maintenance (M3B.1A) ---
    # Expired/revoked sessions and finished OAuth attempts are deleted after these windows.
    session_retention_days: int = 30
    oauth_state_retention_hours: int = 24
    maintenance_interval_seconds: int = 3600

    # --- background worker ---
    worker_poll_interval_seconds: float = 5.0
    worker_heartbeat_path: Path = Path("/tmp/affilio-worker-heartbeat")  # noqa: S108

    @field_validator(
        "cors_origins",
        "media_video_extensions",
        "media_ignore_names",
        "media_proxy_patterns",
        "media_temp_name_markers",
        "meta_oauth_scopes",
        "meta_comment_required_scopes",
        "meta_comment_oauth_scopes",
        "link_verify_delays_seconds",
        mode="before",
    )
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @field_validator("media_video_extensions")
    @classmethod
    def _normalize_extensions(cls, value: list[str]) -> list[str]:
        normalized = []
        for ext in value:
            ext = ext.strip().lower()
            if not ext:
                continue
            normalized.append(ext if ext.startswith(".") else f".{ext}")
        return normalized

    @field_validator(
        "media_originals_path",
        "media_proxies_path",
        "media_finals_path",
        "media_uploads_path",
        "media_thumbnails_path",
        "media_exports_path",
        "media_sources_path",
        "media_studio_path",
        "studio_scratch_path",
        "studio_fonts_path",
        mode="before",
    )
    @classmethod
    def _empty_path_is_none(cls, value: object) -> object:
        # An empty `MEDIA_X_PATH=` line must mean "not configured", never Path("") == CWD.
        if isinstance(value, str):
            stripped = value.strip()
            return Path(stripped).expanduser() if stripped else None
        return value

    @field_validator(
        "media_admin_token",
        "meta_app_id",
        "meta_app_secret",
        "meta_oauth_redirect_uri",
        "meta_login_config_id",
        "credential_encryption_keys",
        "credential_encryption_active_key_id",
        "web_base_url",
        # Compose passes `${SESSION_COOKIE_SECURE:-}` / `${SESSION_COOKIE_DOMAIN:-}` as empty
        # strings when unset; an empty value must mean "not configured", not a parse error.
        "session_cookie_secure",
        "session_cookie_domain",
        mode="before",
    )
    @classmethod
    def _empty_token_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def longest_publishable_seconds(self) -> float:
        """The longest video the publishing checks let through."""
        return max(self.reels_max_duration_seconds, self.publish_max_duration_seconds)

    @field_validator("meta_graph_api_version")
    @classmethod
    def _graph_version(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not normalized.startswith("v") or not normalized[1:].replace(".", "", 1).isdigit():
            msg = f"META_GRAPH_API_VERSION must look like v26.0, got {value!r}"
            raise ValueError(msg)
        return normalized

    @model_validator(mode="after")
    def _trusted_proxies_guard(self) -> Settings:
        """TRUSTED_PROXY_IPS must parse, and must never be a wildcard outside development."""
        if self.trusted_proxy_ips.strip() == "*":
            if not self.is_development:
                msg = (
                    "TRUSTED_PROXY_IPS='*' trusts X-Forwarded-* from every peer; set it to the "
                    "web proxy's address or network (never a wildcard) outside development/test"
                )
                raise ValueError(msg)
            return self
        try:
            self.trusted_proxy_networks  # noqa: B018 — parse for validation
        except ValueError as exc:
            msg = f"TRUSTED_PROXY_IPS must be comma-separated IPs or CIDR networks: {exc}"
            raise ValueError(msg) from exc
        return self

    @model_validator(mode="after")
    def _meta_mode_guard(self) -> Settings:
        """Fail at startup rather than at request time for unsafe Meta configurations."""
        if self.meta_provider_mode == "mock" and not self.is_development:
            msg = (
                "META_PROVIDER_MODE=mock is only allowed when APP_ENV is development or test; "
                "mock Facebook connections must never exist in staging or production"
            )
            raise ValueError(msg)
        if (
            self.meta_oauth_redirect_uri
            and not self.is_development
            and not self.meta_oauth_redirect_uri.lower().startswith("https://")
        ):
            msg = "META_OAUTH_REDIRECT_URI must use https outside development/test"
            raise ValueError(msg)
        return self

    @model_validator(mode="after")
    def _export_bounds_guard(self) -> Settings:
        """Keep the transcoder inside sane CPU/quality bounds whatever the environment says."""
        problems = []
        if not 1 <= self.export_threads <= 8:
            problems.append("EXPORT_THREADS must be between 1 and 8")
        if not 0 <= self.export_nice <= 19:
            problems.append("EXPORT_NICE must be between 0 and 19")
        if not 14 <= self.export_crf <= 28:
            problems.append("EXPORT_CRF must be between 14 and 28")
        if not 2_000 <= self.export_max_bitrate_kbps <= 40_000:
            problems.append("EXPORT_MAX_BITRATE_KBPS must be between 2000 and 40000")
        if not 64 <= self.export_audio_bitrate_kbps <= 320:
            problems.append("EXPORT_AUDIO_BITRATE_KBPS must be between 64 and 320")
        if self.export_timeout_factor < 0 or self.export_timeout_min_seconds < 1:
            problems.append(
                "EXPORT_TIMEOUT_FACTOR must be >= 0 and EXPORT_TIMEOUT_MIN_SECONDS >= 1"
            )
        if self.export_heartbeat_seconds < 0:
            problems.append("EXPORT_HEARTBEAT_SECONDS must be >= 0")
        minimum = max(3 * self.export_heartbeat_seconds, 1)
        if self.export_stale_after_seconds < minimum:
            problems.append(
                "EXPORT_STALE_AFTER_SECONDS must be at least 3x EXPORT_HEARTBEAT_SECONDS "
                f"(>= {minimum:.0f}s)"
            )
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @model_validator(mode="after")
    def _scan_watchdog_guard(self) -> Settings:
        """A stale window shorter than a few heartbeats would recover healthy scans."""
        if self.media_scan_heartbeat_seconds < 0:
            msg = "MEDIA_SCAN_HEARTBEAT_SECONDS must be >= 0"
            raise ValueError(msg)
        minimum = max(3 * self.media_scan_heartbeat_seconds, 1)
        if self.media_scan_stale_after_seconds < minimum:
            msg = (
                "MEDIA_SCAN_STALE_AFTER_SECONDS must be at least 3x MEDIA_SCAN_HEARTBEAT_SECONDS "
                f"(>= {minimum}s), got {self.media_scan_stale_after_seconds}s"
            )
            raise ValueError(msg)
        return self

    @field_validator("log_level")
    @classmethod
    def _normalize_log_level(cls, value: str) -> str:
        normalized = value.upper()
        if normalized not in {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}:
            msg = f"Unsupported LOG_LEVEL: {value}"
            raise ValueError(msg)
        return normalized

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def trusted_proxy_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        """Parsed TRUSTED_PROXY_IPS; a single host becomes a /32 (or /128) network."""
        networks = []
        for raw in self.trusted_proxy_ips.split(","):
            item = raw.strip()
            if not item or item == "*":
                continue
            networks.append(ipaddress.ip_network(item, strict=False))
        return tuple(networks)

    def is_trusted_proxy(self, host: str | None) -> bool:
        """True when a request's direct peer may set X-Forwarded-* headers."""
        if self.trusted_proxy_ips.strip() == "*":
            return True
        if not host:
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return False
        return any(address in network for network in self.trusted_proxy_networks)

    @property
    def is_development(self) -> bool:
        return self.app_env in {"development", "test"}

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return not self.is_development

    @property
    def meta_live_missing_settings(self) -> list[str]:
        """Names (never values) of the live-provider settings that are not configured."""
        present = {
            "META_APP_ID": bool(self.meta_app_id),
            "META_APP_SECRET": bool(self.meta_app_secret),
            "META_OAUTH_REDIRECT_URI": bool(self.meta_oauth_redirect_uri),
        }
        return [name for name in META_LIVE_REQUIRED if not present[name]]

    @property
    def meta_comment_scopes(self) -> frozenset[str]:
        """Every permission that belongs to comment automation (requested or required)."""
        return frozenset(self.meta_comment_oauth_scopes) | frozenset(
            self.meta_comment_required_scopes
        )

    @property
    def meta_publishing_scopes(self) -> list[str]:
        """The scopes a connection must hold to publish. Comment permissions never count here,
        even if an operator lists them in META_OAUTH_SCOPES."""
        return [s for s in self.meta_oauth_scopes if s not in self.meta_comment_scopes]

    @property
    def meta_login_scopes(self) -> list[str]:
        """What standard Facebook Login asks for (ignored with Login for Business)."""
        scopes = list(self.meta_oauth_scopes)
        if self.meta_comment_request_on_login:
            scopes += [s for s in self.meta_comment_oauth_scopes if s not in scopes]
        return scopes

    @property
    def meta_login_mode(self) -> str:
        return "login_for_business" if self.meta_login_config_id else "standard"

    @property
    def is_meta_configured(self) -> bool:
        if self.meta_provider_mode == "mock":
            return True
        return not self.meta_live_missing_settings

    @property
    def database_dialect(self) -> str:
        """Driver-agnostic dialect name, safe to expose (e.g. `postgresql`)."""
        return self.database_url.get_secret_value().split(":", 1)[0].split("+", 1)[0]

    def safe_summary(self) -> dict[str, object]:
        """Non-sensitive subset of settings suitable for logs and diagnostics."""
        return {
            "app_env": self.app_env,
            "debug": self.debug,
            "api_v1_prefix": self.api_v1_prefix,
            "log_level": self.log_level,
            "log_format": self.log_format,
            "cors_origins": self.cors_origins,
            "database_dialect": self.database_dialect,
            "meta_provider_mode": self.meta_provider_mode,
            "meta_configured": self.is_meta_configured,
            "meta_live_publishing_enabled": self.meta_live_publishing_enabled,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide cached settings. Call `get_settings.cache_clear()` in tests when needed."""
    return Settings()
