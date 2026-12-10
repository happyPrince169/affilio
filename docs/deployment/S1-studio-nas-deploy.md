# Deployment plan: Studio edits and automatic Vietnamese versions (S1.0–S1.2)

Status: **stage A deployed 2026-12-10 07:45 UTC at `17859a76aff5`** (images
`affilio-api@9f64d64edaf2`, `affilio-web@157e7746f9f6`), by the operator with
`pnpm nas:deploy deploy` after the source was synced from a clean clone. Section 4 checks are
still open. Stages B–D: prepared in part, awaiting approval; nothing of them has been run.

Before the deploy (operator, read-only): five services and postgres healthy, schema
`0034_source_categories`, no import in flight, 5 sources. Live publishing was on for the one
organization (`affilio`): the deploy guard refused twice until it was switched off in Settings.

Covers the local branch `studio-v1-localize` (11 commits on `main` `33891cf`): recipes (S1.0),
edits rendered by the Studio worker (S1.1, migration `0035`), automatic Vietnamese versions
(S1.2, migration `0036`) and the Reup → Vietnamese screen.

## 1. State found (read-only, 2026-12-10)

| Check | Result |
|-------|--------|
| NAS source and last deploy | `33891cf99743`, clean, deployed 2026-12-03 11:53 UTC (`pnpm nas:status`, without Docker) |
| Images running | `affilio-api:latest@46e4f420e935`, `affilio-web:latest@890dcea9966c` |
| Backups | `daily-20261210-030001.dump`, status ok, 8 h old when read |
| Disk | `/volume1`: 1.6 T used, 11 T free |
| Sources on disk | 5 files under `/volume1/ContentFactory/affilio/sources` (seen from the PC's read-only mount) |
| PC worker | Ubuntu 24.04, RTX 5060 Ti 16 GB, Docker with the NVIDIA runtime, wired to the NAS's LAN; sleep masked |
| Not checked without sudo | container state, live schema revision, `.env` contents (3.1) |

## 2. What changes, in four stages

Each stage leaves production working if the next one never happens.

| Stage | What | Behaviour the day it is deployed |
|-------|------|----------------------------------|
| **A. Code and schema** | `main` at this branch; migrations `0035`, `0036`; api, worker, publisher, exporter, web rebuilt | A new **Vietnamese** tab (empty), a switch in Settings → Automation shown as "turned off on the server". Nothing is localized, no AI call, no new mount |
| **B. Storage and reach** | The `AffilioStudio` share; the Studio folder mounted in api, exporter, publisher; the cap passed to the containers; a way for the PC to reach PostgreSQL and the API (open decision 6.1) | Still nothing by itself: the cap is off |
| **C. The PC worker** | DSM account, two mounts, database role, tunnel, integration key, GPU image, worker started and allowed by an admin | The PC renders edits and localizes what is asked for explicitly. The switch is still off |
| **D. Switching on** | The cap on the server, then the organization's switch; one video; then the 20-video pilot | Every Douyin import asks for its Vietnamese version |

### Stage A in detail

| | |
|--|--|
| Migrations | `0035_studio_edits`: five tables, two wider CHECK constraints (short locks on `media_assets`, `media_final_sources`). `0036_studio_localization`: two tables, `studio_edits.voice_artifact_id`, `organizations.auto_localization_enabled` (default false), one wider CHECK. No existing row changes |
| New code that runs for existing work | the import worker calls `localize.on_import` when it completes a source: one query while the cap is off. Lineage: rows recorded by the system (`content_match`, and later `render`) are kept, as before |
| `.env`, compose, mounts | no change |
| Rollback | redeploy the previous images **after** `alembic downgrade 0034_source_categories` (both downgrades drop only the new tables and columns; they refuse if a Studio final exists, which cannot be the case in stage A). Or restore the pre-deploy dump |

### Stage B: what is **not written yet**

The Synology compose file is unchanged in this branch. It needs, once 6.1 is decided:

1. `AFFILIO_STUDIO_HOST_PATH` and a `studio` mount: read-only in `api`, `exporter`, `publisher`
   (they read finals from it), with `MEDIA_STUDIO_PATH=/data/studio`.
2. `STUDIO_AUTO_LOCALIZATION_ENABLED` passed to the containers (default `false`).
3. The reach for the PC (6.1).

The deploy script uses one compose file and stops when a required variable is missing, so the
share and the `.env` line come first, then the deploy.

### Stage C: prepared in the repository

| File | For |
|------|-----|
| `infrastructure/docker/studio-worker/Dockerfile.gpu` | the PC's image: the NAS's image plus PyTorch cu132, transformers 4.57.6, silero-vad, vieneu 3.8.7, Be Vietnam Pro (Noto Sans as fallback) |
| `infrastructure/docker/studio-worker/docker-compose.gpu.yml` | the worker on the PC: GPU, sources read-only, Studio read-write, models folder, no published port |
| `infrastructure/docker/studio-worker/worker-role.sql` | the PC's database account: queue rights for edits and localizations, no right to create a final |
| `docs/deployment/studio-pc-worker.md` | mounts, tunnel, checks, recovery |

Trial build on the PC (2026-12-10, from commit `971aa32`): the API image 1.1 GB, the GPU image
11.3 GB. Inside the container: PyTorch 2.15 cu132 sees the RTX 5060 Ti, ffmpeg 5.1.9, Noto Sans
present and accepted by Studio's font check. No job was run in the container.

Models (Whisper large-v3, VieNeu-TTS v3 Turbo and its audio tokenizer) are fetched into the
mounted models folder on the first run, then `HF_HUB_OFFLINE=1`. The PC already holds them in
`~/.cache/huggingface` from the trials.

## 3. Steps

| # | Who | Step |
|---|-----|------|
| 1 | operator | 3.1 read-only checks |
| 2 | Claude (local) | merge `studio-v1-localize` into `main` (fast-forward), full checks, `nas:dry-run` from a clean clone |
| 3 | Claude | `nas:sync` from that clean clone |
| 4 | operator | pin the running images (`:pre-s1`); `pnpm nas:deploy check` |
| 5 | operator | `pnpm nas:deploy deploy` (takes a `pre-deploy-*.dump`) |
| 6 | both | section 4 checks for stage A |
| 7 | — | **stop.** Stages B–D are planned in detail after 6.1 is decided and stage A has run a few days |

### 3.1 Before anything (operator, read-only)

```
sudo docker ps --filter label=com.docker.compose.project=affilio --format '{{.Names}}\t{{.Status}}'
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "
select 'schema', version_num from alembic_version
union all select 'live publishing on', count(*)::text from organizations where live_publishing_enabled
union all select 'source imports not finished', count(*)::text from media_uploads where purpose = 'source' and status in ('created','uploading','uploaded','verifying','finalizing')
union all select 'sources', count(*)::text from studio_assets where source_platform is not null"
sudo grep -c '^ANTHROPIC_API_KEY=.' /volume1/docker/affilio/infrastructure/docker/synology/.env
```

Expected: five services up and healthy; schema `0034_source_categories`; no import in flight;
one line for the key (its value is not shown). Live publishing: switch it off in Settings before
the deploy, as every deploy (ADR 0015).

### 3.2 Stop conditions

Do not deploy, and say so, when: the schema is not `0034`; an import or a Reel upload is in
flight; the daily backup is older than a day or failed; `nas:deploy check` reports anything;
the full local checks are not green on the exact commit that is synced.

## 4. Checks after stage A

| Check | Expected |
|-------|----------|
| `pnpm nas:status` | new revision, five services healthy |
| schema | `0036_studio_localization` |
| `select count(*) from studio_localizations` | 0 |
| `select count(*) from organizations where auto_localization_enabled` | 0 |
| Settings → Automation | the new switch, off, with "turned off on the server" |
| Videos → Reup → Vietnamese | "No Vietnamese versions yet." |
| Import one Douyin video with the extension | imported as before; no row in `studio_localizations` |
| Today, a publication, an export | unchanged |
| api and worker logs | no error mentioning `studio`, `localize` or `edits` |

## 5. Verified, and not

| | |
|--|--|
| Verified locally | API suite with a database (1167 passed on `971aa32`), web tests (114), lint, typecheck, build; migrations up, down, up on a scratch database |
| Verified on the PC | recognition and voice on the GPU with AFFILIO's own adapters; one real source end to end (recognition, script by Claude through the server route, voice, render, hand-off) with a pilot database on the laptop and files on the PC's SSD |
| **Not verified** | the worker loop on the PC with real models; anything over the SMB share; the tunnel; the restricted database account outside tests; the publisher and exporter reading the Studio folder in their containers; the GPU image beyond a build and an import check; the 20-video pilot; Vietnamese quality by ear |

## 6. Decisions

### 6.1 How the PC reaches PostgreSQL and the API: option A (owner, 2026-12-10)

Neither is reachable from the LAN today, on purpose: PostgreSQL has no published port, the API
has none either, and the web container's `/api` proxy does not forward the `Authorization`
header, so an integration key cannot be used through port 3080. The only path that carries a
key today is the internal `affilio-ingest` network used by the MeoScout bridge.

| Option | What it takes | Remark |
|--------|---------------|--------|
| **A. Loopback ports and one SSH tunnel (recommended)** | compose publishes `127.0.0.1:<port>` for postgres and api; a DSM user limited to those two forwards; the PC keeps one `ssh -N -L … -L …` service | nothing listens on the LAN; the same idea `studio-pc-worker.md` already proposes for the database. Needs the "no ports" rule and its test relaxed to "loopback only" |
| B. Forward `Authorization` in the web proxy for the two worker routes | a small change in `apps/web`; still needs a path for the database | the routes would also be reachable through the public Cloudflare tunnel. Not recommended |
| C. A forwarder container under a compose profile | a new image on the NAS (for example socat) joining the default network | keeps "no ports" on postgres and api themselves; adds a dependency to pull and maintain |

### 6.2 Others

1. **Merge into `main`**: approved 2026-12-10; done locally (fast-forward).
2. **Font: Be Vietnam Pro** (owner, 2026-12-10). Regular and Bold with their licence are in
   `infrastructure/docker/studio-worker/fonts/` (SIL OFL 1.1, from the Google Fonts
   repository) and are copied into the GPU image; Noto Sans stays as the fallback.
3. **Daily limit and cost limit** for production: defaults are 50 videos a day and 0.20 USD a
   video. Still open.
4. **Who may see the PC's key**: it is created on the NAS by the operator and typed into the
   PC's `.env`.

## 7. Rollback, per stage

| Stage | Back |
|-------|------|
| A | downgrade to `0034`, redeploy `:pre-s1`; or restore the pre-deploy dump |
| B | remove the `.env` lines, redeploy; the share and its files stay |
| C | `docker compose down` on the PC; queued work waits; revoke the integration key in Settings; `DROP OWNED BY` and `DROP ROLE` for the worker account |
| D | the organization's switch off stops new requests at once; the cap off does the same without the app; what was already made stays as finals awaiting review |
