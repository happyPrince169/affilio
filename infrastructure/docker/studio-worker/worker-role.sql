-- Database account of a dedicated Studio worker. Run once as the database owner, after the
-- migrations, then set its password with \password affilio_studio_worker (never in a file).
-- It can run Studio jobs and nothing else: no users, sessions, credentials, Pages, posts, products.
-- Columns that decide ownership, visibility or review are not writable.

CREATE ROLE affilio_studio_worker LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
ALTER ROLE affilio_studio_worker SET search_path = public;
ALTER ROLE affilio_studio_worker SET idle_in_transaction_session_timeout = '30min';
ALTER ROLE affilio_studio_worker CONNECTION LIMIT 20;
GRANT USAGE ON SCHEMA public TO affilio_studio_worker;

-- What to process and where it is.
GRANT SELECT ON media_roots, media_assets, media_file_variants,
    studio_shoots, studio_looks, studio_assets, studio_ingest_jobs, studio_ingest_runs,
    studio_takes, studio_shots, studio_workers TO affilio_studio_worker;

-- Media: measured facts only. Not workspace_id, asset_kind, handoff_*, deletion_*, published_*.
GRANT UPDATE (duration_seconds, width, height, frame_rate, video_codec, audio_codec, pixel_format,
    bit_depth, bit_rate, container_format, rotation, probe_error, status, missing_since,
    last_seen_at, thumbnail_status, thumbnail_attempts, thumbnail_error, duplicate_of_id,
    updated_at) ON media_assets TO affilio_studio_worker;
GRANT INSERT, UPDATE ON media_file_variants TO affilio_studio_worker;

-- Studio: its own results. Not workspace_id, organization_id or media_asset_id.
GRANT UPDATE (project_id, shoot_id, processing_status, processing_error, identification,
    review_notes, recorded_at, recorded_at_source, content_hash, analysis, frame_map, fps_num,
    fps_den, frame_count, proxy_state, updated_at) ON studio_assets TO affilio_studio_worker;
GRANT UPDATE (status, stage, attempt, next_attempt_at, worker_id, worker_host, heartbeat_at,
    started_at, finished_at, error_code, error, source, stats, updated_at)
    ON studio_ingest_jobs TO affilio_studio_worker;
GRANT INSERT ON studio_ingest_runs TO affilio_studio_worker;
GRANT INSERT, UPDATE, DELETE ON studio_takes, studio_shots TO affilio_studio_worker;

-- Edits (S1.1): read what to render, keep its place in the queue. Not final_asset_id, not
-- cancel_requested, and no right to create a final: the server registers the render (ADR 0022).
GRANT SELECT ON studio_edits, studio_recipes, studio_tracks TO affilio_studio_worker;
GRANT UPDATE (status, stage, progress, attempt, next_attempt_at, worker_id, worker_host,
    heartbeat_at, started_at, finished_at, error_code, error, stats, updated_at)
    ON studio_edits TO affilio_studio_worker;
GRANT INSERT ON studio_edit_runs TO affilio_studio_worker;

-- Localization (S1.2): take a request, keep what each stage made, ask for the render. It may not
-- create a request, move one to another source, undo a cancellation or touch the switches.
GRANT SELECT ON studio_localizations, studio_provider_calls, studio_artifacts
    TO affilio_studio_worker;
GRANT UPDATE (state, stage, reason, notes, attempt, next_attempt_at, worker_id, worker_host,
    heartbeat_at, started_at, finished_at, error_code, error, stats, cost_micro_usd, edit_id,
    updated_at) ON studio_localizations TO affilio_studio_worker;
GRANT INSERT, UPDATE ON studio_provider_calls TO affilio_studio_worker;
GRANT INSERT, DELETE ON studio_artifacts TO affilio_studio_worker;
GRANT INSERT ON studio_recipes, studio_tracks, studio_edits TO affilio_studio_worker;

-- Its own announcement. Not enabled, not max_running: those are an admin's.
GRANT INSERT (id, machine_id, slot, instance_id, install_id, hostname, version, limits,
    capabilities, resources, state, started_at, last_seen_at, stopped_at, created_at, updated_at)
    ON studio_workers TO affilio_studio_worker;
GRANT UPDATE (instance_id, install_id, hostname, version, limits, capabilities, resources, state,
    started_at, last_seen_at, stopped_at, updated_at) ON studio_workers TO affilio_studio_worker;
