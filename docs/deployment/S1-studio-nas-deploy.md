# Deployment plan: Studio edits and automatic Vietnamese versions (S1.0–S1.2)

Status: **stage A deployed 2026-12-10 07:45 UTC at `17859a76aff5`** (images
`affilio-api@9f64d64edaf2`, `affilio-web@157e7746f9f6`), by the operator with
`pnpm nas:deploy deploy` after the source was synced from a clean clone. **Stage B deployed
2026-12-10 09:08 UTC at `6368633e7036`** (same image ids: only the compose file changed).
Stages C–D: awaiting approval; nothing of them has been run.

Stage B checks (operator, 2026-12-10): six containers healthy; PostgreSQL and the api listen on
`127.0.0.1:15432` and `127.0.0.1:18000` only (`netstat`), and neither answers over Tailscale;
`/health` 200 on the loopback port; `/data/studio` shows the marker file and refuses a write
("Read-only file system"); schema `0036`, 6 sources (one imported today), nothing lost when the
PostgreSQL container was recreated. `sshd -T`: **`allowtcpforwarding no`**, so the tunnel of
stage C needs that changed for one account (see stage C).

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

### Stage B in detail (prepared on branch `studio-s1-stage-b`, not merged, not deployed)

| | |
|--|--|
| Compose | the Studio folder mounted **read-only** at `/data/studio` in api, worker, publisher and exporter, `MEDIA_STUDIO_PATH` set; the cap `STUDIO_AUTO_LOCALIZATION_ENABLED` (default `false`), the script model and the two limits passed to the containers; PostgreSQL and the api each publish one port on **`127.0.0.1` only** (`15432`, `18000`) |
| `.env` (operator) | one new required line, `AFFILIO_STUDIO_HOST_PATH=/volume1/AffilioStudio`. Without it `nas:deploy check` refuses and nothing changes |
| What changes the day it is deployed | **PostgreSQL is recreated** (its container gains a port): every service is down for about a minute, the data folder is untouched. Studio's footage functions (the Studio tab: add footage) stop answering "no working folder configured"; footage added there waits until a Studio worker runs. Still nothing is localized: the cap is off |
| Guard test | `test_deployment_files_expose_nothing`: no service except web may publish a port that is not bound to `127.0.0.1`; the Studio folder is read-only wherever AFFILIO mounts it |
| Rollback | remove the `.env` line, sync the previous `main`, redeploy. The share and its files stay |

#### B.1 [NAS] The shared folder (operator, DSM)

1. Control Panel → Shared Folder → Create: name `AffilioStudio`, volume 1. No encryption needed.
2. Permissions: the account AFFILIO's containers run as needs **read**; nobody needs write yet
   (the worker's own account comes in stage C). To see which account that is and that it can
   read:

```
sudo docker exec affilio-api id
ls -ldn /volume1/AffilioStudio
```

3. An empty marker file, so a worker can tell the real folder from an empty mount point:

```
sudo touch /volume1/AffilioStudio/.affilio-studio-root
ls -la /volume1/AffilioStudio/
```

#### B.2 [NAS] `.env` (operator)

```
sudo sh -c 'printf "\n# S1 stage B: Studio folder (read-only for AFFILIO)\nAFFILIO_STUDIO_HOST_PATH=/volume1/AffilioStudio\n" >> /volume1/docker/affilio/infrastructure/docker/synology/.env'
sudo grep -n "AFFILIO_STUDIO_HOST_PATH\|STUDIO_AUTO" /volume1/docker/affilio/infrastructure/docker/synology/.env
```

One line with the path; no `STUDIO_AUTO_LOCALIZATION_ENABLED` line (the default is `false`).

#### B.3 Merge, sync, deploy

Claude: merge `studio-s1-stage-b` into `main`, checks, `nas:sync` from a clean clone. Operator:
live publishing off, `docker tag … :pre-s1b`, `pnpm nas:deploy check`, `pnpm nas:deploy deploy`,
live publishing on again.

#### B.4 Checks after stage B (operator)

```
sudo docker ps --filter label=com.docker.compose.project=affilio --format '{{.Names}}\t{{.Status}}\t{{.Ports}}'
sudo netstat -tlnp 2>/dev/null | grep -E ':(15432|18000) '
curl -s -o /dev/null -w 'api on loopback: %{http_code}\n' http://127.0.0.1:18000/health
sudo docker exec affilio-api ls -la /data/studio/
sudo docker exec affilio-api sh -c 'touch /data/studio/x 2>&1 | tail -1'
```

Expected: six containers healthy; the two ports listed with `127.0.0.1:` and never `0.0.0.0:`
or `:::`; `200`; the marker file listed; the `touch` refused ("Read-only file system"). From the
PC, `nc -zv 192.168.1.3 15432` and `nc -zv 192.168.1.3 18000` must be refused.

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

#### Stage C, the part on the NAS (operator; each step needs approval)

To be confirmed before stage C, read-only: does this DSM allow SSH port forwarding at all?

```
sudo sshd -T 2>/dev/null | grep -iE 'allowtcpforwarding|permitopen'
```

DSM lets only administrators sign in over SSH, and often ships `AllowTcpForwarding no`. If
so, either that one setting is changed, or the tunnel uses a key added to an administrator's
`authorized_keys` and restricted **in the key itself**
(`restrict,port-forwarding,permitopen="127.0.0.1:15432",permitopen="127.0.0.1:18000"`), so that
key can open those two forwards and nothing else: no shell, no other port. This is the one
part of option A that depends on what DSM allows; it is not verified yet.

Then: the share account for the worker (read `ContentFactory`, read-write `AffilioStudio`),
`worker-role.sql` and its password, the `studio:register` key. The steps are in
`docs/deployment/studio-pc-worker.md`.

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

## 5b. What was deployed, and what was seen (2026-12-10 and 2026-12-11)

All four stages are live. Each row is a revision that reached production; the NAS part was
run by the operator (`pnpm nas:deploy check`, then `deploy`), the PC part by Claude (image
built in `~/affilio-worker/build`, `AFFILIO_GPU_IMAGE` in `.env`, `docker compose up -d`).

| When (UTC) | Revision | NAS | PC worker | What it brought |
|------------|----------|-----|-----------|-----------------|
| 12-10 13:11 | `7e68edb` | deployed | `7e68edb` | long videos kept as finals; rewrite rounds |
| 12-10 16:00 | `14574f3` | deployed (migration 0037) | `14574f3` | voice-over, dub, subtitles only; speed; Rework; voice-fit fixes |
| 12-11 05:53 | `234d3bd` | deployed | `234d3bd` (06:00) | Chinese on-screen text found by OCR and blurred; recipe version 4 |
| 12-11 06:08 | `378d1ae` | source synced, not deployed | `378d1ae` | a few unfittable lines left unspoken, the voice kept |
| 12-11 06:50 | `e539558` | source synced, not deployed | `e539558` | original set 10 dB under the voice by measured loudness |

The last two change only what the worker executes (`localize.py`), so the API on the NAS still
runs `234d3bd`; its source folder is at `e539558` and the next deploy carries it.

Seen on production:

- Stage C: the tunnel service (`affilio-tunnel.service`, user unit with linger) carries
  PostgreSQL and the API to the PC's loopback; the machine `leosun-pc` was allowed in the
  screen; renders written over SMB are read, hashed and registered by the NAS.
- Stage D: the organization's switch is on. Videos asked for from the Library and by Rework
  were taken by the PC within seconds. Results watched by the owner: a 50 s and a 312 s
  video voiced over; Chinese titles, captions and a disclaimer blurred where they are; the
  original sound under the voice judged right after the loudness fix (owner, 2026-12-11).
- Cost recorded: 3 to 15 cents a video, the higher figures after several reworks (the cost
  of a localization adds up over its reworks; the limit is 20 cents).
- Faults found by these runs and fixed: the Reel-length refusal, the 1 ms rounding in the
  voice fit, a blur strip placed in output coordinates from source coordinates, one
  exclamation costing a video its voice, a fixed cut leaving a loud source as loud as the
  voice. Each is described in `docs/milestones/S1.2-auto-vietnamese-dubbing.md` or ADR 0023.

Rolling the PC back: `.env.bak-7e68edb` and `.env.bak-14574f3` in `~/affilio-worker` hold the
earlier image names; the images themselves are still on the PC.

Not verified: whether `STUDIO_AUTO_LOCALIZATION_ENABLED=true` is written in the NAS `.env`
(the behaviour says so: requests run); that live publishing was switched back on after each
deploy; the publisher and exporter reading a final from the Studio folder (no Studio final
has been approved and posted yet); the 20-video pilot; the recorded cost against the
Anthropic invoice.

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
   video. Still open; a long video reworked several times came to 15 cents (2026-12-11).
4. **Who may see the PC's key**: it is created on the NAS by the operator and typed into the
   PC's `.env`.

## 7. Rollback, per stage

| Stage | Back |
|-------|------|
| A | downgrade to `0034`, redeploy `:pre-s1`; or restore the pre-deploy dump |
| B | remove the `.env` lines, redeploy; the share and its files stay |
| C | `docker compose down` on the PC; queued work waits; revoke the integration key in Settings; `DROP OWNED BY` and `DROP ROLE` for the worker account |
| D | the organization's switch off stops new requests at once; the cap off does the same without the app; what was already made stays as finals awaiting review |
