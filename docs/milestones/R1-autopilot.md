# R1 — Autopilot: one simple workflow

- **Status:** Implemented locally (R1.1–R1.5), not deployed. Deployment:
  [R1 autopilot deploy](../deployment/R1-autopilot-deploy.md).
- **Date:** 2026-11-27
- **Depends on:** D2.1 / D2.2B.1 (deployed). The paused single-Page live test must pass before
  autopilot is allowed to publish in production.
- **Unlocks:** R2 (exceptions inbox and notifications), R3 (Claude-written captions, product
  selection, commission tracking)

## 1. Why

AFFILIO has many modules but no single path from "a product arrived" to "a post is live with its
link". Publishing one Reel today takes: create an affiliate link, create a campaign, open the
composer, pick a video, pick Pages, write a caption per Page, submit, approve, start, and watch.
Each step is a separate screen. The operator becomes the workflow.

R1 makes AFFILIO run the workflow and leaves the operator three jobs: tag each finished video with
the product it shows, approve the day's posts with one tap, and handle exceptions.

## 2. Decisions (operator, 2026-11-27)

| Question | Decision |
| --- | --- |
| Rework approach | Refocus the existing app; keep what works, hide what is not needed |
| Kept in the core flow | Buying product samples (procurement); campaigns |
| Hidden from the main flow (not deleted) | Production job planning; commission tracking (until Shopee reports exist, see M4A.0) |
| Approval | One-tap daily review; a Page can be switched to fully automatic later |
| Live test | Paused; resumes with the new flow |

## 3. The workflow after R1

| # | Who | What |
| --- | --- | --- |
| 1 | AffiScout | Sends products with their official Shopee affiliate links (exists) |
| 2 | Operator, optional | Buys a sample (Purchases, unchanged) |
| 3 | Editor | Uploads the finished video and picks the product it shows (one field) |
| 4 | AFFILIO | Every day: plans posts, writes captions, picks Pages and times, prepares the link |
| 5 | Operator | Opens **Today**, reviews the cards, taps **Approve all** (or skips some) |
| 6 | AFFILIO | Publishes each Reel on time, posts the link as the first comment, reads it back |
| 7 | Operator | Only when something fails: fixes it from **Exceptions** |

## 4. What AFFILIO does automatically

### 4.1 Links from products

A product's `affiliate_url` becomes its `AffiliateLink` automatically (linked to the product).
No manual "add link" step. A product without an affiliate URL is never planned.

### 4.2 The daily planner

Runs once a day (and on demand). For each **candidate**:

- an approved final video (`handoff_status = approved`), passing the Reel media check;
- linked to exactly one product (`ProductMediaLink`); that product has an affiliate link and is
  not `archived` or `paused`;
- not yet published or planned on the Page being considered.

It chooses Pages with the existing channel routing rules (category match), limited to Pages with
**autopilot on**, and respects per Page:

- a daily post limit (default 3; never above Meta's 30 API Reels per 24 h);
- the existing minimum gap between posts (`PUBLICATION_MIN_GAP_MINUTES`);
- posting windows (default 08:00–22:00 local).

Order: products with fewer posts first, then newer videos. A video is not placed on two Pages the
same day.

### 4.3 Campaigns

Kept, but automatic: the planner files its posts into a campaign per week ("Autopilot 2026-W48").
The operator can still create campaigns by hand; nothing requires it.

### 4.4 Captions

R1 uses templates per Page, filled from the product: name, short benefits from the product
record, hashtags from its category, and the fixed line "Link sản phẩm ở bình luận đầu tiên 👇
(link tiếp thị liên kết)". Each Page has its own template so captions differ between Pages. The
operator can edit any caption on its card before approving. Claude-written captions are R3.

### 4.5 Approval and scheduling

The planner creates publications already submitted for review, each with a proposed time.
**Approve all** approves and schedules every card in one action, through the existing approval
snapshot (so the link plan is frozen exactly as today). From then on the existing engine releases
each post at its time, publishes it through the API and posts the comment (D2.1).

A Page marked **fully automatic** skips the review: its posts are approved and scheduled when
planned. Off by default.

### 4.6 Safety

- **Autopilot switch per Page.** Only Pages with autopilot on can be planned or published by the
  engine. This is the per-Page allowlist proposed in D2.2C, so the global live flags can stay on.
- Nothing posts without an approved snapshot, as today.
- The planner never changes a post the operator edited or skipped.
- Pausing a Page, or the whole autopilot, stops all its unpublished posts.

## 5. Screens

| Screen | Change |
| --- | --- |
| **Today** (new, home) | The day's planned posts as cards: video thumbnail, product, Page, time, caption, link. **Approve all**, skip, edit caption, move time. Counts: planned, published today, exceptions |
| **Exceptions** (new) | One list for everything that needs a person: link tasks, failed or uncertain publications, Pages that lost permissions. Replaces hunting across Queue, Link tasks and Accounts |
| **Products** | Shows each product's link and how many videos and posts it has |
| **Videos** (Content Library) | Upload and finished-video views get a **Product** field |
| **Pages** (Accounts) | Per Page: autopilot on/off, fully automatic on/off, daily limit, caption template, posting window |
| Purchases, Campaigns | Unchanged |
| Composer, Queue, Calendar, Link tasks, Links | Kept under **Distribution → Advanced**; not needed day to day |
| Production, Production report | Moved under **More** |
| Analytics, AI Assistant placeholders | Removed from navigation until they do something |

Main navigation after R1: **Today · Exceptions · Products · Videos · Pages · Purchases ·
Campaigns · More**.

## 6. Data changes (expected)

- `social_accounts`: `autopilot_enabled`, `auto_approve`, `daily_post_limit`,
  `posting_window_start`, `posting_window_end`, `caption_template`.
- `publication_jobs`: `planned_by` (`autopilot` or a user), `planned_for` (the planning day).
- Upload/finished video → product: uses the existing `product_media_links`.
- One Alembic migration with a working downgrade; existing rows keep autopilot **off**.

## 7. Acceptance criteria

1. An approved final linked to a product with an affiliate URL, and one Page with autopilot on,
   produce a card on **Today** without any manual step.
2. **Approve all** schedules every card; at the scheduled time the engine publishes and the link
   delivery completes (mock provider in tests; live after the paused test passes).
3. A Page with autopilot off never receives a planned or published post, even with the global
   live flags on.
4. Daily limits, minimum gap and posting windows are never exceeded.
5. A video without a product, or a product without an affiliate URL, is never planned; the reason
   is visible on the video.
6. Every failure appears on **Exceptions** with what to do next.
7. Existing publications, campaigns and Pages behave exactly as before.
8. Tests: planner selection, limits, windows, approve-all, autopilot switch isolation, migration
   round trip; full regression, typecheck, lint, build.

## 8. Out of scope for R1

Notifications outside AFFILIO (R2), Claude-written captions and product selection (R3), Shopee
commission import (M4A, blocked on report files), other platforms, deleting any module.

## 9. Risks

- **Honest matching depends on the video's product tag.** The planner trusts it; a wrong tag
  posts a wrong link. Mitigation: the product is shown on every card.
- **Repeated affiliate links across Pages** may draw Meta's spam enforcement. Mitigation: low
  default limits, one Page per video per day, unique captions, stop on policy errors.
- **No notifications in R1.** Exceptions are visible only in AFFILIO until R2.
- **Unproven live path.** Autopilot must not publish in production before the paused live test
  passes.

## 10. Plan

| Step | Content |
| --- | --- |
| R1.1 | Data model and migration; Page autopilot settings UI; video → product field |
| R1.2 | Automatic affiliate links from products; planner service with limits and windows |
| R1.3 | **Today** screen with approve-all; weekly auto-campaigns |
| R1.4 | **Exceptions** screen; navigation simplification |
| R1.5 | Tests, docs, deployment readiness |

Each step is committed and verified separately.

### R1.1 — done (local)

- Migration `0022_autopilot_settings`: per-Page `autopilot_enabled`, `auto_approve`,
  `daily_post_limit` (1–30, default 3), posting window hours (default 8–22), `caption_template`;
  `publication_jobs.planned_by` / `planned_for`. Database CHECKs enforce the limit range, the
  window order and "fully automatic needs autopilot". Every existing Page starts with autopilot
  off.
- `PATCH /accounts/{id}` (admin, audited) accepts the settings; partial updates are merged and
  checked as a whole. Switching autopilot off also ends fully automatic. Facebook Pages only.
  Caption templates accept `{product_name}`, `{price}`, `{category}`, `{hashtags}`.
- Accounts page: an **Autopilot** button per Facebook Page and an "autopilot:" badge.
- Video page: **Product in this video** — pick the product by search, remove it, and a hint
  explaining whether autopilot can use the video.
- Not yet: the product field on the upload screen (videos are linked on their page after
  upload); the per-Page publishing allowlist (R1.2, with the planner).

### R1.2 — done (local)

- **Engine allowlist.** API publishing is refused with `autopilot_off` on any Page whose
  autopilot is off, whatever the live flags say. Manual publishing through the API now needs the
  Page's autopilot switch too; assisted publishing is unchanged. The paused live test therefore
  needs autopilot switched on for ANTOR Men first.
- **Automatic links.** A product's `affiliate_url` becomes its library link when first planned;
  an existing link with the same URL is reused and tied to the product.
- **Planner** (`modules/autopilot/planner.py`), `POST /autopilot/plan` (admin; `day`,
  `dry_run`). Per Page: posts per day spread over the posting window, the minimum gap, never in
  the past (plus `AUTOPILOT_LEAD_MINUTES`). Candidates: approved finals with exactly one product
  that has an affiliate URL and is not paused or archived. Fewer posts per product first, then
  newer videos. Pages ranked by channel routing (a BLOCK rule keeps a video off a Page); one Page
  per video per day; never the same video twice on a Page. Each post is submitted for review in
  the week's "Autopilot YYYY-Www" campaign with a caption from the Page template (default:
  product name, price, "Link sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)").
  Fully automatic Pages are approved (as "autopilot") and scheduled at once. Every skipped video
  is reported with a reason. Running twice adds nothing.
- **Daily run** from the publisher worker at `AUTOPILOT_PLAN_HOUR` in the organization's time zone (Settings),
  only when `AUTOPILOT_DAILY_PLAN_ENABLED=true` (default false). The settings pass through
  the Synology compose file.
- Not yet: the Today screen with approve-all (R1.3); media readiness is checked when the engine
  uploads, not when planning.

### R1.3 — done (local)

- **Today** (`/today`, first item in the menu): the day's autopilot posts as cards (video
  thumbnail, time, Page, status, product, affiliate link, caption, hashtags), switchable between
  today and tomorrow in the organization's time zone.
- **Approve all** (admin): approves and schedules the posts the page showed, by id and version,
  each on its own. A post edited after the page loaded is refused, not approved blindly. A post
  whose planned time has passed moves to the next free time in its Page's window; if none is
  left today, that card reports it.
- On each waiting card: edit the caption (the post returns to draft and is still approved by
  Approve all), change the time (refused within the minimum gap of an approved post), skip
  (cancels it), open the full publication.
- **Plan now** (admin) runs the planner for the shown day and lists unused videos by reason.
- Notices when no Page has autopilot on, when live publishing is off, and when the daily run is
  off. Counts link to the link tasks when something needs attention.
- The planner now uses the organization's time zone (Settings) instead of a separate
  `AUTOPILOT_TIMEZONE`, which was removed before it was ever deployed. Organizations created
  before timezones were set default to UTC: set Asia/Ho_Chi_Minh in Settings.
- API: `GET /autopilot/today`, `POST /autopilot/today/approve`,
  `POST /autopilot/today/{id}/time`.

### R1.4 — done (local)

- **Exceptions** (`/exceptions`, `GET /autopilot/exceptions`): one read-only list, most urgent
  first, of link tasks, publications that failed or have an uncertain outcome, missed schedules
  held for review, autopilot posts still waiting for approval after their time, disconnected
  Pages and autopilot Pages that cannot publish. Each item names the Page, since when, any
  deadline (overdue shown) and links to the screen where it is fixed. States plainly that no
  notification is sent yet (R2).
- **Menu**: daily work first (Today, Exceptions, Products, Videos, Pages, Purchases, Campaigns),
  the rest under **More** (Distribution, Uploads, Production, Production report, Overview,
  Settings). Analytics and AI Assistant keep their pages but leave the menu. The highlighted
  item is the most specific match, so Campaigns and Distribution no longer light up together.
- **Home is Today**: `/` redirects to `/today`; the former dashboard is **Overview**
  (`/overview`). Today's "need attention" count links to Exceptions.

### R1.5 — done (local)

- Flaky tests fixed at their cause. VI-1: product status events get the clock time at insert
  instead of the transaction start, so transitions written together keep their order. VI-2: the
  NAS probe tests no longer assume a ctime tick; a ctime-only change after an allowed-and-reversed
  operation is accepted, as the rename test already did.
- End-to-end test of the whole flow on the mock provider (`tests/test_autopilot_flow.py`).
- Migration round trip rehearsed locally; deployment and first-run steps in
  `docs/deployment/R1-autopilot-deploy.md`.
## R1.6 — upload fix after the first live run (2026-11-28)

The first live run (ANTOR Men) failed at upload with "Upload answered HTTP 206"; nothing was
published. Meta's upload host takes the rest of the file in one request and refuses a partial
body (`PartialRequestError`); the engine was sending 4 MiB pieces. Now the engine sends the
whole remainder in one request, streamed from disk in blocks (memory stays bounded) and
renewing the lease per block. A 206 reply is treated as a transient interruption: the engine
resumes from `bytes_transfered`. The mock provider refuses partial bodies the same way.
Tests: live provider (one request, headers, 206, no `success`), engine (one request with
2 KiB blocks). API suite 757 passed.

Second live run (same day): the upload succeeded (9.9 MB of 9.9 MB), then the engine waited for
Meta to finish processing before sending the finish request. Meta processes a Reel only after
the finish request (status `upload_complete`, processing `not_started`), so the wait could only
end at the 30-minute timeout; nothing was published. The engine now sends the finish on
`upload_complete`, and provider reconciliation treats `upload_complete` with processing
`not_started` as "finish not applied". The mock provider now processes only after the finish,
as Meta does. API suite 758 passed.

## R1.7 — automation switches in Settings (2026-11-28)

Admins switch **live publishing**, **link in the first comment** and **daily planning** (with its
hour) under **Settings → Automation**; each change is audited. The NAS `.env` flags
`META_LIVE_PUBLISHING_ENABLED` and `META_COMMENT_AUTOMATION_ENABLED` remain as the server cap
(both must be on); set them to `true` once and use them only as the emergency off. Daily
planning needs no cap. `AUTOPILOT_DAILY_PLAN_ENABLED` and `AUTOPILOT_PLAN_HOUR` are gone.
Decision: [ADR 0015](../decisions/0015-automation-switches-with-server-cap.md).

- Migration `0023_automation_switches`: four columns on `organizations`, all off (hour 6).
- `affilio.modules.identity.automation` is the single place that decides; the engine
  eligibility (`live_publishing_off` when the switch is off), link delivery (opening, claiming,
  retry, check, caption links), the Today board and the engine status use it.
- API: `GET /autopilot/switches` (members), `PUT /autopilot/switches` (admins).
- Web: Settings opens on **Automation**; turning live publishing on asks for confirmation; a
  switch blocked by the server cap says so. Today's notices point there.
- Deploy guard: with the cap on, deploys only when no organization has live publishing on and
  no upload is in flight; refuses when that cannot be checked (including before 0023).

Deploying R1.7 the first time: the database is still at 0022, so the guard cannot check and
`.env` must have `META_LIVE_PUBLISHING_ENABLED=false` for that deployment. Afterwards set both
caps to `true` once and use Settings.

## R1.8 — the affiliate link is optional (2026-11-29)

Asked by the operator: post the old videos that have no affiliate link; the link is optional,
not required. Product videos with a link still go first; each Page has its own caption for
videos without a link.

- Planner: after product videos are placed, free slots go to approved finals with no product or
  whose product has no link, fewest posts first, then oldest, on every Page with autopilot on.
  Paused or archived products are still skipped, so is a video linked to several products; a
  video still goes at most once to a Page and once per day. Channel routing (BLOCK rules)
  applies. When the day is full they wait (`no_page_capacity`).
- Page autopilot settings: **Caption for videos without an affiliate link** (placeholder
  `{title}` only: the product's name, else the video's name; empty = `{title}`). Migration
  `0024_videos_without_link` adds `social_accounts.no_link_caption_template`.
- Such posts carry no link, no hashtags and no link-delivery plan: nothing is commented and no
  link task appears on Today (manual publications without a link keep the old behaviour).
- Product steps no longer have `needs_link`; `has_link` says whether posts get a link, shown as
  "no link" next to the step.
- Only **approved** finals are used: a video still waiting for review on Videos is never posted.

Tests: `tests/test_autopilot_no_link.py` (planned with its title, waits when the day is full,
order and captions, template validation, published without a comment or an attention item);
`tests/test_autopilot_planner.py` and `tests/test_product_steps.py` updated.

## R1.9 — one comment per affiliate link (2026-11-29)

Asked by the operator: a post can carry several links, each in its own comment.

- A publication's affiliate links (distinct URLs, in order, at most `MAX_LINK_COMMENTS` = 5)
  each get a delivery row (`publication_link_deliveries.position`, unique with `job_id`;
  migration `0025_link_per_comment`) and so their own comment, sent, read back and, when
  needed, turned into an operator task exactly as before. Pinning applies to the first only.
- Comments of one Reel are spaced by `LINK_COMMENT_GAP_SECONDS` (default 30): several
  comments from a Page within seconds look like spam.
- Comment text: a single link keeps the CTA rule (CTA + link, or the link alone); with several,
  each comment is the product's name and its link, so they can be told apart.
- Planner: a video linked to several products (primary first) carries every product's link;
  paused or archived products are left out; the caption still uses the primary product.
  `multiple_products` is no longer a skip reason.
- Plans approved before R1.9 (one link at the top level) still open one delivery.
- API: publication detail adds `link_deliveries` (the first remains `link_delivery`).

Tests: `tests/test_link_per_comment.py` (two products → two comments read back, single link
unchanged, spacing), planner test updated.

## R1.10 — edit and approve on Today (2026-11-30)

Each Today card is edited where it is, without opening the publication: caption, products
(their affiliate links, one comment each, ≤ 5), time; **Approve** per card, or **Save &
approve**. `POST /autopilot/today/{id}/edit` (editor for pending posts; admin to approve or to
edit an approved one). An approved post stays approved: it goes through submit → approve →
schedule in the same transaction and keeps its time unless the time was changed. Cards list
every link. Tests: `tests/test_autopilot_today_edit.py`.

## R1.11 — 3-day plans, AI captions per Page, approve in bulk (2026-11-30)

Asked by the operator: each plan schedules date and time in full, with an interesting caption
fitting each Page, approved in bulk or all at once. Decisions: 3 days ahead; Claude writes the
captions in each Page's voice; approve all, selected, by day or by Page.

- **Horizon:** `organizations.plan_horizon_days` (3, 1–14, Settings → Automation). **Plan now**
  and the daily run plan every day of the horizon; each day fills only its free slots, so a
  re-run adds nothing twice. `POST /autopilot/plan` takes `days`.
- **AI captions:** Settings → Automation → **AI captions** (needs `ANTHROPIC_API_KEY` on the
  server; off by default). The planner writes the template caption and marks the post
  `caption_source = pending_ai`; the publisher's caption thread asks Claude
  (`AI_CAPTION_MODEL`, default `claude-opus-5-5`, structured JSON output, server-side refusal
  fallback, low effort) for a caption in the Page's voice (`social_accounts.caption_voice`, Pages
  → Autopilot), using only product facts and the video title, avoiding the Page's recent
  captions, and always keeping the affiliate disclosure line when there are links. A caption a
  person edits becomes `human` and is never overwritten. After `AI_CAPTION_MAX_ATTEMPTS` failures
  the template stays. Fully automatic Pages are approved once the caption is settled.
- **Today** shows the whole horizon grouped by day, filters by Page, and approves **all**
  (visible), **selected**, **a day**, or **a Page** (filter, then Approve all). Cards show "AI
  writing caption…" / "AI caption".
- Migration `0027_ai_captions_horizon`. Tests: `test_autopilot_captions.py` (fake writer),
  `test_caption_writer.py` (request shape, refusal, bad JSON, cleaning). No test calls Claude.

### R1.11b — AI writes the Page style too; AI sees the video; exports queued (2026-11-30)

- **Suggest with AI** (Pages → Autopilot): Claude drafts the Page voice, the caption template
  and the no-link template from the Page name and what it posted; validated (placeholders,
  disclosure line) and filled into the form; nothing is saved until Save.
  `POST /autopilot/pages/{id}/style-suggestion` (admin).
- **AI rewrite** on a Today card, and **AI captions (n)** for all waiting (or selected) posts:
  `POST /autopilot/today/captions/rewrite` marks them `pending_ai` (a person asked, so an edited
  caption is rewritten too).
- **AI sees the video:** each caption request carries the video's library thumbnail (JPEG,
  ≤ 2 MB) so the caption fits what is on screen; the publisher mounts thumbnails read-only.
- **Exports queued at planning:** a planned video Facebook would not take as is (HEVC 10-bit,
  4K, stale export) gets its publish-ready export queued (`trigger = publish`); the exporter
  service (compose profile `exports`) must run on the NAS. Today notes how many still need it.

### R1.11c — videos are converted ahead, posts wait for them (2026-11-30)

Found on production: no export had been queued for posts planned before R1.11b, so their
HEVC 10-bit finals were never converted and the 18:00 post failed at validation.

- The publisher's background thread queues the publish-ready export of **every upcoming
  autopilot post** whose video needs one (`media_prep.ensure_upcoming_exports`, each minute).
- A post whose video is still converting **waits** (`VALIDATING`, rechecked every 2 minutes, the
  export queued if missing) for up to `PUBLISHER_EXPORT_WAIT_MINUTES` (240) before failing with
  the actionable error.
- **Needs attention** shows "Videos are not being converted for Facebook" when exports have
  waited over 30 minutes with nothing running.
- A failed card on Today has **Retry**.
- Tests: `tests/test_autopilot_media_prep.py`; `test_publishing_exports` keeps the immediate
  failure when no waiting is allowed.

### R1.11d — a fresh export is used at once (2026-11-30)

On production the 18:00 retry failed with "Export unusable (The file is still settling)": the
export had just been rendered and the publisher's settle window (meant for files an editor is
still copying into a shared folder) rejected it. Exports are written by AFFILIO (temp file,
atomic rename, then recorded), so the settle window no longer applies to the exports root.
Test: `test_export_selection.py::test_a_fresh_export_is_used_at_once`.

### R1.12 — a post whose time passed without approval goes first (2026-12-17)

On production parts 1 and 2 of a series were planned for a day that went by without anyone
approving them. They stayed at their old times, off Today (which shows posts planned from
today on), and the plan went on with part 3.

- Each time the plan is made (**Plan now**, and the daily plan), a Page's posts that still wait
  for approval after their time take the earliest free times, in the order they had; the
  Page's other waiting posts follow in theirs. Then new videos are planned.
- Approved posts keep their times. Only the days being planned are used (the horizon, three
  days in production). Waiting posts at the end of the line that no longer fit are taken off
  the plan (skipped); their videos are planned again when there is room.
- A post a person moves to another day on Today is shown under that day.
- Tests: `test_autopilot_planner.py` (the three `late` tests).

### R1.13 — videos longer than a Reel: no export for nothing, and a trial (2026-12-17)

On production the parts of a series were 124 to 234 s. The publishing checks accept 3 to 90 s
(Meta's Reels publishing guide), so each was queued for an export, encoded for 6 to 10 minutes
and thrown away for its length, twelve times each (187 failed exports in a day).

- A final longer than the longest video AFFILIO sends has readiness `too_long`. No export is
  queued for it (planner, publisher, by hand), a job already queued fails at once with
  `source_too_long`, the plan skips the video (`too_long`), and a post already approved fails
  at once with the length as the reason instead of waiting for an export.
- Trial: `PUBLISH_MAX_DURATION_SECONDS` (0 = off) lets a longer video through the Reels flow.
  **Not confirmed that Meta takes it**: the guide still says 3 to 90 seconds and names error
  1363128 for other lengths; Meta's 2025 announcement that Reels have no length limit does
  not mention the API. Studio keeps cutting to 90 s (`REELS_MAX_DURATION_SECONDS`).
- Tests: `test_export_profile.py`, `test_export_selection.py` (the `too long` tests).

### R1.14 — a post being published can be stopped before its publish request (2026-12-17)

A post that waits for its export stays "publishing" for up to four hours; nothing on the page
could end it, and a deployment waits for uploads to end.

- **Stop** (`POST /publishing/publications/{id}/stop`, editor) on the publication page and on
  the Today card, offered while the publish request was not sent. The upload is abandoned and
  the post becomes failed, so it can be retried or cancelled. Bytes already uploaded stay with
  Meta as a video that was never published.
- Once the publish request was sent nothing is stopped; while the publisher is in the middle
  of a step on that post the answer is "try again in a moment".
- A failed card on Today has **Skip** beside **Retry**.
- Tests: `test_publishing_engine.py` (the two `stop` tests).
