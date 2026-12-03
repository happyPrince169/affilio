# NAS deployment plan: R1D source categories, AI categorising, extension 0.4–0.5

Status: **deployed 2026-12-03 09:51 UTC at `44ac3051ca11`.** Steps 1–5 done; section 4: the
read-only checks passed (five services restarted and healthy, postgres untouched, schema
`0034_source_categories`, four columns, no row filled by the migration, logs clean); the app
checks and section 5 (validation) are still open. Rollback images: `:pre-r1d`
(`e0b98a80c1e3`, `a4ac7cb8af7f`, schema head `0033`, verified before the deploy). Covers the local branch `reup-extension-batch-04`: R1C (extension queue), the Reup
Library and phone fixes, and R1D (migration `0034`).

## 1. State found (read-only, 2026-12-03)

| Check | Result |
|-------|--------|
| NAS source and last deploy | `14add7292882`, clean, deployed 2026-12-03 04:52 UTC |
| Schema | `0033_reup_projects` at that deploy; confirm again in 3.1 |
| Public site | `/api/v1/system/info` 200, database ok. `/api/v1/studio/reup/categories` answers 404: the route is not there yet, as expected |
| `ANTHROPIC_API_KEY` in the NAS `.env` | one line with a value (the value was not read). `AI_CAPTION_MODEL` is not set, so the default model is used |
| Backups | daily dump `daily-20261203-030001.dump` ok; `pre-deploy-20261203-114638.dump` from this morning. `nas:deploy deploy` takes a new `pre-deploy-*.dump` |
| Rollback images | `:previous` and `:pre-reup` are the images of `95037fd` (schema `0027`). The images running now have no tag of their own yet (3.2) |
| Sources on disk | 5 files under `/volume1/ContentFactory/affilio/sources` |
| Not checked without sudo | container state, live schema revision, product categories, imports in flight (3.1) |

## 2. What is deployed

| | |
|--|--|
| Migration | `0034_source_categories`: four nullable columns on `studio_assets`, one index, one foreign key. No existing row changes |
| Services rebuilt | api, worker, publisher, exporter, web (one image for the first four). postgres is not restarted |
| New behaviour in the worker | after thumbnails, one waiting source per pass is sent to Claude for a category. Only sources somebody asked AI about |
| `.env` | no change. AI uses the key already there |
| Storage, compose, mounts | no change |
| Extension | loaded from the operator's computer, not from the NAS. 0.5 works against the old and the new AFFILIO |

## 3. Steps

| # | Who | Step |
|---|-----|------|
| 1 | operator | 3.1 read-only checks |
| 2 | Claude (local) | merge `reup-extension-batch-04` into `main` (fast-forward), rerun the full checks, `nas:dry-run` from a clean clone |
| 3 | Claude | `nas:sync` from that clean clone |
| 4 | operator | 3.2 pin the running images; `pnpm nas:deploy check` |
| 5 | operator | `pnpm nas:deploy deploy` |
| 6 | both | section 4 smoke tests |
| 7 | operator | section 5 validation with 20 videos |

Each step needs its own approval, as on 2026-12-03.

### 3.1 Before anything (operator, read-only)

```
sudo docker ps --filter label=com.docker.compose.project=affilio --format '{{.Names}}\t{{.Status}}'
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "
select 'schema', version_num from alembic_version
union all select 'live publishing on / uploads in flight', (select count(*) from organizations where live_publishing_enabled) || ',' || (select count(*) from publication_uploads where phase not in ('published','failed','abandoned'))
union all select 'source imports not finished', count(*)::text from media_uploads where purpose = 'source' and status in ('created','uploading','uploaded','verifying','finalizing')
union all select 'sources', count(*)::text from studio_assets where source_platform is not null
union all select 'product categories (active)', count(*)::text from content_categories c join content_categories r on r.id = c.parent_id where c.facet = 'product_category' and c.status = 'active'"
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "select c.name from content_categories c where c.facet = 'product_category' and c.parent_id is not null and c.status = 'active' order by 1"
```

Go on only if: six containers healthy; schema `0033_reup_projects`; `0,0`; no import unfinished.
Otherwise stop and report.

Zero product categories does not block the deploy, but the Category choice stays hidden and AI
has nothing to choose from: create them first (Settings → categories) or right after.

### 3.2 Pin the running images (operator)

`:previous` is overwritten by every deploy, and `:pre-reup` is two releases back.
```
sudo docker tag affilio-api:latest affilio-api:pre-r1d
sudo docker tag affilio-web:latest affilio-web:pre-r1d
sudo docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E '^affilio-(api|web):(latest|pre-r1d)'
```
`:latest` and `:pre-r1d` must show the same ID per image (`e0b98a80c1e3`, `a4ac7cb8af7f`).

Then prove the pinned api image starts and which schema it needs. This runs a throwaway
container with no network and no database, and changes nothing:
```
sudo docker run --rm --network none --entrypoint python affilio-api:pre-r1d -c 'from alembic.config import Config; from alembic.script import ScriptDirectory; print(ScriptDirectory.from_config(Config("alembic.ini")).get_heads())'
```
It must print `('0033_reup_projects',)`. If it prints anything else or fails, **stop**: the
rollback target is not what this plan assumes.

A tag is a second name for an image already on the NAS: it copies nothing, and the image cannot
be removed while a tag points to it. Nothing in the deploy script removes or prunes images.

### 3.3 Deploy (operator)

`pnpm nas:deploy check`, then `pnpm nas:deploy deploy`. The cap `META_LIVE_PUBLISHING_ENABLED`
is `true`, so both need sudo and refuse unless live publishing is off in Settings and nothing is
uploading. An export running at that moment may be interrupted by the exporter restart.

If the deploy stops with an error: read the message, `pnpm nas:status`, report. Do not start it a
second time before the cause is known.

### 3.4 Order and compatibility

- The deploy applies `0034` while the old containers are still running, then replaces them.
  The old code works on the new schema in that window: the columns are nullable and it never
  names them.
- An import begun under the old release and finished by the new worker is read with the new
  fields empty.
- The reverse does not hold (section 6, Limits): an import begun under the new release cannot be
  finished by the old one.
- The extension and AFFILIO can be updated in either order.
- Rehearsed locally on a copy of a demo database at `0033` (71 sources, 72 uploads, 6
  categories): upgrade, downgrade and upgrade again; row counts and a checksum of the existing
  `studio_assets` columns were identical each time, and no new column was filled.
- `ALTER TABLE … ADD COLUMN` (nullable, no default) rewrites nothing. The foreign key and index
  are built on `studio_assets`, which has a handful of rows on the NAS.

### 3.5 What AI categorising does to the worker

- The worker does one thing at a time. Order in each pass: library scans, editor uploads,
  deletions, source imports, thumbnails, and only when none of those had work, **one** AI request.
- While Claude is asked, the worker does nothing else. The call is cut at 30 seconds with one
  retry, so an import or thumbnail that arrives meanwhile waits about a minute at worst, then
  goes first.
- A backlog of AI requests does not starve anything: after each request the higher steps are
  looked at again.
- Not affected at all: previews and the Library (api), publishing (publisher), exports
  (exporter). They are other containers.
- The worker's health check allows 120 seconds between passes; one AI request stays inside it.
- No AI request is made unless someone chose "AI chooses" for a video.

## 4. Smoke tests after the deploy

Operator, read-only:
```
sudo docker ps --filter label=com.docker.compose.project=affilio --format '{{.Names}}\t{{.Status}}'
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc 'select version_num from alembic_version'
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "select column_name from information_schema.columns where table_name = 'studio_assets' and column_name in ('category_id','category_origin','category_ai_state','source_details') order by 1"
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "select count(*) from studio_assets where category_id is not null or category_ai_state is not null or source_details is not null"
sudo docker logs --since 15m affilio-worker 2>&1 | grep -ciE 'error|traceback'
sudo docker logs --since 15m affilio-api 2>&1 | grep -ci 'traceback'
```
Expected: five services restarted and healthy, postgres untouched; `0034_source_categories`; the
four column names; `0` (nothing was filled in by the migration); `0` and `0`.

Claude, without sudo: `nas:status` shows the new revision; `/api/v1/system/info` 200;
`/api/v1/studio/reup/categories` answers 401 without a session (the route exists).

In the app and in Chrome:

| # | Do | Expected |
|---|----|----------|
| 1 | Videos → Reup | opens on **Library**; the five existing videos, no category |
| 2 | Open a video on a phone | the card fits the screen |
| 3 | Category filter → No category | the same five |
| 4 | On one card choose a category, Save | the badge on the card; "Category chosen by a person" |
| 5 | Reload the extension (0.5.0) and a Douyin tab | a **Category** choice on the panel, with "AI chooses" |
| 6 | Choose a category, **Send to AFFILIO** on a new video | in the Library with that category, and the page details on its card |
| 7 | Choose **AI chooses**, send another | "AI choosing…", then within about two minutes a category with "· AI" (or none) |
| 8 | Add two to the queue, **Send all** | both imported with the category they were added with |
| 9 | Regression: an ordinary editor upload; Today; the publishing queue | as before |
| 10 | A project's final upload | the product category its sources share is offered |

## 5. AI categorising: validation with 20 videos

Purpose: decide whether AI's choices are good enough to rely on, before using it at volume. Run
after section 4 passes. About 20 Claude calls.

**Before starting**, write down the expected answer for each video (a category, a set of
acceptable categories, or "none"). Do not look at AI's answer first.

| Group | Videos | What they are | Expected |
|-------|--------|---------------|----------|
| A. Clear | 8 | two each from at least four product categories, the product plainly shown | that category |
| B. Ambiguous | 4 | fit two categories (e.g. a sports outfit: fashion or fitness) | either of the two written down |
| C. No clear product | 4 | pets, comedy, scenery, talk without a product | **none** |
| D. Missing metadata | 2 | imported with **Import videos** in AFFILIO (a file only: no description, hashtags or creator), then "Let AI choose" on the card | the category, from the frame and title alone, or none |
| E. A person decides meanwhile | 2 | sent with "AI chooses"; open the card at once and choose a category by hand | the person's choice stays, marked as a person's |

Record per video: group, expected, AI's answer, right/wrong, minutes until the answer, anything odd.

Read the results (operator, read-only):
```
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "select coalesce(c.name,'(none)'), coalesce(a.category_origin,'-'), coalesce(a.category_ai_state,'-'), count(*) from studio_assets a left join content_categories c on c.id = a.category_id where a.source_platform is not null group by 1,2,3 order by 1,2"
sudo docker logs --since 2h affilio-worker 2>&1 | grep -c 'reup.categorize.failed'
```

Accept when all hold:

| Measure | Threshold |
|---------|-----------|
| Group A right | at least 7 of 8 |
| Group B within the acceptable set | 4 of 4 |
| Group C | at least 3 of 4 "none", and no more than one filed under a category |
| Group D | no failure; a wrong category in at most 1 of 2 |
| Group E | 2 of 2 keep the person's choice |
| Failures ("AI could not choose") | 0 of 20 |
| Time to an answer | under 3 minutes each |

If A or C misses: do not use AI at volume. The usual fixes are clearer category names, fewer
overlapping categories, or a change to the prompt (a code change, deployed like this one).

Limits of this validation: 20 videos say little about rare cases; group E depends on timing and
does not prove the race inside the Claude call (the automated test does that); nothing is measured
about cost beyond the number of calls.

## 6. Rollback

`0034` only adds columns. What they hold after use: the category of each source, who chose it,
and the page details collected at import. Sources, files, lineage, usage confirmations, projects,
finals and the category tree are in other tables and are not touched by either direction.

Irreversible, whatever is done afterwards: Claude calls already made (and paid for), and writes
lost by restoring a dump. Everything else below is reversible or says what it loses.

Old images (`:pre-r1d`, head `0033`) cannot run on schema `0034`, and `nas:deploy rollback`
refuses until the schema equals the old image's head.

### Decide (operator, read-only)

```
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "
select 'sources with a category', count(*) from studio_assets where category_id is not null
union all select 'sources waiting for or failed by AI', count(*) from studio_assets where category_ai_state is not null
union all select 'sources with page details', count(*) from studio_assets where source_details is not null
union all select 'source imports not finished', count(*) from media_uploads where purpose = 'source' and status in ('created','uploading','uploaded','verifying','finalizing')"
```

### A. All four counts are 0: back to the old images, nothing lost

1. Fresh dump:
   ```
   sudo docker exec affilio-postgres pg_dump -U affilio -d affilio --format=custom --compress=6 > /volume1/docker/affilio/backups/before-downgrade-$(date +%Y%m%d-%H%M%S).dump
   ```
2. Schema back, with the **current** image:
   ```
   cd /volume1/docker/affilio
   sudo docker compose -p affilio -f infrastructure/docker/synology/docker-compose.yml --env-file infrastructure/docker/synology/.env run --rm --no-deps api alembic downgrade 0033_reup_projects
   sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc 'select version_num from alembic_version'
   ```
   It must print `0033_reup_projects`.
3. `sudo docker tag affilio-api:pre-r1d affilio-api:previous`, the same for `affilio-web`, then
   `pnpm nas:deploy rollback`.

### B. Something was filed: keep the schema

In order of preference:

1. **Contain.** AI only: nobody chooses "AI chooses"; sources already waiting can be given a
   category by hand, which ends the waiting. The whole extension: remove its origin from
   `CORS_ORIGINS` and recreate the api (R1 plan, section 6, B1). One service: stop that container.
2. **Fix forward**: patch, test, sync, deploy.
3. **Downgrade, by the owner's decision only.** It loses every source's category, who chose it,
   and the page details. They are not recoverable except from a dump taken first, and restoring
   that dump replaces the whole database. Steps as in A, after the dump and with the "source
   imports not finished" count at 0.

### Limits

- **Imports in flight.** An import started under the new release stores its category choice and
  details with the upload. The old release refuses such a record when it finishes or retries the
  import. So: no rollback while "source imports not finished" is above 0.
- **Failed imports** started under the new release must not be retried under the old one, for
  the same reason.
- **AI calls already made** cannot be undone; their results are in the columns above.
- The extension is not rolled back by the NAS. 0.5 sends nothing new to an AFFILIO without the
  categories route.
