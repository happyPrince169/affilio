# AFFILIO — Feature Inventory

- **Date:** 2026-11-26 · **Commit:** `1211cb6` · audit only
- See the [functional review](affilio-functional-review.md) for method and test results.

## Status legend

| Code | Meaning |
| --- | --- |
| **V** | Implemented and test-verified: UI, API, logic and storage exist, and automated tests covering it ran in this audit. **Not live proof and not a statement of operational readiness.** |
| **V-live** | As V, and also observed working on the production NAS |
| **M** | Implemented and mock-tested only: tests pass against a mock provider; the real external system was never called |
| **U** | Implemented but unverified: code exists, no automated test of the real path ran in this audit and there is no live proof |
| **P** | Partially implemented |
| **S** | Stub or mock |
| **D** | Documented only |
| **N** | Not implemented |
| **B** | Broken |

Paths are relative to `apps/api/src/affilio/` (backend) and `apps/web/src/` (web).

## A. Product management

| Feature | Status | Evidence |
| --- | --- | --- |
| Create, edit, list, filter products | V | `modules/products/service.py` `create_product`, `update_product`, `list_products`; `components/products/` |
| Duplicate detection by URL and platform id | V | `service._check_duplicates`, `urls.py`, `shopee.py` |
| Lifecycle discovered → shortlisted → testing → winner / paused / archived | V | `modules/products/lifecycle.py` `ALLOWED_TRANSITIONS` |
| Winner requires confirmation and a note | V | `lifecycle.requires_confirmation`; `product-status-control.tsx` |
| Status history | P | `ProductStatusEvent`; ordering by `created_at` alone is unstable (flaky test) |
| CSV import with column mapping | V | `modules/products/imports.py`; `/products/imports` |
| Ingest from MeoScout / AffiScout | V-live | `modules/products/ingest.py`; Gate 5 batch `msb_72fa…89b5` |
| Field ownership: human edits survive re-ingest | V | `ingest_snapshot`, ADR 0014 |
| Ingest evidence shown to the operator | N | stored on `ProductIngestItem.evidence`; no reference in `components/products/` |
| Product scoring or ranking in AFFILIO | N | no score column or service; AffiScore lives only in the extension |
| Price and commission history | N | single `observed_price`, single estimate |
| Link product to media | V | `ProductMediaLink`; `/products/{id}/media` |
| Product statistics tile | V | `service.product_stats` |
| Bulk status change, tags, saved views | N | — |

## B. Procurement

| Feature | Status | Evidence |
| --- | --- | --- |
| Purchase request for a product | V | `modules/procurement/service.py` `create_request` |
| Approve or reject a request | V | `decide_request`; `decided_by`, `decision_note` |
| Purchase order with items, costs, shipping | V | `PurchaseOrder`, `PurchaseOrderItem`, `_recompute_total` |
| Order status flow and tracking number | V | `change_order_status`, `modules/procurement/lifecycle.py` |
| Receiving, including partial | V | `receive`; `quantity_received` |
| Procurement statistics | V | `stats` |
| Budget, spending limit, approval threshold | N | no field or check |
| Audit events for purchases | N | no `record_audit` call in the procurement router |
| Sample inventory, storage location, return or resale | N | — |
| Automatic ordering on a platform | N | by design; orders are placed by a person |

## C. Content production

| Feature | Status | Evidence |
| --- | --- | --- |
| Production job with number, title, dates | V | `modules/production/service.py` `create_job` |
| Filming and editing status | V | `ProductionStatus`, `EditingStatus`, `change_status` |
| Link products and purchased items to a job | V | `ProductionJobProduct.purchase_order_item_id` |
| Link media to a job by role | V | `ProductionJobMedia.role` |
| Staff assignment | P | `staff_labels` is free text, not users; no workload view |
| Filming calendar | P | `planned_filming_date` and `deadline` fields; no calendar view |
| Script, brief, shot list, hook library | N | only `description` and `notes` |
| Cost of production (time, fees) | N | — |
| Media library: scan, fingerprint, duplicates | V | `modules/media/`, `worker/runner.py` |
| Thumbnails | V | `worker/runner.py` |
| Folder-driven categories and owner mapping | V | `modules/taxonomy/`, ADR 0011 |
| Editor uploads, chunked and resumable | V | upload routes; `components/uploads/`; `lib/uploads/*.test.ts` |
| Publish-ready export (transcode) | V | `worker/exporter.py`, ADR 0010; runs only with profile `exports` |
| Editor to publisher handoff | V | `/media/.../handoff`, `HandoffStatus` |
| Editor output report with CSV | V | `modules/media/reporting.py`; `/analytics/production/*` |
| Any AI assistance (captions, scripts) | N | `modules/agents/` is empty; `ai_future` reserved |

## D. Channel management

| Feature | Status | Evidence |
| --- | --- | --- |
| Account registry for five platforms | V | `modules/accounts/`; `Platform` enum |
| Channel profile and category rules | V | `/accounts/{id}/channel-profile`, `/category-rules` |
| Facebook connect (OAuth), page selection | M | `connect_router.py`, `providers/live.py`; tests use `providers/mock.py` |
| Encrypted credential vault, key rotation | V | ADR 0008; `scripts/rotate_credential_keys.py` |
| Token validation and revoke | U | `live.debug_token`, `revoke`; not exercised live in this audit |
| Connect TikTok, Instagram, YouTube, Shopee | N | `ConnectionProvider` has only `META` |
| Channel health: followers, reach, strikes | N | — |
| Posting limits per channel | P | `PUBLICATION_MIN_GAP_MINUTES`, `meta_reels_daily_quota` |

## E. Publishing

| Feature | Status | Evidence |
| --- | --- | --- |
| Campaigns | V | `modules/publishing/service.py`; `components/distribution/` |
| Compose a publication: media, account, caption, link | V | `/distribution/compose` |
| Immutable snapshot at approval | V | ADR 0007 |
| Approval chain and schedule | V | routes `approve`, `schedule`, `start`, `confirm`, `fail`, `retry`, `reconcile` |
| Queue and calendar views | V | `/distribution/queue`, `/distribution/calendar` |
| Assisted publishing (operator posts, pastes URL) | V | `AssistedPublishingAdapter` |
| Facebook Reels through the Graph API | M | `engine.py`, `providers/live.py` `start_reel_upload` … `finish_reel`; `FacebookReelsAdapter` itself is a placeholder; live flag off |
| Retry, backoff, lease, orphan recovery, reconcile | V | `engine.py`; `worker/publisher.py` |
| Overdue handling policy | V | `overdue_review_at`, `PUBLISHER_OVERDUE_POLICY` |
| Shopee Video publishing | N | API availability unconfirmed; assisted only |
| TikTok, Instagram, YouTube API publishing | N | assisted only |
| Channel recommendation for an asset | P | `modules/routing/service.py` `recommend_for_asset`; rule based, one function |
| Affiliate link registry | V | `modules/content/` `AffiliateLink` |
| Link or Sub_id per publication for attribution | N | no tracking parameter model |
| Comment or inbox handling | N | — |

## F. Analytics

| Feature | Status | Evidence |
| --- | --- | --- |
| Editor output report | V | `/analytics/production/{summary,rows,rows.csv,periods}` |
| Stats tiles: products, media, accounts, publishing | V | `components/dashboard/*-tile.tsx` |
| Analytics page | S | `app/(dashboard)/analytics/page.tsx` renders `PlaceholderPage` |
| Views, reach, engagement per video | N | no table, no fetch |
| Clicks, orders, commission, revenue | N | no table, no import |
| Cost, profit, return per product or channel | N | — |
| Winner detection from data | N | winner is a manual decision |
| Shopee affiliate report import | N | — |
| Milestone M4 | D | `docs/milestones/M4-analytics.md` status Planned |

## G. Operations

| Feature | Status | Evidence |
| --- | --- | --- |
| Login, logout, sessions, password hashing | V | `modules/identity/`; argon2 |
| Roles owner, admin, editor, viewer | V | `api/deps.py` `RequireAdmin` and peers |
| Login rate limit | V | `AUTH_LOGIN_MAX_ATTEMPTS_PER_MINUTE` |
| Audit log with admin view | P | `core/audit.py`, `GET /auth/audit`; not written by procurement, production or product edits |
| Health and system info | V | `/health`, `/system/info`; `scripts/check-health.sh` |
| Maintenance: session and OAuth-state cleanup | V | `worker/maintenance.py` |
| Database backup and restore scripts | U | `scripts/db-backup-daily.sh`, `db-restore.sh`; restore not rehearsed here |
| NAS deploy and status scripts | U | `scripts/nas-deploy.sh`, `nas-status.sh`; in use, not run in this audit |
| CI | U | `.github/workflows/ci.yml`; not observed running |
| Notifications and alerts | N | no model, no sender |
| Tasks, daily work queue, assignments | N | — |
| Metrics and monitoring dashboard | N | logs only |
| Multi-organisation operation | P | `organization_id` everywhere; one default organisation in use |
| Assistant page | S | `PlaceholderPage`; M5 Planned |

## H. Integrations

| Integration | Status | Evidence |
| --- | --- | --- |
| MeoScout / AffiScout → Bridge → ingest | V-live | contract `meoscout.affilio.candidates` 2.0.x; ADR 0013, 0014 |
| Integration API keys | V-live | `/integrations/keys`; `scripts/create_integration_key.py` |
| Meta OAuth and Graph API | M | `providers/live.py`; `docs/integrations/meta-*.md` |
| Shopee affiliate data (orders, commission) | N | — |
| Shopee Video | N | unconfirmed API |
| TikTok, Instagram, YouTube | N | enum values only |
| Webhooks in or out | N | no occurrence in the backend |
| Messaging (Telegram, Zalo, email) | N | — |

## Totals

| Status | Count |
| --- | --- |
| Test-verified, not live (V) | 44 |
| Live-verified (V-live) | 3 |
| Mock-tested only (M) | 3 |
| Unverified (U) | 4 |
| Partial (P) | 7 |
| Stub (S) | 2 |
| Documented only (D) | 1 |
| Not implemented (N) | 30 |
| Broken (B) | 0 |

Nothing audited is outright broken. The weight of "not implemented" sits in analytics,
attribution, alerts and non-Facebook platforms.

**How to read the totals.** Only 3 of 94 rows are live-verified, and all three are the ingest
path. The 44 "V" rows mean the code behaves as its tests expect on a development machine; they
have not been observed in daily use with real operators, real volumes or real platforms. The
test suite itself had intermittent failures during this audit (functional review, section 2a),
so even "V" carries that caveat.
