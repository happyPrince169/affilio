# R1 Autopilot — deployment

- **Release:** R1.1–R1.5 (local commits after `c37ff17`, which is in production)
- **Production today:** `c37ff17`, schema `0021_link_delivery`, live publishing and comment
  automation off, 4 Facebook Pages on one connection (comment permission granted 2026-11-27).
- **Status:** ready to deploy; not deployed. Each step below that changes production needs the
  operator's go-ahead.
- **Spec:** [R1 autopilot](../milestones/R1-autopilot.md)

## 1. What changes

| Area          | Change                                                                                                | Effect the day it is deployed                                                                 |
| ------------- | ----------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Menu          | Today, Exceptions, Products, Videos, Pages, Purchases, Campaigns; the rest under More                 | `/` opens Today; the old dashboard is Overview                                              |
| Pages         | Autopilot settings per Page (on/off, fully automatic, posts per day, posting hours, caption template) | All four Pages start with autopilot **off**                                             |
| Engine        | API publishing only on Pages with autopilot on                                                        | No change while live publishing is off; once on, only autopilot Pages publish through the API |
| Videos        | "Product in this video" field                                                                         | Videos without a product are never planned                                                    |
| Planner       | Plans posts from approved videos linked to one product with an affiliate link                         | Runs only when an admin presses **Plan now** (daily run off)                            |
| Today         | Approve all, edit caption, change time, skip                                                          | Empty until something is planned                                                              |
| Exceptions    | One list of what needs a person                                                                       | Shows existing problems, if any                                                               |
| Product links | A product's affiliate URL becomes its library link when first planned                                 | The manual sweater link is reused and tied to its product                                     |

Nothing is published, commented or planned by the deployment itself.

## 2. Database

| Migration                   | Change                                                                                                                            | Existing rows                                         |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------- |
| `0022_autopilot_settings` | `social_accounts`: 6 autopilot columns with CHECKs; `publication_jobs`: `planned_by`, `planned_for` and one partial index | Pages: autopilot off, 3 posts/day, 08–22; jobs: NULL |

Additive, one transaction. Rehearsed on the local test database: 0022 down and up, 0022 and
0021 down to 0020 and back up, all clean. Models and migrations agree (`tests/test_migrations.py`).

## 3. Settings

Three new settings reach the containers through the Synology compose file with safe defaults.
The production `.env` needs **no new line**.

| Setting                          | Default   | Meaning                                                |
| -------------------------------- | --------- | ------------------------------------------------------ |
| `AUTOPILOT_DAILY_PLAN_ENABLED` | `false` | Plan every day automatically                           |
| `AUTOPILOT_PLAN_HOUR`          | `6`     | Hour of the daily run, in the organization's time zone |
| `AUTOPILOT_LEAD_MINUTES`       | `30`    | No post planned sooner than this from now              |

The planner uses the **organization's time zone** from Settings. Organizations created before
time zones existed default to `UTC`; production must be set to `Asia/Ho_Chi_Minh` before the
first plan (step 6).

## 4. Verification done locally

| Check                           | Result                                                                                                                                                   |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| API suite                       | 753 passed, twice in a row, no failure                                                                                                                   |
| Flaky tests VI-1 and VI-2       | fixed at the cause (R1.5): status-event clock time; ctime granularity in the NAS probe tests. NAS-script file 15/15, product service 20/20               |
| End-to-end on the mock provider | `tests/test_autopilot_flow.py`: product → video → plan → approve all → Reel → comment read back → Exceptions empty; autopilot-off Page untouched |
| Web                             | tests, typecheck, lint, production build                                                                                                                 |
| Not done                        | anything against Meta; any run on the NAS                                                                                                                |

## 5. Deployment steps

### 5.1 Preflight (operator, NAS, read-only)

```bash
cd /volume1/docker/affilio
D="sudo /usr/local/bin/docker"; E=infrastructure/docker/synology/.env
U="$(sudo grep -E '^POSTGRES_USER=' $E | cut -d= -f2)"; U="${U:-affilio}"
B="$(sudo grep -E '^POSTGRES_DB=' $E | cut -d= -f2)"; B="${B:-affilio}"
Q() { $D exec affilio-postgres psql -U "$U" -d "$B" -At -c "$1"; }
check() {
  $D ps -a --filter label=com.docker.compose.project=affilio --format '{{.Names}}  {{.Status}}'
  Q "select 'alembic', version_num from alembic_version"
  Q "select 'products',count(*) from products union all select 'social_accounts',count(*) from social_accounts union all select 'publication_jobs',count(*) from publication_jobs union all select 'affiliate_links',count(*) from affiliate_links union all select 'link_deliveries',count(*) from publication_link_deliveries"
  Q "select 'job', status, count(*) from publication_jobs group by 2"
  Q "select 'live_uploads',count(*) from publication_uploads where phase not in ('published','failed','abandoned')"
  Q "select 'org_tz', timezone from organizations"
  for c in affilio-api affilio-publisher; do for k in META_LIVE_PUBLISHING_ENABLED META_COMMENT_AUTOMATION_ENABLED META_COMMENT_REQUEST_ON_LOGIN; do echo "$c $k=$($D exec $c printenv $k 2>/dev/null || echo '<not passed>')"; done; done
  cat .deploy/last-deploy
}
check
```

Go only if: all six containers healthy; schema `0021_link_delivery`; `live_uploads` 0; live
publishing and comment automation `false`.

The paused ANTOR Men publication (manual attempt, nothing sent) may still be in `publishing`.
It is unaffected by the deployment; reset it on its page with **It did not work → Failed** and
**Cancel** before the first autopilot run, so it does not collide with the plan.

### 5.2 Sync (Claude, after the operator's go-ahead)

`pnpm nas:sync`

`e ` — source only; no container changes.

### 5.3 Deploy (operator, laptop)

`pnpm nas:deploy deploy`, answer `y`. Expect `Running upgrade 0021_link_delivery -> 0022_autopilot_settings` in the migration step and all services healthy.

### 5.4 Post-deploy (operator, same NAS terminal)

`check` again. Expect:

- revision the R1.5 commit, new image ids;
- schema `0022_autopilot_settings`;
- counts unchanged;
- flags unchanged;
- and:

```bash
Q "select display_name, autopilot_enabled, auto_approve, daily_post_limit, posting_window_start_hour, posting_window_end_hour from social_accounts order by 1"
```

shows all four Pages `f | f | 3 | 8 | 22`.

In the browser: AFFILIO opens on **Today** ("No Page has autopilot on"); **Exceptions** loads;
**Pages** shows an Autopilot button per Page; a video page shows **Product in this video**.

## 6. First run with real data (separate go-ahead; nothing public until step 6.6)

1. **Settings** → time zone **Asia/Ho_Chi_Minh**.
2. **Pages** → ANTOR Men → **Autopilot**: on, fully automatic off, posts per day **1**, hours
   that suit the Page. Leave the other three off.
3. **Videos** → open one approved video and pick the product it **actually shows**. The planner
   trusts this: a wrong product posts a wrong link.
4. **Today** → **Plan now**. One card for ANTOR Men; check product, link, caption, time.
5. **Today** → **Approve all**. The card shows "Scheduled".
6. Turn on live publishing and comment automation (`.env`, restart `api` and `publisher`).
   **This is the public step**: at the scheduled time the Reel goes to ANTOR Men and the link
   becomes its first comment. Watch **Today** and **Exceptions**.
7. Check on Facebook: one Reel, one comment from ANTOR Men with the exact link.
8. Decide whether the flags stay on. While live publishing is on, `pnpm nas:deploy` refuses to
   run; turn it off before any deployment.

## 7. Rollback

| Situation                                  | Action                                                                                                    | Lost                                                                  |
| ------------------------------------------ | --------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------- |
| Something looks wrong, nothing planned yet | Nothing: every new behaviour is off or empty                                                              | Nothing                                                               |
| Planned posts that should not go out       | Skip them on Today, or switch the Page's autopilot off                                                    | Nothing                                                               |
| Code must go back to `c37ff17`           | With the **new** image: `alembic downgrade 0021_link_delivery`, then `pnpm nas:deploy rollback` | Autopilot settings and planning fields (publications themselves stay) |
| Database damaged                           | Restore the pre-deploy dump                                                                               | Everything after the dump                                             |

`nas:deploy rollback` refuses while the schema is at 0022, by design.

## 8. Known limits after deployment

- No notifications outside AFFILIO (R2): Today and Exceptions must be opened.
- Media readiness (for example HEVC 10-bit) is checked when the engine uploads, not when planning;
  such a post fails at upload and appears on Exceptions.
- Pre-deploy dumps are readable by every NAS user (deferred by the operator).
