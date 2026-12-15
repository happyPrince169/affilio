# R1E: A Reup video goes to one Page, once; parts of a long video follow each other

Status: **built locally** (2026-12-15), not deployed. Asked for by the product owner:
"each Reup video should be posted once, to one channel; let the person choose the output
channel at import in the Reup extension; in AFFILIO select several videos and assign the
channel, with a button for AI to assign; videos cut from one long video must be posted one
after another." Decision: ADR 0030.

## What exists today (read in the repository, 2026-12-15)

- **A video may go to several Pages.** Autopilot's only rules are "never the same video twice
  on a Page" and "one Page a day per video" (`autopilot/planner.py:11-12, 474, 512-516`), so
  an approved final spreads to other Pages on later days. Nothing pins a video to a Page:
  neither `studio_assets` nor `media_assets` has a target Page.
- **In practice a video is posted once**: 77 posts on 76 videos on production (PM1's count).
- **The extension chooses one thing at import, the category** (`apps/reup-extension`,
  `panel.js:382`), kept in `chrome.storage.sync` and sent in `item` to
  `POST /studio/reup/imports`. The manifest refuses unknown fields
  (`ManifestItem`, `extra="forbid"`), so the server learns a field before the extension
  sends it.
- **The Reup library selects several sources** (`source-library.tsx:222-239`) and has bulk
  actions (classify, make Vietnamese versions, add to project). No bulk Page, no bulk category.
- **A final knows its source** (`media_final_sources`, `StudioEdit.final_asset_id`), and the
  parts of a cut know their order (`StudioCutPlan.edit_ids`, key `cut-<plan>-<nnn>`, title
  "… (3/15)"). **Nothing in Autopilot or publishing reads that order**: each part is an
  ordinary final. ADR 0027 left "whether Autopilot may schedule the parts one after another"
  undecided.
- **Which Page suits a video** is already computed for finals by the routing engine
  (`accounts/routing_engine.py`: a Page's allowed, preferred and blocked categories).
  AI already categorises a source from its title, description, hashtags, creator and one
  frame (`studio/categorize.py`).

## Scope

1. **A Reup source has a Page it is for.** `studio_assets.target_account_id` (nullable), with
   who set it (`person`, `ai`) and when. Every final made from the source (the Vietnamese
   version, each part of a cut) is for that Page.
2. **A video is posted once on a platform** (owner, 2026-12-15: "apply it to every video; it
   may go to another channel, but on another platform"). Any video, Reup or the shop's own,
   has at most one post per platform that is not cancelled, whether a person or Autopilot
   planned it. A cancelled post does not count; a failed one is retried in place, not
   planned again. The rule is checked where posts are created.
3. **The Page is chosen at import.** The extension shows a second select beside the
   category: the organization's Pages, "Let AFFILIO choose" first. The choice is remembered
   like the category and sent with each import.
4. **Several at once in AFFILIO.** In the Reup library, with sources selected: "Send to
   Page…" (a Page, or none) and "Let AI choose". The Page shows on each card and can be
   filtered on, including "no Page yet".
5. **AI chooses when asked.** For each source without a Page, the model picks one of the
   organization's Pages or none, from the source (title, description, hashtags, creator,
   category, one frame) and each Page (name, what it is about, its audience, the categories
   it prefers and blocks). The answer is marked `ai` and is changed like any other. It is
   one more AI job (`page_choice`) with its own choice of model (AI1). It never overwrites a
   person's choice, and never chooses a Page that blocks the source's category.
6. **Autopilot follows the Page.** A final whose source has a Page is planned only there.
   One whose source has none is placed by the routing rules as today, and then stays there
   (rule 2). A Page that blocks the video's category, is on hold or is disconnected gets
   nothing, and the card says why the video is waiting.
7. **Parts follow each other.** The parts of one cut are a series on the source's Page:
   part n+1 takes the Page's next slot after part n, and no other video is planned on that
   Page between them. A part is never planned before the one before it is planned. A part
   not yet approved, or sent back, makes the series wait on that Page for it; the wait is
   shown on Today with the part that holds it. A part cancelled by a person is skipped, and
   the series goes on.

## Data model (one migration, with downgrade)

```
studio_assets   + target_account_id -> social_accounts (SET NULL), target_origin (person|ai),
                  target_set_at, target_ai_state (pending|failed, as the category's)
ai_job_choices  job gains 'page_choice' (CHECK widened)
```

- Nothing is added to `media_assets`: a final's Page is read through its source
  (`media_final_sources`), and its place in a series through its edit's cut plan. Two
  service functions give that to the planner: `studio.target_of(final)` and
  `studio.series_of(final)`; the planner does not read Studio's tables.
- The module order allows it: `studio` comes before `autopilot`.

## API

| Method | Path | Who | What |
|---|---|---|---|
| POST | `/studio/reup/imports` | extension key | `item` gains `target_account_id` or `target_ai` |
| GET | `/studio/reup/pages` | extension key, editor | The Pages a source may be sent to: id and name only |
| POST | `/studio/reup/sources/target` | editor | `{ids, account_id or null}`: set or clear for many |
| POST | `/studio/reup/sources/target/ai` | editor | `{ids}`: ask AI for those without a Page |
| GET | `/studio/reup/sources` | editor | gains the Page on each source and a filter |

## Rights

- The extension's key gets the Pages' ids and names, nothing else about a Page.
- The Studio worker on the PC writes none of this: the choice is made on the server.
- A source in a client's workspace can be sent only to Pages that workspace may use, as
  publishing already requires.

## Tests

- A final from a Reup source is planned once: a second plan, by a person or by Autopilot,
  on any Page, is refused with a reason; after a cancel it may be planned again.
- A source's Page decides where each of its finals goes; a blocked or held Page plans
  nothing and says why.
- Three parts land on three consecutive slots of one Page, in order, with nothing between;
  a part waiting for review holds the next ones; a cancelled part is skipped.
- The extension's manifest with a Page, with "let AFFILIO choose", and with a Page of
  another organization (refused).
- Bulk set and clear, the filter, an editor's rights; AI's answer outside the list is an
  error and a person's choice is never overwritten.
- Videos the shop filmed are planned exactly as before.
- Migration up, down, up; models and migration agree.

## Changes to earlier decisions

- R1 ("one Page per video per day; never twice on a Page") stays for the shop's own videos;
  for Reup it becomes "one Page, once".
- ADR 0027's open point is closed: Autopilot schedules the parts one after another.
- PM1 decision 11 (a product chosen for a video on one Page is carried to the same video on
  another Page) has no case left for Reup videos.

## Risks

- **A series can hold a Page.** A part nobody reviews stops that Page's Reup queue behind it.
  Shown on Today; a person can skip the part or the rest of the series.
- **Long series fill a Page for days.** Forty parts at three posts a day is two weeks of one
  story on one Page. A setting per Page caps how many posts a day a series may take, the
  rest of the day going to other videos (see open question 2).
- **AI's choice is only as good as the Pages' descriptions**, which are sparse today.

## Decided (product owner, 2026-12-15)

1. A series takes every slot of its Page until it ends; nothing is posted between two parts.
   How many posts a day a Page makes is the Page's own setting, which can be raised.
2. A Reup video nobody sent to a Page is placed by the routing rules as today, and stays.
3. The rule "once" is for every video and is per platform: another channel may have the video
   only on another platform.

## Built (2026-12-15, local; not deployed)

Migration 0044; `studio/targets.py`; the extension 0.6.0 (a Page select beside the category);
the library's Page filter, "Post selected on" and "Let AI choose the Page"; the AI job
`page_choice`; the planner's series pass; the once-per-platform check in
`publishing.create_job`. Differences from the text above:

- A Page target and a series exist only for finals made from Reup sources (a cut is of a
  Vietnamese version). The once rule is for every video.
- The extension's first option is "AFFILIO chooses" (no Page: the routing rules decide when
  the video is planned); "AI chooses" asks the model at import.
- A series that has started and cannot go on holds its Page: other videos are told "no
  Page capacity"; the waiting parts say which part they wait for.
- R1's rules "one Page a day" and "never twice on a Page" are now implied by "once".

## From the video list too (owner, 2026-12-15; migration 0045)

"In the general video list it must be possible to attach it too." A finished video can be
sent to a Page from Videos: "Select videos", then "Post on". The Page shows on each card.

- The choice is kept on the video itself (`media_assets.target_account_id`), so a video the
  shop filmed can have a Page too.
- A Page chosen on a raw Reup video is inherited by its Vietnamese version and by every
  part cut from it (owner, same day). A Page chosen on the finished video itself comes
  before the inherited one; "No Page of its own" gives the video back to its source's.
- `GET /studio/videos/targets?ids=…` and `POST /studio/videos/target` (editor). They live in
  `studio` because the answer needs the lineage; `media` comes before `studio` and cannot
  read it.
