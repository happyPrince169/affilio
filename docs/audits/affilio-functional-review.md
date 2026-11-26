# AFFILIO — Full System Functional Review

- **Date:** 2026-11-26
- **Commit audited:** `1211cb6` (branch `main`, 67 commits)
- **Type:** audit only. No code, schema, configuration or production data was changed.
- **Companion documents:** [feature inventory](affilio-feature-inventory.md) ·
  [workflow and gap analysis](affilio-workflow-gap-analysis.md)

## 1. Executive summary

AFFILIO today is a solid **internal operations back office**: product registry, purchasing,
production jobs, a large media library, and a publication workflow with an approval chain. The
code is coherent and has automated tests (595 API tests, 52 web tests), and it is deployed on
the NAS.

**Passing tests are not operational readiness.** This audit separates three evidence levels:

| Level | Meaning | What reached it |
| --- | --- | --- |
| Live-verified | Observed working on the production NAS | Product ingest and integration keys only (Gate 5, 4 products) |
| Mock-tested | Tests pass against a mock; the real platform was never called | Facebook connect, Facebook Reels publishing, Meta Graph calls |
| Test-verified | Automated tests ran here on a development machine | Everything else marked verified |

No part of procurement, production, media, publishing or reporting has been observed in real
daily use by this audit. The system is **implemented and largely test-verified; it is not
proven operational.**

It is **not yet a business system**. Three facts decide that:

1. **No performance data exists anywhere.** There are no tables, endpoints or UI for views,
   clicks, orders, earned commission or revenue. The Analytics page is a placeholder
   (`apps/web/src/app/(dashboard)/analytics/page.tsx`). The only analytics routes report
   editor output (`/analytics/production/*`), not money.
2. **Publishing is manual in practice.** Only Facebook has an API adapter, and live publishing
   is off by default (`meta_live_publishing_enabled = False`, `core/config.py`). Shopee Video,
   TikTok, Instagram and YouTube exist only as enum values and fall back to the assisted
   (copy, paste, confirm) flow.
3. **The stages are not linked into one pipeline.** A product, a purchase, a production job, a
   media asset and a publication can each be created, but nothing carries cost or result from
   one stage to the next, so profit per product, video or channel cannot be computed.

Against the strategic target of 1 billion VND per month in net commission (a target, not a
current result), the system can record *what was done* but cannot answer *what earned money*.
The recommended next milestone is the performance data foundation (section 9).

## 2. How the audit was done

| Evidence | Method | Result |
| --- | --- | --- |
| Routes | `create_app()` OpenAPI introspection | 137 paths, 169 operations |
| Data model | Read `modules/*/models.py`, 20 Alembic migrations | Section 2 of the inventory |
| API tests | `uv run pytest` against the local test database, three full runs | 595 tests; see below |
| Web tests | `vitest run` | 52 passed in 12 files |
| Static checks | `pnpm typecheck`, `pnpm lint`, `ruff check` | all passed |
| Live proof | AffiScout Gate 5 (2026-11-26) on the NAS | ingest only |

**Not run:** `pnpm build`, Docker image builds, browser end-to-end tests, any call to Meta, any
write to the NAS or the production database.

### 2a. Unresolved verification issues

The API suite did not pass cleanly. Three full runs gave: one failure, a pass, one failure. The
two failures were in different tests, and each test passes when its file is rerun alone. Both
are **open and unresolved**; no fix was attempted because this is an audit. Until they are
resolved, "the API suite passes" cannot be claimed without qualification.

| ID | Test | Observed | Cause | State |
| --- | --- | --- | --- | --- |
| VI-1 | `tests/test_products_service.py::test_status_transitions_are_audited` | Failed in 1 of 3 full runs; passed 3 of 3 alone | Probable: see below. Not confirmed by a fix. | Unresolved |
| VI-2 | `tests/test_nas_b2b_scripts.py::test_t8_relink_into_staging_reports_escalation` | Failed in 1 of 3 full runs; passed alone (26/26) | Not investigated; failure output was not captured | Unresolved |

Notes:

- VI-1: status events are ordered by `created_at` only (`products/models.py:132`), so events
  written in the same instant can come back in an undefined order. If that is the cause, it is
  a product defect as well as a test defect, because the same ordering feeds the status
  history shown to users.
- VI-2: exercises shell scripts under `scripts/`; a dependence on timing or shared temporary
  state is possible but is a guess.
- Other checks in the "Not run" list above are also unverified, not passed.

**Status vocabulary.** "Verified" or "test-verified" in these documents means automated tests
executed in this session cover the behaviour. It does not mean live proof.

## 3. Architecture

```mermaid
flowchart LR
  subgraph Research
    EXT[AffiScout / MeoScout extension] --> BR[MeoScout NAS Bridge]
  end
  BR -- "POST /products/ingest (afk_ key)" --> API

  subgraph AFFILIO on Synology NAS
    WEB[Next.js web\nproxy /api/*] --> API[FastAPI\n12 domain modules]
    API --> PG[(PostgreSQL 17)]
    WK[worker\nscan + thumbnails] --> PG
    PUB[publisher\npublishing engine] --> PG
    EXP[exporter\nprofile: exports] --> PG
    WK --> FS[/media roots\noriginals, proxies, finals RO\nthumbnails, exports, uploads RW/]
    EXP --> FS
    API --> FS
  end

  PUB -. "Graph API, off by default" .-> META[Meta / Facebook Reels]
  OP[Operator browser] --> WEB
  OP -. "assisted: copy, post, confirm" .-> PLAT[Shopee Video, TikTok,\nInstagram, YouTube]
```

- **Stack:** pnpm + turbo monorepo. `apps/api` FastAPI, SQLAlchemy 2 (sync), Alembic,
  PostgreSQL 17. `apps/web` Next.js 16, React 19, TanStack Query. No message broker; workers
  claim rows with `SKIP LOCKED` (ADR 0004).
- **Modules** (`affilio/modules/__init__.py`, dependency order): identity, taxonomy, accounts,
  media, products, procurement, production, content, publishing, routing, analytics, agents.
- **Size by module (lines):** media 10,273 · publishing 5,780 · products 3,540 · accounts 3,057
  · identity 1,410 · procurement 1,209 · production 957 · taxonomy 808 · content 361 ·
  analytics 274 · routing 160 · agents 10 (empty).
- **Deployment:** `infrastructure/docker/synology/docker-compose.yml` runs postgres, api,
  worker, publisher, web, and exporter behind a profile. Postgres and the API publish no ports.
- **CI:** `.github/workflows/ci.yml` runs prettier, lint, typecheck, build, ruff, migration
  round trip, seed, pytest, API boot and image builds.

The investment is uneven. Media and publishing hold 70% of the backend code. The parts that
decide what to buy and what earned money (products scoring, analytics) hold almost none.

## 4. What is implemented today

| Area | State | Evidence level |
| --- | --- | --- |
| Login, sessions, roles, integration keys, audit log | Implemented | test-verified, not live |
| Product registry, CSV import, lifecycle with status history | Implemented | test-verified, not live |
| MeoScout / AffiScout ingest | Implemented | **live-verified** (Gate 5) |
| Purchase requests, approval, orders, receiving | Implemented | test-verified, not live |
| Production jobs, linked products and media | Implemented | test-verified, not live |
| Media library: scan, thumbnails, facets, editor uploads, exports | Implemented | test-verified, not live |
| Channel accounts, credential vault | Implemented | test-verified, not live |
| Facebook connect | Implemented | mock-tested only |
| Campaigns, publications, approval, schedule, queue, calendar | Implemented | test-verified, not live |
| Assisted publishing (operator posts, then confirms) | Implemented | test-verified, not live |
| Facebook Reels API publishing | Implemented | mock-tested only; live flag off |
| Editor output report with CSV | Implemented | test-verified, not live |
| Daily database backup script | Implemented | unverified by this audit |

## 5. Security findings

Positive:

- Session cookies with RBAC; login rate limit (`AUTH_LOGIN_MAX_ATTEMPTS_PER_MINUTE`).
- Integration keys are scoped (`products:ingest`) and hashed; ingest is rate limited and
  isolated from publishing. Verified live.
- Platform tokens are encrypted in a vault with key rotation
  (`scripts/rotate_credential_keys.py`).
- Originals and proxies are mounted read-only; no host path is stored in the database.
- Live publishing needs three independent conditions (`publishing/eligibility.py`).

Gaps:

| # | Finding | Severity |
| --- | --- | --- |
| S1 | `record_audit` is not called in the procurement, production or products routers. Purchases and approvals are attributed only by a free-text `requested_by` / `decided_by` string. | Medium |
| S2 | No approval threshold or budget control on purchases. Any role that can decide can approve any amount. | Medium |
| S3 | No alerting. A failed publication, expired token, stopped worker or failed backup is visible only if someone opens the right page. | Medium |
| S4 | Backup restore has not been rehearsed in this audit; off-site copy not confirmed. | Medium |
| S5 | Single organisation and a single NAS; no documented recovery time. | Low |

## 6. Reliability and scale findings

- **Workers** use leases, heartbeats, retries with backoff, orphan recovery and a reconcile
  state. This is the strongest part of the system.
- **Flaky ordering** of status events (section 2) is a correctness defect in the product
  history.
- **Scale limits to expect** at hundreds of products and dozens of channels: one publisher
  process, `meta_reels_daily_quota = 30`, no bulk actions on products beyond import, no saved
  views or task queues per person. None is urgent at the current 5 products.
- **Observability:** structured logs and health checks exist; there are no metrics, dashboards
  or notifications.

## 7. Business analytics gaps

Missing entirely: views, clicks, orders, earned commission, revenue, cost per video, profit per
product, channel performance, creative comparison, winner detection from data, payback of
purchased samples. `estimated_commission_rate` and `estimated_commission_amount` on a product
are operator estimates at discovery time, and the model comment states that earned commission
"arrives with the analytics module (M4)", which is planned and not started.

Shopee commission data is **not** integrated, and no import path for it exists.

## 8. Prioritised roadmap

| Priority | Item |
| --- | --- |
| **P0** | Performance data foundation: import Shopee affiliate reports (CSV) and store orders and commission per product, link and channel. |
| **P0** | Tie affiliate links to publications so a commission row can be traced to a video and a channel. |
| **P0** | Decide and prove one real publishing path end to end (Facebook live with one page, or assisted flow with enforced confirmation), with the result recorded. |
| **P1** | Cost roll-up: purchase cost and production effort per product, giving profit per product. |
| **P1** | Show ingest evidence and the AffiScore snapshot on the product page so shortlisting uses it. |
| **P1** | Alerts for failed publications, expiring tokens, stopped workers and failed backups. |
| **P1** | Audit trail for procurement, production and product edits. |
| **P1** | Resolve verification issues VI-1 and VI-2 so the API suite passes repeatably. |
| **P2** | Daily work queue per role; bulk product actions; purchase budget and approval limits. |
| **P2** | Rehearse a restore and confirm an off-site backup. |
| **P3** | Further platform adapters, only where an official API is confirmed. Assistant (M5). |

## 9. Recommended next milestone

**M4A — Commission and performance import.** Scope:

1. Tables for imported performance rows (orders, commission, clicks) keyed by product identity
   and affiliate link or Sub_id, with the import batch kept for audit.
2. A CSV import for the Shopee affiliate report, idempotent per file, following the pattern
   already used by `products/imports.py`.
3. An attribution key that identifies the channel and publication, **if** Shopee's reports
   prove to carry one. Shopee's Get Link dialog shows Sub_id inputs, but no report has been
   seen, so whether Sub_id comes back in order data is unknown.
4. One report: commission, cost and profit per product and per channel, with CSV export.

This scope is provisional. No Shopee order or commission report has been examined, so the
columns, the lifecycle and the attribution key are all unknown. The milestone therefore starts
with [M4A.0 data discovery](../milestones/M4A.0-data-discovery.md); no schema, API or dashboard
should be designed before its questions are answered from real files.
