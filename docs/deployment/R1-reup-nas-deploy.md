# NAS deployment plan: Studio F0, Reup R0A–R0C, Douyin R1/R1B

Status: **prepared, awaiting the owner's approval. Nothing below has been run on the NAS.**
Prepared 2026-12-02 from read-only checks.

## 0. What is deployed

| | |
|--|--|
| NAS now | `95037fd` (synced and deployed 2026-12-01), schema head `0027_ai_captions_horizon` |
| Local `main` | `nas-r1-prep` merged 2026-12-03 (fast-forward, local only, not pushed): `cacb2df` + `1a5747d` + this plan |
| Verified on `cacb2df` | backend 1021 passed (0 skipped); web 104; extension 13; lint, typecheck clean; production build 2/2; deploy-script tests 26 passed on `nas-r1-prep` |
| New migrations | `0028`–`0033`, all additive (section 6) |
| New services | none. The existing `worker` places Reup sources and makes their thumbnails; previews are served by `api` from the original file |
| Not deployed | Studio worker (CFR working copies, shot analysis). By design it runs on a dedicated PC (`studio-pc-worker.md`), which is not set up. Without it, sources stay "Waiting" in the library, and "Sources ready" on the Overview stays 0. Import, preview, projects, finals, confirmation and the Douyin extension work. `MEDIA_STUDIO_PATH` stays unset. |
| Unchanged | publisher, exporter, web, postgres. The live-publishing cap in `.env` is `true` (found 2026-12-03); the switch in Settings → Automation is off and no upload was in flight (`0,0`). This deployment changes neither |

## 1. Read-only findings

| Check | Result |
|-------|--------|
| `/volume1/ContentFactory/affilio` | does not exist |
| `/volume1/ContentFactory` | share root, `drwxrwxrwx+`: ACL mode, every user can write, inherited by new children |
| Existing uploads root | `/volume1/ContentFactory/fashion/AFFILIO_UPLOADS`, `1026:100`, mode 750, no ACL (Linux mode), with `staging/` and `ready/` |
| Containers | run as uid 1026 / gid 100 (`hoangtuhanhphuc:users`), not in `administrators`. They can write only Linux-mode folders owned by 1026:100 (proven on uploads, thumbnails, exports) |
| Volume | everything on `/volume1` (13 T, 11 T free); staging → final is a same-volume rename |
| Compose | unchanged since `95037fd`. Services: postgres, api, worker, publisher, exporter (profile `exports`), web. No sources mount, no Studio worker |
| Public URL | `https://app.aaffilio.online` (Cloudflare Tunnel `affilio-nas` → `affilio-web` `192.168.1.3:3080`, `/api` proxied same-origin). Checked: `/login` 200, `/api/v1/system/info` 200, `environment: production`, database ok, no Cloudflare Access in front |
| Backups | daily dump `daily-20261202-030001.dump` ok; `nas:deploy deploy` also takes a `pre-deploy-*.dump` first |

## 2. Why `CORS_ORIGINS` must change

The extension (0.3.x) calls the API itself: its service worker sends `fetch` to
`<AFFILIO>/api/v1/...` with the operator's session cookie (status check, `/studio/reup/imports`,
chunk uploads). Chrome sends `Origin: chrome-extension://<id>`. The API's CSRF check
(`api/deps.py`, `_check_csrf`) accepts a cookie-authenticated POST/PATCH only from an origin in
`CORS_ORIGINS` or the request's own host.

Measured on the local stack, with the same session and the same POST:
- origin `chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib`, listed: 200;
- origin `chrome-extension://aaaa…`, not listed: 403 `csrf_rejected`;
- GET requests are not checked.

So the extension's fixed origin must be added; nothing in the code changes.

Limits:
- The extension ID is fixed by the public key in the manifest. Anyone who loads an unpacked copy
  with that key gets the same origin, but it acts only in a browser where the operator is signed
  in to AFFILIO.
- Keep the extension to operator machines.

## 3. Exact changes

### 3.1 Repository (`nas-r1-prep`, merged into local `main` after approval; travels with the sync)

`infrastructure/docker/synology/docker-compose.yml`:

| Service | `/data/sources` | env |
|---------|-----------------|-----|
| api | read-only, plus read-write bind of `…/sources/staging` | `MEDIA_SOURCES_PATH=/data/sources` |
| worker | read-write (the only process that places sources) | `MEDIA_SOURCES_PATH=/data/sources`, `MEDIA_SOURCES_WRITABLE=true` |
| publisher, exporter, web | not mounted | none |

`scripts/nas-deploy-remote.sh` (preflight):
- requires `AFFILIO_SOURCES_HOST_PATH`, the folder and `staging/`, none a symlink;
- refuses a folder inside originals, proxies, finals or uploads.

Also `.env.example`.

### 3.2 NAS storage (operator, sudo)

Run block by block. Each block names what must be seen before going on. Nothing here is
recursive, and nothing touches an existing folder.

**Block 1, read-only: the starting state.**
```
P=/volume1/ContentFactory/affilio
S=$P/sources
ls -ld /volume1/ContentFactory "$P" 2>&1
id hoangtuhanhphuc
sudo /usr/syno/bin/synoacltool -get /volume1/ContentFactory > /tmp/cf-acl-before.txt; wc -l /tmp/cf-acl-before.txt
df -h /volume1 | tail -1
```
Go on only if all of these hold. Otherwise **stop** and report the output:
- `/volume1/ContentFactory` is listed, and `$P` is "No such file or directory";
- `id` shows `uid=1026` and `gid=100(users)`;
- `/tmp/cf-acl-before.txt` is not empty.

**Block 2: three new folders.** `mkdir` has no `-p` on purpose: it fails if a folder is already
there. If any line prints an error, **stop**; do not continue with the next line.
```
sudo mkdir "$P" && sudo mkdir "$S" && sudo mkdir "$S/staging" && echo "created 3"
sudo chown 1026:100 "$P" "$S" "$S/staging" && echo "owner set"
sudo chmod 750 "$P" "$S" "$S/staging" && echo "mode set"
```

**Block 3, read-only: the gate.**
```
stat -c '%n %u:%g %a' "$P" "$S" "$S/staging"
for d in "$P" "$S" "$S/staging"; do echo "$d: $(sudo /usr/syno/bin/synoacltool -get "$d" 2>&1 | head -1)"; done
ls -ld "$P" "$S" "$S/staging"
sudo -u '#1026' -g '#100' test -w "$S" && sudo -u '#1026' -g '#100' test -w "$S/staging" && echo "1026:100 can write"
sudo /usr/syno/bin/synoacltool -get /volume1/ContentFactory | diff /tmp/cf-acl-before.txt - && echo "share ACL unchanged"
sudo find "$P" -mindepth 1 | sort
```
Pass means all of:
- `stat`: three lines ending `1026:100 750`;
- `synoacltool`: "It's Linux mode" for all three;
- `ls -ld`: `drwxr-x---` with **no** trailing `+`;
- "1026:100 can write" and "share ACL unchanged" are printed;
- `find` lists exactly `$S` and `$S/staging`.

**Stop conditions.** On any of these, stop, change nothing more, and report the output:
- a folder shows an ACL (`+` in `ls`, or `synoacltool` prints entries): the containers could not
  write there. Do not add ACL entries, and do not run `chmod -R`, `chown -R` or
  `synoacltool -del` on your own;
- owner or mode differs from `1026:100 750`;
- the share ACL diff prints any line;
- `find` lists anything else.

The folders are empty at this point, so leaving them in place is harmless. Removing them
(`rmdir`, deepest first) or using the fallback location `/volume1/docker/affilio/sources` (same
blocks with `P=/volume1/docker/affilio`) each needs the owner's approval first.

Optional: exclude the folder from DSM indexing (Synology Photos / Universal Search) so it does
not index source videos.

### 3.3 NAS `.env` (operator; mode 600, never synced)

Read the current value first:
```
E=/volume1/docker/affilio/infrastructure/docker/synology/.env
sudo grep -nE '^(CORS_ORIGINS|AFFILIO_SOURCES_HOST_PATH|MEDIA_STUDIO_PATH|META_LIVE_PUBLISHING_ENABLED)=' "$E"
```

Expected: `CORS_ORIGINS=https://app.aaffilio.online` and the other two absent.
`META_LIVE_PUBLISHING_ENABLED` is `true` on the NAS (the server cap, R1.7) and is left as it is.
Then:
```
sudo cp -p "$E" "$E.before-reup"
echo 'AFFILIO_SOURCES_HOST_PATH=/volume1/ContentFactory/affilio/sources' | sudo tee -a "$E" >/dev/null
sudo sed -i 's#^CORS_ORIGINS=https://app.aaffilio.online$#CORS_ORIGINS=https://app.aaffilio.online,chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib#' "$E"
sudo grep -nE '^(CORS_ORIGINS|AFFILIO_SOURCES_HOST_PATH)=' "$E"
```

If `CORS_ORIGINS` has another value, do not run the `sed`: append `,chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib`
to it by hand.

## 4. Order of operations

| # | Who | Step |
|---|-----|------|
| 1 | Claude (local) | merge `nas-r1-prep` into `main` (fast-forward); rerun `tests/test_nas_deploy_script.py`; `pnpm nas:dry-run` |
| 2 | operator | 3.2 storage, with its gate |
| 3 | operator | 3.3 `.env` |
| 4 | Claude | `pnpm nas:sync`. Sends source only; the working tree carries the owner's local `README.md` and `docs/deployment/R1-autopilot-deploy.md` edits, as before |
| 5 | operator | `pnpm nas:deploy check` (preflight, changes nothing). It needs sudo while the live-publishing cap is `true`: the check reads Settings from the database through Docker. Without sudo it refuses with "the database could not be checked" |
| 6 | operator | confirm live publishing is still off in Settings and nothing is uploading (the preflight refuses otherwise, because the cap is `true`); pin the running images (6.1), then `pnpm nas:deploy deploy` (sudo once): pre-deploy dump, build, api runs `alembic upgrade head` (0028 → 0033), health checks |
| 7 | both | section 5 checks |

## 5. Checks after deployment

1. `pnpm nas:status`: revision `cacb2df…` plus the prep commits, all containers healthy.
2. Schema (operator): `sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc 'select version_num from alembic_version'` → `0033_reup_projects`.
3. `https://app.aaffilio.online/api/v1/system/info` → 200, database ok.
4. Mount gate (operator):
   - `sudo docker exec affilio-api sh -c 'touch /data/sources/x'` must fail (read-only).
   - `sudo docker exec affilio-api sh -c 'touch /data/sources/staging/.probe && rm /data/sources/staging/.probe'` must work.
   - `sudo docker exec affilio-worker sh -c 'touch /data/sources/.probe && rm /data/sources/.probe'` must work.
5. AFFILIO, signed in as an admin:
   - **Videos → Reup** opens with no "Importing is not set up" message.
   - If there is no workspace yet, create one in **Studio** (an internal workspace). This is
     the first Studio row in production.
6. Import one small video by drag and drop. It appears in the Library with a thumbnail, and its
   preview plays. Status "Waiting" is expected without a Studio worker.
7. Extension in Chrome:
   - options page: `https://app.aaffilio.online` → **Save and allow** → "Connected as …";
   - on Douyin, **Send to AFFILIO** on one video you may use → "Imported", in the Library;
   - send it again → "Already imported".
8. Regression:
   - an ordinary editor upload (Upload videos) completes;
   - Today and the publishing queue load;
   - live publishing is as before: off in Settings unless the owner switched it on.
9. `sudo docker logs --since 30m affilio-worker | grep -iE 'error|traceback'` shows nothing new.

## 6. Rollback

Revised 2026-12-03. Rules that hold for every path:

- **A schema downgrade is not a rollback once Studio or Reup has been used.** Downgrades
  `0033` → `0028` delete rows, and three of them also rewrite rows that existed before:
  `0031` sets finals with lineage back to `pending_review`, `0032` marks uploads as `duplicate`,
  `0028` removes the workspace link from client footage. The test-suite runs the downgrades on
  an empty schema only (`test_downgrade_then_upgrade_roundtrip`); none was run against used data.
- Old images (`95037fd`, head `0027`) cannot run on the new schema, and `nas:deploy rollback`
  refuses until the schema equals the old image's head. It never downgrades or restores itself.
- So once data exists, the schema stays at `0033` and problems are contained or fixed forward.
- Files on disk (sources, uploads, thumbnails) are never touched by any path here.
- Nothing is deleted without the owner's approval at that moment.

### 6.1 Before the deploy (operator, part of step 6)

`nas:deploy deploy` re-tags `:latest` as `:previous` on every run. If a deploy fails after the
build and is started again, `:previous` becomes the new image and the old one loses its tag.
Pin the running images under a name the script never touches:
```
sudo docker tag affilio-api:latest affilio-api:pre-reup
sudo docker tag affilio-web:latest affilio-web:pre-reup
sudo docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep -E '^affilio-(api|web):'
```
`:latest` and `:pre-reup` must show the same ID per image.

If a deploy stops with an error: read the message, run `pnpm nas:status`, and report. Do not
start `deploy` a second time before the cause is known.

### 6.2 Which path: count what exists (operator, read-only)

```
sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc "
select 'workspaces', count(*) from workspaces
union all select 'studio_projects', count(*) from studio_projects
union all select 'studio_assets', count(*) from studio_assets
union all select 'studio_workers', count(*) from studio_workers
union all select 'studio_ingest_runs', count(*) from studio_ingest_runs
union all select 'source_or_import_assets', count(*) from media_assets where asset_kind in ('source','import')
union all select 'assets_in_a_workspace', count(*) from media_assets where workspace_id is not null
union all select 'final_sources', count(*) from media_final_sources
union all select 'usage_confirmations', count(*) from media_usage_confirmations
union all select 'source_uploads', count(*) from media_uploads where purpose = 'source'
union all select 'project_sources', count(*) from studio_project_sources
union all select 'project_uploads', count(*) from studio_project_uploads"
```

- **Every count 0** → path A is allowed.
- **Any count above 0** → path A is closed. Use path B.
- The query fails → treat as "data exists" and use path B.

### A. Nothing has been created yet: back to the old images

Order matters: `rollback` runs the preflight of the source tree on the NAS, which is the new
one. Keep `AFFILIO_SOURCES_HOST_PATH` in `.env` and the three folders in place until the end.

1. Run 6.2 again right before starting; every count must be 0.
2. Fresh dump:
   ```
   sudo docker exec affilio-postgres pg_dump -U affilio -d affilio --format=custom --compress=6 > /volume1/docker/affilio/backups/before-downgrade-$(date +%Y%m%d-%H%M%S).dump
   ```
3. Schema back, with the **current** image:
   ```
   cd /volume1/docker/affilio
   sudo docker compose -p affilio -f infrastructure/docker/synology/docker-compose.yml --env-file infrastructure/docker/synology/.env run --rm --no-deps api alembic downgrade 0027_ai_captions_horizon
   sudo docker exec affilio-postgres psql -U affilio -d affilio -Atc 'select version_num from alembic_version'
   ```
   The last line must print `0027_ai_captions_horizon`. If the downgrade prints an error, stop:
   it runs in a transaction, so check `alembic_version` and report before anything else.
4. Make sure `:previous` is the old image, then roll back:
   ```
   sudo docker tag affilio-api:pre-reup affilio-api:previous
   sudo docker tag affilio-web:pre-reup affilio-web:previous
   ```
   `pnpm nas:deploy rollback` (it checks the schema against the image before switching).
5. `.env`: leave both new lines. The old images ignore them, and the compose file on the NAS
   needs `AFFILIO_SOURCES_HOST_PATH`. Removing the extension's origin from `CORS_ORIGINS` is
   optional. The empty folders stay unless the owner approves `rmdir`.

### B. Studio or Reup data exists: keep the schema, keep the data

No downgrade and no restore. In order of preference:

**B1. Contain (no code change, everything kept).**
- Extension only: remove `,chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib` from
  `CORS_ORIGINS` in `.env`, then recreate the api alone:
  ```
  cd /volume1/docker/affilio
  sudo docker compose -p affilio -f infrastructure/docker/synology/docker-compose.yml --env-file infrastructure/docker/synology/.env up -d --no-build --no-deps api
  ```
  The extension then gets `csrf_rejected` on every send. Imports from the web page still work.
  Putting the origin back the same way undoes it.
- One service misbehaves: stop that container only (`sudo docker stop affilio-worker` or
  `affilio-publisher`). Rows and files stay; uploads and imports wait in staging, schedules are
  held (`PUBLISHER_OVERDUE_POLICY=review`). `sudo docker start <name>` resumes.
- Reup itself cannot be switched off by `.env` (`MEDIA_SOURCES_PATH` is set in the compose
  file). Until a fix is deployed, the team simply does not import.

**B2. Fix forward.** Patch locally, run the full checks, `pnpm nas:sync`, `pnpm nas:deploy deploy`.
The deploy takes its own `pre-deploy-*.dump` first, and migrations only move forward.

**B3. The release breaks ordinary work and no fix is close.** There is still no old image to
return to. Stop the failing service (B1), keep the rest running, and fix forward. The cap
in `.env` is `true`: if live publishing is on in Settings at that time, a stopped publisher
holds real posts until it is started again, so check Settings before stopping it.

**B4. Downgrade with data: owner's explicit decision only, and it loses data.** Listed so that
nobody improvises it:
1. Stop the writers: `sudo docker stop affilio-api affilio-worker affilio-publisher`.
2. Take the dump from A.2 and check its size is not 0. From here it is the only copy of the
   Studio and Reup rows.
3. Downgrade only as far as the table below requires, then deploy an image whose head equals
   that revision (it must be built; only `95037fd` = `0027` exists today).
4. What cannot be undone afterwards: the removed rows are not merged back by any script.
   Restoring the dump later replaces the whole database and drops every write made since.
   Source files stay in the sources folder but no row points to them.

Restoring `pre-deploy-*.dump` (`scripts/db-restore.sh`) is the same kind of decision: it brings
back the exact pre-deploy state and loses every write since, ordinary publishing work included.

### What each downgrade removes or rewrites

| Downgrade | Removes | Rewrites in older tables |
|-----------|---------|--------------------------|
| 0033 → 0032 | Reup project lists, project ↔ final links, `studio_projects.kind` | nothing |
| 0032 → 0031 | source-import upload records | a final stored in two scopes keeps one; the others become `duplicate` |
| 0031 → 0030 | source rows, lineage, usage confirmations, source metadata | finals with lineage go back to `pending_review` |
| 0030 → 0029 | Studio worker machines | nothing |
| 0029 → 0028 | ingest runs, lane columns | nothing |
| 0028 → 0027 | all Studio tables and workspaces, imported assets | client footage loses its workspace and shows in the library |

## 7. Operator-only steps (sudo)

- 3.2: folders and their gate.
- 3.3: `.env` lines.
- Step 6: `pnpm nas:deploy deploy`.
- Section 5: checks 2, 4 and 9.
- Step 6: the image pin (6.1).
- Any rollback: the count in 6.2, then path A or B.

Claude runs locally:
- the merge;
- `nas:dry-run`, `nas:sync` and `nas:status`. These need no sudo, and `nas:sync` only after
  approval. `nas:deploy check` is the operator's while the cap is `true` (step 5).
