# PM1: The right product on a scheduled video, with the reason

Status: **v0 scope approved** (product owner, 2026-12-15: the decisions under "Decided", the last on 2026-12-14; nothing is open).
Not started; nothing is implemented. It reviews the repository as it was read on 2026-12-15
(branch `l1-storage-measure`, `c379dd7`), compares the owner's preliminary design with it, and
specifies a first version (v0). Depends on M2 (products), M3A.1 and P1 (channel routing), R1
(Autopilot), R0A (lineage), and on AI1 for categorising products. What remains before building
is a count on production (see "Still open").

## Built so far

- **2026-12-16, ADR 0031 (local, not deployed):** a Page's "products per post" and "product
  categories"; `products.category_id`, filed by a person or by AI; Autopilot fills a post from
  the Page's categories, least shown first, and such a post waits for a person. Nothing else
  of this document is built: no ties beyond the video's own link, no scores, no suggestion
  record, no research score on the product, no link check.

## Goal

When a video is scheduled on a channel, AFFILIO proposes, or attaches by itself, the affiliate
products that both show in the video and suit the channel, and says why. A person can always
see the reasons, change the choice, and the choice is kept.

## What exists today (read in the repository, 2026-12-15)

Paths are under `apps/api/src/affilio/` unless they say otherwise.

### Products

| Fact | Where |
|---|---|
| Lifecycle `discovered, shortlisted, testing, winner, paused, archived`. There is no "approved". `winner` needs a person. "Usable" in code means "not archived"; Autopilot also leaves out `paused` | `core/enums.py:136`, `modules/products/lifecycle.py:13-21`, `modules/autopilot/planner.py:73` |
| One affiliate URL on the product, `products.affiliate_url`. No expiry, no validity, no check that it still works | `modules/products/models.py:80` |
| A link library beside it, `affiliate_links` (`product_id` nullable, `status` active or archived). No expiry and no click count there either. A publication carries links, not products | `modules/content/models.py:17-38`, `modules/publishing/models.py:299-317` |
| Commission as two estimates: `estimated_commission_rate` (a fraction) and `estimated_commission_amount` | `modules/products/models.py:93-94` |
| `products.category` is free text (120 characters). It is not in the organization's category tree (`content_categories`), which videos and channels use | `modules/products/models.py:83`, `modules/taxonomy/models.py:19` |
| No stock or availability field anywhere | searched `modules/products/` |
| No score on the product. MeoScout sends `evidence.meoscore {score, decision, version}`; AffiScout (the tool in use, same contract) sends `evidence.affiscore {rule_version, provisional_score, observed_score, completeness, tier}`. Both are kept only in `product_ingest_items.evidence`, never on the product | `modules/products/models.py:351`, `meoscout: src/links/affilio-handoff.ts:731`, `affiscout: src/handoff/handoff.ts:244-252` |
| Sold count and rating reach AFFILIO only inside `research_notes` as text, or in `evidence.sold_count` | same files |
| "We have the sample" is not a field. It can be derived from `purchase_order_items.quantity_received > 0`; only the opposite ("waiting for samples") is computed | `modules/procurement/models.py:104`, `modules/procurement/service.py:585-610` |
| Product steps (`needs_video, waiting_sample, video_not_approved, ready, published`) are computed on read, not stored | `modules/autopilot/steps.py:29-62` |
| Ingest never touches status, links to media or the link library; a field a person edited is kept (ADR 0014) | `modules/products/ingest.py:21-24,99-110` |

### Video and product

There are four things that could tie a video to a product. Only the first is used.

| Tie | Strength | Used for posts today |
|---|---|---|
| `product_media_links (product_id, media_asset_id, is_primary, notes)`: a person links a product to a video on the video's page. At most one primary per video. Any kind of asset can be linked; nothing creates a row automatically | Strong: a person said so | Yes: this is the only source of a post's products (`modules/products/service.py:433,559`, `modules/autopilot/planner.py:451`) |
| A production job names products (`production_job_products`) and media with a role (`production_job_media`: footage, final, reference) | Weak: a job with several products and several finals says nothing about which final shows which product | No |
| Studio: a look names products (`studio_look_products`), takes and shots name a look | Weak today: a rendered final does not inherit them (`modules/studio/edits.py:633-658`), and edits are made from Reup sources only | No |
| Lineage, `media_final_sources (final, source, method)`: declared, content_match, render | **Carries no product.** It says which video a final was made from. It becomes a product tie only if the source itself is linked to products | No |

Other facts that bound the design:

- A Reup source records no product at all (`studio/schemas.py:655-669`); `seller_provided` is a
  class of source, not a link to a seller's product.
- An upload names a product category, a content type and an owner, never a product
  (`modules/media/models.py:735-740`).
- A video's words exist only for localized Reup sources: the transcript and script are files
  on the Studio share (`studio_artifacts`), the Vietnamese lines are in `studio_tracks.body`.
  Uploaded and scanned finals have no transcript and no description.
- No vectors anywhere; PostgreSQL is `postgres:17-alpine`, which has no pgvector.

### Channels

- `channel_profiles` **already exists** (one per account): `primary_category_id`, `description`,
  `target_audience`, `language`, `country`, `routing_enabled`, `page_type_id`, `goal`
  (`affiliate_sales, grow_audience, engagement, brand`), `concept`
  (`modules/accounts/models.py:232-260`, ADR 0024). Goal and concept are recorded, not scored.
- `channel_category_rules (social_account_id, category_id, match_policy allow|prefer|block,
  priority)`; a rule covers the categories below it (`models.py:271-294`).
- The routing engine scores a **video** for a Page from categories and content type
  (`modules/accounts/routing_engine.py`, `rules-v2`: +100/+70 primary, +25/+15 secondary, +10
  profile category, +30 page type; recommended from 70). It never looks at products.
- Frequency lives on `social_accounts`: `daily_post_limit`, posting window, `auto_approve`,
  `link_placement`, caption templates (`models.py:145-175`). There are no fixed slots.
- ADR 0024 ends: "Nothing is attached automatically today"; which products a video may be
  linked to "needs its own decision". This is that decision.

### Scheduling, Autopilot, publisher, exporter

- A publication has no product. A product reaches a post through a link:
  `publication_links.affiliate_link_id` → `affiliate_links.product_id`.
- Three places attach links:
  1. a person in the composer picks **links** from the library (`link-picker.tsx`);
  2. the planner takes **every** active product linked to the video that has a URL, primary
     first, at most five, and makes or reuses a library link for each
     (`planner.py:451-542`, `content/service.py:141`);
  3. a person on Today picks **products** for an Autopilot post (`today.py:309-322`).
- A video with no linked product, or none with a URL, is planned **without a link** in the
  slots left over (R1.8, `planner.py:464-489,571-630`). `docs/milestones/R1-autopilot.md:48`
  still says such a product is never planned; the code says otherwise.
- Approval freezes the links and a per-link delivery plan that names the product
  (`publication_snapshots.links`, `.link_delivery`); after publishing each link becomes a row of
  `publication_link_deliveries (product_id, affiliate_url, …)` and is posted as a comment.
- Repeats: the same video is never planned twice on one Page, and on one Page a day. **No rule
  about the same product on the same Page**; the planner only puts videos whose lead product
  has fewer posts first (`planner.py:493-498`).
- Hard checks that already stop a post: final approved and active, account usable, archived
  link, usage of the video's sources (`usage_confirmation_required` for third-party or unknown
  sources, `usage_restricted`, `usage_lineage_inconsistent`), Page rules, connection,
  export readiness. They are checks on the **video** and the **Page**, none on the product
  beyond "not paused or archived".
- The exporter knows nothing of products. The publisher knows the frozen plan only.
- Nothing records who chose a link or why: the audit of an edit lists the names of the fields
  changed, and Autopilot's choice is not explained anywhere.

### Performance

None. No clicks, orders, revenue or earned commission in any table. `modules/analytics` reports
production only. M4 is planned; M4A.0 is blocked on real Shopee report files, and the one file
known has no clicks or orders. The only counts that exist are how often a video and a product
were posted.

### Studio queue (S1.1) for feature jobs on the PC

The pattern is reusable, the tables are not. Each kind of work has its own table
(`studio_ingest_jobs`, `studio_edits`, `studio_localizations`) with the same lease, heartbeat,
fence and backoff, and the worker's loop takes them in a fixed order
(`worker/studio.py:221-265`). A feature job would be a fourth table and a fourth branch, taken
by workers with the `gpu` capability. The worker's database account has column-level rights
(`infrastructure/docker/studio-worker/worker-role.sql`): every new table it writes needs a
grant that the operator runs on the NAS. Small server-side AI jobs (categorising, cut
proposals) run in the NAS worker instead and need no grant.

## Measured on production (operator's read-only queries, 2026-12-15)

| What | Number |
|---|---|
| Approved finals | 92 |
| … with a product linked (`product_media_links`) | **1** |
| … made from another video (any lineage) | **0** |
| Products | 53, **all in state `discovered`**, all with an affiliate URL |
| … with a category text | 1 ("Women's Fashion", not a name in the tree) |
| … linked to a video | 1 |
| Ingest items carrying a research score | 53 of 53 (`affiscore` 52, `meoscore` 1) |
| Autopilot posts published | 68, of which **64 carry a link** |
| Autopilot posts scheduled | 12, all with a link |
| Autopilot posts waiting for review | 11, **none with a link** |

What the numbers say, against what this document assumed:

- **The recorded tie is not used.** One video in 92 has a linked product, yet 76 posts carry
  a link. The links are being put on posts some other way than through
  `product_media_links`, most likely by a person choosing products on each post on Today
  (the only other path for an Autopilot post, `today.py:309-322`); the eleven posts waiting
  without a link fit that. To confirm with one more query (below). If so, the feature's real
  job is to do that choosing for the person, not to refine a link that exists.
- **Lineage gives nothing today.** No approved final was made from another video, so the
  `source_linked` tie has no case yet. It will once localized Reup finals are approved.
- **The lifecycle is not used either.** Every product is `discovered`, including those on 64
  published posts. Decision 1 as taken (`discovered` is never a candidate) would leave v0 with
  **no candidate at all**. Either products are moved to `testing` or `winner` by hand, or the
  rule has to treat a product that came from AffiScout (which sends only products approved
  there) as one that may be offered. Reopened below.
- **Categories must come from AI.** One product in 53 has a category text and none is in the
  tree: decision 8 is not an improvement but the only way the channel and category parts work.
- **Research scores are there** for every product, under `affiscore`: copying them onto the
  product is worth doing.
- **People's past choices are data.** Each of the 76 linked posts says "a person put this
  product on this video for this Page". It is the only evidence of fit that exists, and the
  same video goes to other Pages on later days.

### Second count (operator's read-only queries, 2026-12-14)

| What | Number |
|---|---|
| Posts with a link (not cancelled) | 77, on **76 different videos** |
| Different products on those posts | **13** of 53 |
| Links on a post, on average | 4.2 |
| Posts whose link was made by Autopilot | **0** |
| Audit: posts edited by a person | 82 events (`publication.content_edited`, user) |
| Videos on two or more posts | 1, with different products each time |
| Approved finals with a product category in the tree | **0 of 92** |
| Product-category tree | a root and four values: Accessories, Mens-Fashion, Sports, Womens-Fashion |

What it adds:

- **Confirmed: a person puts every link on by hand**, about four a post, on each of some
  eighty posts. That hand work is what this feature removes.
- **A video is posted once.** 76 videos on 77 posts: "the same video on another Page" has
  one case. The `chosen_before` tie (decided 11) stays, costs little, and will seldom fire.
- **A small basket, repeated.** Thirteen products carry about 320 links, some 25 posts each.
  People are not matching one product to one video: they put a basket of four on most
  videos. A rule that forbids a product on a Page for seven days (decided 3) would have
  left most of these posts without products. Reopened below.
- **Videos have no product category either.** Not one approved final has one, so the
  `category` tie has nothing on the video's side. "Videos need nothing new" in the scope was
  wrong: the video's product category must be chosen by AI too, as the product's is.
- **Four categories are coarse.** With most products likely in one or two of them, the
  category narrows little. What orders the candidates inside a category is the research
  score, the commission and how recently each was posted. The tree can be made finer by the
  owner at any time; nothing in the design depends on its size.

## The preliminary design against the code

| Preliminary design | Verdict | Why |
|---|---|---|
| Filter: product not approved | **Wrong term** | There is no approval of products. The lifecycle has six states; which of them may be attached is a decision (question 1) |
| Filter: link expired | **No data** | Neither the product's URL nor a library link has an expiry or a last-checked time. v0 can only require a URL and an active library link |
| Filter: out of stock | **No data** | Nothing in AFFILIO or in the ingest contract says so |
| Filter: outside the campaign | **Does not apply** | A campaign holds videos and Pages, not products; Autopilot files its posts in a weekly campaign of its own |
| Filter: outside the channel's categories | **Not computable yet** | Channel rules are on the category tree; a product's category is free text outside it. Needs `products.category_id` (in scope below) |
| Filter: posted on the channel in N days | **Fits** | The data exists (`publication_links` → `affiliate_links.product_id`, `publication_jobs`); no rule exists. New |
| Filter: third-party source without confirmation | **Already enforced, on the video** | It stops the post, whatever the product. The suggestion must not hide it: it says the post is blocked |
| Score: lineage first | **Wrong source** | Lineage has no product. The strong tie is `product_media_links`. Lineage is useful one step removed: a final made from a video that is linked to products |
| Score: words via Whisper | **Partly** | Words exist only for localized Reup sources, as files on the Studio share. Nothing for uploaded finals |
| Score: image embeddings | **Nothing exists** | No vectors, no pgvector in the image, no product images stored beyond URLs in `products.images` |
| Score: channel fit by category | **Fits, after the category link** | As the filter above |
| Score: channel fit by past performance | **No data** | See Performance |
| Score: value by commission | **Fits** | Two estimate fields exist |
| Score: value by MeoScout score | **Not on the product** | Only in `product_ingest_items.evidence`, under a key that differs by sender (`meoscore`, `affiscore`) |
| Score: diversity | **Partly exists** | The planner already orders by how often the lead product was posted |
| Keep each component for the explanation | **Fits** | The routing engine already returns `reasons[]`; same shape |
| Decision: attach when the tie is strong | **This is today's behaviour** | The planner already attaches every linked product. What is new is the video with **no** linked product |
| Decision: top 3 to a review queue | **Fits Today** | Autopilot posts already wait as `ready_for_review` on Today; there is no stored "needs review" for a product, so the suggestion needs a row |
| Record the reviewer's choice | **Missing today** | Nothing records who chose or why |
| New: `channel_profiles` | **Already exists** | With category, audience, type, goal, concept. Extend, do not create |
| New: `product_features`, `video_features` (pgvector) | **Not in v0** | ADR 0028: no pgvector on the NAS for now |
| New: `placement_suggestions` | **Fits** | In scope |
| New: `product_channel_stats` | **Not a table in v0** | With no performance data it would hold post counts only, which a query gives |
| v0 rules and lineage, no AI | **Fits, with one condition** | It is only as good as the links people record. How many videos have one is not known (question 6) |
| v1 embeddings and words on the PC's GPU | **Feasible, larger than it reads** | New job table, grants, storage of vectors, words for finals that have none |
| v2 weights learned from performance | **Blocked** | On M4 |

## Scope of v0

Rules only. No model, no vectors, no job on the PC.

1. **A product has a place in the category tree, chosen by AI and corrected by people**
   (owner, 2026-12-15: "can AI tell which category fits? related is enough").
   `products.category_id` → `content_categories` (a value of the product-category facet),
   nullable. The NAS worker asks Claude, one product at a time, to pick from the
   organization's own list, given the product's name, its free-text category and its first
   image; "none" leaves it unset. The result is marked `ai` (`category_origin`), so people can
   find and change it; a person's choice is never overwritten, and ingest never writes the
   field (ADR 0014). This is the mechanism Reup sources already have (R1D,
   `modules/studio/categorize.py`: same call, same model setting, a few hundred tokens a
   product), applied to products. The free text stays as it arrived.
   **Videos get a product category the same way** (added after the second count: no approved
   final has one). An approved final without a product category is given one by the same
   job from its title, description and thumbnail, marked `ai`, correctable, never
   overwriting a person's choice. A final made from a categorised Reup source takes the
   source's. It is a row of `media_content_categories`, written by the server.
2. **A product's score from its research is on the product.** `products.research_score` (0 to
   100) and `research_tier`, copied at ingest from `evidence.affiscore` or `evidence.meoscore`
   under the ownership rule; absent when the sender gave none.
3. **Candidates for a video on a Page**, each with the tie that brought it in:
   - `linked`: a row of `product_media_links` for this video (`linked_primary` when primary).
     When a person chooses products on a post, each is also recorded here as the video's
     product, marked as coming from a post (decided 12), so the knowledge outlives the post;
   - `source_linked`: linked to a video this one was made from (lineage, one step);
   - `job`: named by a production job that also names this video as a final, **when the job
     names exactly one product**;
   - `chosen_before`: a person put this product on this video for another Page (a post's
     links that a person set). Added after the measurement: it is the tie that exists;
   - `category`: a product whose category is **related** to the video's: the same as one of
     the video's product categories (primary or secondary), or above or below it in the tree.
     Related is enough (owner); nothing claims the product is the one shown. This is the tie that gives a Reup video candidates at all: it shows someone
     else's product, so ours is a recommendation beside it, not the thing shown (decided 5);
   - nothing else. A video with no candidate has none, and says so.
4. **Hard filters**, each with a code that is shown:
   - `product_state`: `paused` and `archived` are never candidates. `testing` and `winner`
     may be attached and posted. `shortlisted`, and `discovered` when the product came from
     AffiScout, are attached too, but the post then waits for a person (decided 1, 10). A
     `discovered` product from anywhere else is not a candidate;
   - `no_link`: no affiliate URL;
   - `link_broken`: the last check of its link failed (see "Link check");
   - `page_blocks_category`: the Page blocks the product's category (only when the product has
     a `category_id`);
   - on the video, unchanged and shown, not re-decided: `usage_*`.
   Whether a sample was bought or received is **not** a filter (decided 4): buying is its own
   flow.
   **Not a filter either: a product posted recently on the Page** (decided 3, 13). Within
   `PLACEMENT_REPEAT_DAYS` (default 7, a setting) it is a preference: products not posted or
   planned on the Page in that period are taken first; one that was is used only when the
   others do not fill the post, and its reason on the card says `recent_on_page`.
5. **Score**, kept by component: tie (`linked_primary` 100, `linked` 80, `source_linked` 60,
   `chosen_before` 70, `job` 40, `category` 20), channel (Page prefers or allows the product's category, the Page's
   goal is `affiliate_sales`), value (commission estimate, research score), variety (fewer
   posts of this product on this Page). Weights are constants with an engine version, as in
   the routing engine.
6. **Decision.** Autopilot always fills the post with the best candidates, up to
   `PLACEMENT_MAX_PRODUCTS` (default 5, a setting; decided 6), and records why each is there.
   What differs is whether the post may go out without a person:
   - **May be posted as planned**: every product on it is `testing` or `winner` and came by a
     tie to this very video (`linked_primary`, `linked`, `chosen_before`).
   - **Waits for a person**, on every Page including a fully automatic one (decided 2, 10):
     any product on it is `discovered` or `shortlisted`, or came by a weaker tie
     (`source_linked`, `job`, `category`). The card on Today shows the products with their
     reasons and the next candidates; the person changes them or not, and approves.
   - No candidate: planned without a link, as today, and the card says why.
   A caption says nothing about a product being similar rather than the one shown
   (decided 5).
7. **The choice is kept.** Who decided (a person, Autopilot), which products, from which
   suggestion, and what was offered and not taken.

## Who categorises: provider and model can be changed (decided 9)

The owner wants to move between models and providers freely, and for every AI job in AFFILIO,
not this one alone. That is its own milestone, AI1 (`AI1-switchable-ai-providers.md`, ADR
0029): one layer that talks to providers, choices the server allows, a choice per job made by
an admin, every request counted.

Categorising products is one job there (`product_category`) and brings no provider code of
its own. PM1 therefore needs AI1's first three steps before its categorising is built; the
rest of PM1 (ties, filters, scores, suggestions) does not depend on it.

Each product records which provider and model chose its category. Changing the choice changes
what happens next: products already categorised keep their category, and "categorise again"
is a deliberate action on chosen products.

## Link check (decided 7)

Every `PRODUCT_LINK_CHECK_DAYS` (14) the NAS worker's maintenance opens a product's affiliate
link, a few products at a time, follows where it leads and records `link_status` (`ok`,
`broken`, `unknown`) and `link_checked_at` on the product. `broken` feeds the `link_broken`
filter and shows on the product, so a person can replace the link; `unknown` filters nothing.

- The owner states that Shopee allows this: commission is earned on orders, so a link opened
  by its own owner costs nobody anything (2026-12-15). AFFILIO takes that as given; it was not
  checked against Shopee's terms here.
- Only the answer's status and final address are read. Nothing is parsed out of the page, no
  account is signed in, no browser is driven: a request, not scraping (CLAUDE.md 6).
- `broken` only on a clear answer: not found, gone, or a redirect to an error or home page.
  A block, a captcha or a timeout is `unknown`.
- What it cannot tell: out of stock, a commission that ended, a shop that left the programme.
  Those are in Shopee's reports or API, which AFFILIO does not have (M4).
- How Shopee answers an automated request for an affiliate link is not known. To verify
  while building, on a handful of real links, before the filter is allowed to act.

## Excluded from v0

- Words, images, embeddings, any model (v1).
- Any use of performance (v2; needs M4).
- Stock and campaigns as a filter: no data.
- A product tie created by AFFILIO itself in `product_media_links`: only people write there.
- Changing which Pages a video goes to (the routing engine stays as it is).
- MeoScout and AffiScout: no change to the contract.

## Data model (one migration, with downgrade)

```
products                + category_id -> content_categories (SET NULL), research_score SMALLINT,
                          research_tier VARCHAR(16), research_scored_at,
                          category_origin (person|ai), category_ai_state (pending|done|failed),
                          category_ai_model VARCHAR(128) (provider:model that chose it),
                          link_status (ok|broken|unknown), link_checked_at
product_media_links     + origin (person|post): `post` when recorded from a person's choice
                          on a post
media_content_categories + origin (person|ai) for a product category chosen by AI
placement_suggestions   organization_id, publication_job_id -> publication_jobs (CASCADE, UNIQUE),
                        media_asset_id, social_account_id, engine_version,
                        state (attached|suggested|none|decided),
                        candidates JSONB [{product_id, tie, score, components{tie,channel,value,
                          variety}, reasons[], filtered_by}],
                        chosen_product_ids JSONB, decided_by (autopilot|user),
                        decided_by_user_id -> users (SET NULL), decided_at, created_at
```

- One row per post. `candidates` is what was computed when the post was planned: it is not
  recomputed when products change later, so the explanation stays the one that was acted on.
- No table for channel statistics: "posts of this product on this Page" is a query over
  `publication_links`, `affiliate_links` and `publication_jobs`.
- Enum-like columns are VARCHAR + CHECK; names follow `affilio/db/base.py`.

## Flow

```
planner picks a video and a Page (unchanged)
  -> placement.candidates(video, Page)      ties, filters, scores, reasons
  -> linked tie      -> links attached as today; suggestion row state=attached
     weaker tie only -> no link attached;     suggestion row state=suggested (top 3);
                        the post stays ready_for_review
     none            -> no link;              suggestion row state=none
person on Today -> sees products, or "Suggested: A, B, C" each with its reasons
                -> keeps, picks or removes  -> today.edit (as now) + suggestion row state=decided
approve -> snapshot freezes links and the delivery plan (unchanged)
```

## Modules

A new module `placement`, after `routing` and before `autopilot` in `DOMAIN_MODULES`: it reads
products, media lineage, production jobs, channel profiles and rules, and publications, and is
called by the planner. It owns `placement_suggestions`. Products' new columns belong to
`products`.

## API

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/placement/suggestions?publication_id=` | editor | The row for a post: candidates, components, reasons, what was chosen |
| GET | `/placement/preview?media_asset_id=&social_account_id=` | editor | The same, computed now, for a post not yet planned (the composer) |
| POST | `/placement/suggestions/{id}/decide` | editor | `{product_ids}`: sets the post's links through `today.edit` / `update_content` and records the decision |
| PATCH | `/products/{id}` | editor | gains `category_id` |

`TodayCard` gains `suggestion {state, candidates[…3], reasons}`.

## Rights

- A decision (`placement_suggestions.chosen_product_ids`, a post's links) is written by the API
  for a signed-in person with the editor role, or by the planner inside the server. Each is
  audited (`placement.decided`).
- **The Studio worker's database account gets no right on `placement_suggestions`,
  `publication_links` or `product_media_links`**, in v0 or later. When v1 adds features computed
  on the PC, the worker may insert rows of features only; turning features into a suggestion
  stays on the server. A test with the restricted account asserts the refusal, as
  `test_the_restricted_account_can_localize_and_nothing_more` does for localization.
- Integration keys (`products:ingest`, `studio:register`) cannot read or write suggestions.

## Tests

- Each tie is found and ranked; a job with two products gives no candidate; lineage is
  followed one step and no further.
- Each filter removes its product and says why; a blocked Page category blocks only when the
  product has a category.
- The repeat rule counts planned and published posts on that Page, not on others, and not
  cancelled ones.
- A linked product is attached exactly as before this milestone (the planner's existing tests
  stay green unchanged).
- A weaker tie attaches nothing and holds the post for review even with `auto_approve`.
- A decision sets the links, records who and what, and survives a replan.
- A video blocked by usage shows the block and no suggestion is acted on.
- The restricted worker account is refused on the three tables.
- Migration up, down, up; models and migration agree.
- Web: the card shows the reasons in words; a suggestion never looks attached.

## Risks

- **Coverage.** If few videos have a linked product, v0 changes little. Measure first
  (question 6).
- **Categories chosen by AI.** A wrong category offers the wrong products. It is only ever
  a suggestion to a person (the `category` tie never attaches), it is marked `ai`, and it
  can be corrected; how often it is right on this catalogue is not known until it runs.
- **Weights without data.** The numbers are judgment; with no performance data nothing can show
  that a higher score sells more. The engine version is recorded so they can be changed.
- **Reup videos.** They show someone else's product. A product "matching" such a video is a
  similar product, not the one shown; attaching it as if it were shown may mislead viewers.
  v0 never attaches on a weak tie for this reason.
- **Two link stores.** `products.affiliate_url` and `affiliate_links` can disagree; v0 keeps
  the planner's rule (the product's URL, through `ensure_product_link`).

## Later versions (not specified here)

- **v1, words.** For localized Reup sources the Vietnamese lines are already in
  `studio_tracks.body`; matching them against product names and categories needs no GPU and
  could be a server-side job like categorising. For uploaded finals there are no words:
  transcribing them is a new job for the PC (a fourth queue table, grants, the `gpu`
  capability).
- **v1, images.** Needs product images fetched and kept (today only URLs), an embedding model
  on the PC, and somewhere to keep vectors (ADR 0028).
- **v2, learning.** Needs M4: without clicks and orders per post there is nothing to learn from.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `PLACEMENT_REPEAT_DAYS` | 7 | Within this many days of a post on the same Page a product comes after the others, and is used only when they do not fill the post |
| `PLACEMENT_MAX_PRODUCTS` | 5 | Products on one post (never above the five link comments a post can carry) |
| `PRODUCT_LINK_CHECK_DAYS` | 14 | How old a link check may be before the product is checked again; 0 turns the check off |

## Decided (product owner, 2026-12-15)

1. Autopilot attaches products in state `testing` or `winner`; `shortlisted` is only
   suggested; `discovered`, `paused` and `archived` never.
2. A fully automatic Page does not post a **suggested** product without a person.
3. The same product returns to a Page after 7 days by default; a setting.
4. Having received a sample is not a condition: buying is a different flow.
5. On a Reup video a product of ours may be offered; the caption does not say "similar",
   because the product is a recommendation and was never claimed to be the one shown.
6. Up to 5 products on a post by default; a setting.
7. A product's affiliate link is checked every two weeks; the owner states Shopee allows a
   link to be opened by its owner, since commission is on orders, not clicks.
8. A product's category in the tree is chosen by AI from the organization's list and can be
   corrected; a product related to the video's category is enough to be suggested.
9. The provider and the model can be changed, for every AI job in AFFILIO and not only for
   categorising products: milestone AI1. Categorising does not run on the Studio PC.

10. (2026-12-14, replaces the `discovered` part of 1.) A `discovered` product that came from
    AffiScout **is attached** by Autopilot, and a post carrying one **waits for a person**, who
    may change the products and approves. It is never published on Autopilot's word alone,
    on any Page, until the product is `testing` or `winner`. Read from the owner's words
    ("still attached by itself, but the user can choose again and approves").
11. (2026-12-14) A product a person put on a video for one Page is attached by Autopilot to
    the same video on another Page (tie `chosen_before`), subject to the filters, and the
    card says why.

12. (2026-12-14) When a person chooses a product on a post, it is also recorded as the
    video's product, marked as coming from a post.

13. (2026-12-14, refines 3) The repeat period is a preference, not a ban: fresh products
    first, a recently posted one only when there are not enough others, said on the card.
14. (2026-12-14, confirms 10) A post carrying a `discovered` product waits for a person on a
    fully automatic Page too.

## Still open

Nothing. Order of work: AI1 steps 1 to 3, then PM1, then AI1 steps 4 and 5.
