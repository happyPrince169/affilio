# NAS deployment plan: Studio F0, Reup R0A–R0C, Douyin R1/R1B

Status: **prepared, awaiting the owner's approval. Nothing below has been run on the NAS.**
Prepared 2026-12-02 from read-only checks.

## 0. What is deployed

| | |
|--|--|
| NAS now | `95037fd` (synced and deployed 2026-12-01), schema head `0027_ai_captions_horizon` |
| Local `main` | `cacb2df` (fast-forward of `reup-r1`, local only), plus `nas-r1-prep` (`1a5747d` + this plan) to merge after approval |
| Verified on `cacb2df` | backend 1021 passed (0 skipped); web 104; extension 13; lint, typecheck clean; production build 2/2; deploy-script tests 26 passed on `nas-r1-prep` |
| New migrations | `0028`–`0033`, all additive (section 6) |
| New services | none. The existing `worker` places Reup sources and makes their thumbnails; previews are served by `api` from the original file |
| Not deployed | Studio worker (CFR working copies, shot analysis). By design it runs on a dedicated PC (`studio-pc-worker.md`), which is not set up. Without it, sources stay "Waiting" in the library, and "Sources ready" on the Overview stays 0. Import, preview, projects, finals, confirmation and the Douyin extension work. `MEDIA_STUDIO_PATH` stays unset. |
| Unchanged | publisher, exporter, web, postgres; Meta live publishing stays off |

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

```
S=/volume1/ContentFactory/affilio/sources
sudo /usr/syno/bin/synoacltool -get /volume1/ContentFactory > /tmp/cf-acl-before.txt
sudo mkdir /volume1/ContentFactory/affilio "$S" "$S/staging"       # three new folders, nothing else
sudo chown 1026:100 /volume1/ContentFactory/affilio "$S" "$S/staging"   # explicit paths, never -R
sudo chmod 750 /volume1/ContentFactory/affilio "$S" "$S/staging"        # explicit paths, never -R
# Gate (read-only): 1026:100, 750, Linux mode for all three; share ACL unchanged.
stat -c '%n %U:%G %a' /volume1/ContentFactory/affilio "$S" "$S/staging"
for d in /volume1/ContentFactory/affilio "$S" "$S/staging"; do /usr/syno/bin/synoacltool -get "$d" 2>&1 | head -1; done
diff /tmp/cf-acl-before.txt <(sudo /usr/syno/bin/synoacltool -get /volume1/ContentFactory) && echo "share ACL unchanged"
```

If a folder still reports an ACL instead of "It's Linux mode", **stop**: the containers could not
write. Do not add ACL entries.

- Fallback location: `/volume1/docker/affilio/sources`, same recipe. The empty folders above
  are then removed with `rmdir` under the same approval.
- Optional: exclude the folder from DSM indexing (Synology Photos / Universal Search) so it does
  not index source videos.

### 3.3 NAS `.env` (operator; mode 600, never synced)

Read the current value first:
```
E=/volume1/docker/affilio/infrastructure/docker/synology/.env
sudo grep -nE '^(CORS_ORIGINS|AFFILIO_SOURCES_HOST_PATH|MEDIA_STUDIO_PATH|META_LIVE_PUBLISHING_ENABLED)=' "$E"
```

Expected: `CORS_ORIGINS=https://app.aaffilio.online`, the other two absent, and
`META_LIVE_PUBLISHING_ENABLED=false`. Then:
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
| 5 | Claude | `NAS_SSH_TTY=0 pnpm nas:deploy check` (preflight, no sudo, changes nothing) |
| 6 | operator | `pnpm nas:deploy deploy` (sudo once): pre-deploy dump, build, api runs `alembic upgrade head` (0028 → 0033), health checks |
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
   - no live publishing (it is off).
9. `sudo docker logs --since 30m affilio-worker | grep -iE 'error|traceback'` shows nothing new.

## 6. Rollback

### Migrations, and what a downgrade loses (files on disk are never touched)

| Downgrade | Removes | Data loss |
|-----------|---------|-----------|
| 0033 → 0032 | Reup project lists, project ↔ final links, `studio_projects.kind` | project lists only; lineage, uploads, finals stay |
| 0032 → 0031 | source-import upload records; a final stored in two scopes keeps one, the others become duplicates | import history only; sources stay |
| 0031 → 0030 | source rows, lineage, usage confirmations, source metadata; **finals with lineage go back to `pending_review`** | all Reup records (files stay in the sources folder) |
| 0030 → 0029 | Studio worker machines | approvals only |
| 0029 → 0028 | ingest runs, lane columns | measurements only |
| 0028 → 0027 | all Studio tables and workspaces; client footage loses its workspace and shows in the library | all Studio records |

**Without loss:** any downgrade before anyone uses Studio or Reup (no rows yet). Once the system
is in use, 0033 → 0032 → 0031 cost project lists and import history. 0031 and 0028 cost Reup
and Studio records.

### A. Something fails right after deploy (before real use): lossless

1. Operator: take a fresh dump:
   ```
   sudo docker exec affilio-postgres pg_dump -U affilio -d affilio --format=custom --compress=6 > /volume1/docker/affilio/backups/before-downgrade-$(date +%Y%m%d-%H%M%S).dump
   ```
2. Bring the schema back with the **current** image:
   ```
   cd /volume1/docker/affilio
   sudo docker compose -p affilio -f infrastructure/docker/synology/docker-compose.yml --env-file infrastructure/docker/synology/.env run --rm --no-deps api alembic downgrade 0027_ai_captions_horizon
   ```
   Confirm `alembic_version` = `0027_ai_captions_horizon`.
3. `pnpm nas:deploy rollback`. It switches to the previous images (`95037fd`) and refuses unless
   the schema matches their head, which it now does.
4. `.env` may keep both new lines: the old images ignore them. To restore it exactly:
   `sudo cp -p "$E.before-reup" "$E"`. The sources folder stays (empty), or is removed with
   `rmdir` under the same approval.

### B. Problems found after real use

- Prefer fixing forward.
- If a rollback is needed, downgrade only as far as needed using the table above (e.g. 0033 → 0032
  keeps everything but project lists), then deploy an image whose head matches.
- Restoring `pre-deploy-*.dump` (`scripts/db-restore.sh`, after stopping api, worker and publisher)
  brings back the exact pre-deploy state but **loses every write since the deploy**, ordinary
  publishing work included. Last resort only.

### C. Old images on the new schema

They cannot run on it. Code at `95037fd` does not know the `source` asset kind and fails on
reading such rows, and `nas:deploy rollback` refuses on purpose until the schema matches. Always
use A or B.

## 7. Operator-only steps (sudo)

- 3.2: folders and their gate.
- 3.3: `.env` lines.
- Step 6: `pnpm nas:deploy deploy`.
- Section 5: checks 2, 4 and 9.
- Any rollback: A.1–A.3, or a restore.

Claude runs locally:
- the merge;
- `nas:dry-run`, `nas:sync`, `nas:deploy check` and `nas:status`. These need no sudo, and
  `nas:sync` only after approval.
