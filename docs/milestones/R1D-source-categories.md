# R1D: categories and page details for Reup sources (AFFILIO + extension 0.5)

Status: **AFFILIO part deployed on the NAS 2026-12-03 09:51 UTC (`44ac305`, migration `0034`);
server checks passed. Extension 0.5.2 runs from the operator's computer. Still open: sending
with a category and with "AI chooses" confirmed by the operator, and the 20-video validation.** Decision: ADR 0019,
amendment 0.5.

## What changes for the operator

- **In the extension:** a **Category** choice on the Douyin panel and in the popup: None, **AI
  chooses** (when AFFILIO has AI set up), or one of AFFILIO's product categories. The choice is
  kept for the next videos and applies to Send to AFFILIO and to Add to queue. A queued video
  keeps the choice it was added with.
- **In the Library:** each video shows its category ("Fitness", "Fitness · AI", "AI choosing…"),
  the list can be filtered by category or "No category", and the video's card can change it or
  ask AI.
- **On the video's card:** what Douyin's page said at import: description, hashtags, posting
  date, collection, sound, counters, and the creator's "AI-generated" statement.
- **Uploading a project's final video:** the product category most of the project's sources were
  filed under is offered first. The editor can still change it.

## Decisions (the owner accepted the proposals of 2026-12-03)

1. The categories are the existing **product category** values, the ones distribution uses.
2. **AI files the video itself** and the result is marked "AI", so it can be found and corrected.
   One Claude call per video, with the title, the page details and one frame.
3. A source's category is **offered** for the final video, not copied silently. Only a clear
   leader among the project's sources is offered; on a tie nothing is, and the editor chooses.

## How it works

| Part | Does |
|------|------|
| Migration `0034_source_categories` | four nullable columns on `studio_assets` (`database.md`) |
| `studio/reup.py` | validates the category (an active product-category value of the organization), stores it with its origin, stores the details, filters the library, lets an operator change it or ask AI |
| `studio/categorize.py` | AI categorising. The worker takes one waiting source after its thumbnail exists (or after 5 minutes without one), asks Claude to pick a number from the organization's list or "none", and files the source. Nothing is held open during the call; if a person chose meanwhile, their choice stands. A failure of any kind (API error, timeout after 30 s and one retry, an answer outside the list, the key removed) is shown as "AI could not choose" and never retried on its own |
| `GET /studio/reup/categories` | the choices and whether AI is available (an `ANTHROPIC_API_KEY` is set) |
| Import item (`ManifestItem`) | `category_id` or `category_ai` (never both), and `details` |
| Extension `details.js` | reads the page (below) |
| Extension `importer.js` | asks AFFILIO for the choices. An AFFILIO without the route gets nothing new, so 0.5 works against a server that has not been updated |

AI uses the model and key already configured for AI captions. It runs only when asked.

### What is read from Douyin, and how sure it is

| Detail | From the page's data (video the page was opened with) | From the screen (after swiping in a feed) |
|--------|------|------|
| description, hashtags | verified on a real page (2026-12-03) | description verified; hashtags are the `#…` in it |
| creator id (`secUid`) | verified | from the creator's link in the slide: **not verified on real Douyin** |
| posting date | verified (exact time) | from text like "5月3日": **not verified**; the day only |
| counters | verified (exact) | button texts like "13.9万": **not verified**; rounded |
| collection | verified (name, episode, total) | name from "合集 · …": **not verified** |
| sound | verified (title, author) | not read |
| "AI-generated" statement | the text "内容由AI生成" in the slide, both readings: **not verified** |

From the screen, only the slide Douyin marks as on screen is read: the creator's link and the
posting date are taken next to the creator's name and nowhere else (comments and suggestions
carry links and dates too). Without that slide, no screen details are read at all.

Verified means: the field names were seen in the page data of one public video opened without
login (3 page loads, read only). Everything read from the screen is best effort: when a marker is
missing the detail is left out, and the video is imported all the same.

## 0.5.1: found in the first real use (2026-12-03)

- **A feed gives no whole file for some videos** (streamed in separate video and audio pieces),
  and F5 on a search page closes the video instead of reloading it. When no file is found, the
  panel and the popup now show **Open this video on its own page**: a link to
  `douyin.com/video/<id>` that the operator clicks; the video is added from there. Whether that
  page always carries a whole file is **not verified**; it did in most earlier observations.
- **The creator's name carried the label of the verified badge** ("认证徽章"). It is left out.
- **Back on the search results, the panel still offered the video just closed.** A slide counts as
  on screen only when the address names a video or the slide lies in the middle of the screen.

Local browser test: 18 steps (17 without the optional large file), three new.

### 0.5.2 (the same day)

The operator's test showed that `douyin.com/video/<id>` streamed the same video too (a 4-minute
one: "2 streamed, 0 for this video"). The link now opens `douyin.com/jingxuan?modal_id=<id>`
instead. Checked on the real page for that exact video, read only and without login: its page
data names two MP4 addresses, each serving the whole file (60,785,073 bytes, equal to the page's
`dataSize`) without cookies. One video was checked, not all kinds.

### Considered and declined by the owner (2026-12-03)

Reading the record Douyin's own page keeps for each slide would let every swiped video be added
without the extra tab. Seen on real pages (read only): the slide on screen carries the video's
record with two whole-file addresses, the creator's id and exact counters. It needs a script
running inside the page itself, which ADR 0019 does not allow. The owner chose to **keep the
link** ("Open this video on its own page"). Do not build it without a new decision.

Also tried and ruled out: fetching the video's page in the background without cookies. Douyin
answers with a challenge page and no video data.

## Tests

| Kind | What | Result |
|------|------|--------|
| Backend (pytest, PostgreSQL) | 19 new: choices, category and details at import, invalid categories, validation, AI not set up, AI files and marks, AI "none", AI failure, a person's choice wins a race, model answers never guessed, category in use not deletable. Full suite 1041 | PASS |
| Web (vitest) | 5 new: badge and filter, card details and saving, asking AI, final-upload prefill, a tie. Full suite 109 | PASS |
| Extension unit (Node) | 9 new: page-data and screen readings, counters, dates, category choice in the queue, choices no longer offered, an AFFILIO from before categories, a date elsewhere in the slide. Total 41 | PASS |
| Local browser (Chromium 151, stand-ins for Douyin and AFFILIO) | 16 steps, one new: category chosen on the panel, shown in the popup, sent with the screen details | PASS (mocked Douyin, mocked AFFILIO) |
| Real Claude call | the categorising prompt against the real API | NOT RUN |
| Real AFFILIO, real Douyin | | NOT RUN |

## Deployment (not done; plan in `docs/deployment/R1D-nas-deploy.md`)

1. Sync and deploy AFFILIO: migration `0034` (additive), api, worker, web.
2. AI needs `ANTHROPIC_API_KEY` in the NAS `.env` (the same key AI captions use). Without it the
   "AI chooses" option is not offered.
3. Product categories must exist (Settings → categories); with none, the choice is hidden.
4. Reload the extension (0.5.0) and the open Douyin tabs.

Order does not matter: extension 0.5 against the current NAS sends nothing new, and extension
0.4 against the new AFFILIO keeps working.

## Known limits

- The counters are a snapshot at import, and from the screen they are rounded.
- The screen reading rests on Douyin's page markers; three of them were not seen on a real page.
- AI sees one frame and the text; it can be wrong. A wrong choice is corrected on the card.
- A source has one category. Content type and production owner are still chosen at final upload.
- The web import (Import videos) has no category choice yet; the card and the filter work for
  every source.
- A downgrade of `0034` loses the categories of sources and the collected details.
