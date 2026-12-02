# R1: Douyin importer

Status: **implemented locally with option A (ADR 0019): operator-initiated, operator-supplied file.** Local branch `reup-r1` (from
`reup-r0c` `2a1b7c5`). Not deployed, not accepted.

## Feasibility (live, 2026-12-02, from the Ubuntu workstation, about 10 requests in total)

| Question | Finding |
|----------|---------|
| Is Douyin reachable? | Yes: `douyin.com`, `iesdouyin.com`, `v.douyin.com` answer in about 1–2 s. |
| Video page `www.douyin.com/video/<id>` | Plain HTTP gets an anti-bot JavaScript challenge (`_$jsvmprt`), no video data. |
| Share page `www.iesdouyin.com/share/video/<id>/` | 200, but the HTML no longer carries the video: no description, author, size or media URL. The page loads them in the browser through signed API requests made by obfuscated code. |
| Share links `v.douyin.com/<code>/` | Resolve with plain redirects, no login. One live link led to a live stream (`webcast.amemv.com`), and an unknown code leads to the home page. |
| URL and video id extraction | Works without any request for `/video/<id>`, `/share/video/<id>`, `?modal_id=<id>` and bare ids. Share links need one or two redirects. |
| Metadata | Not available to a server without the signed requests. Only the video id and canonical URL are certain. |
| Media download from a server | **Not feasible without circumventing Douyin's access controls** (reproducing the signature, or running an automated browser to pass the bot check). Not attempted. |
| Authentication | Not needed to resolve share links. Not determined for media; a server cannot reach it either way. |
| Rate limits | Not measured. The test stayed at about 10 requests, and none was refused. |
| Browser-assisted import | **Necessary** for acquisition. Not tested live: it needs the operator's own browser. |

The existing `xdouyin` extension confirms the browser route: it reads the `<video>` element of the
page the operator has open and saves it through Chrome. Its channel listing (profile scraping)
is out of scope.

## Architecture decision

- Platform logic is in one module, `studio/douyin.py`: it reads links, resolves share links and
  builds import metadata. Generic ingestion stays in R0B.
- A file acquired later must enter through the existing source import (`POST /studio/reup/imports`
  plus the ordinary chunks) with the metadata from `douyin.import_item`. That gives SHA-256,
  validation, duplicates, preview, the worker and the library with no new queue, worker or library.
  `UNIQUE (workspace, platform, video id)` already prevents a second registration.
- The NAS and the PC worker cannot acquire media (see above), so no server-side downloader exists.

### Decision needed: how a file is acquired

| Option | What the operator does | Concerns |
|--------|-----------------------|----------|
| A. AFFILIO browser extension in the operator's own Chrome | Opens a Douyin video normally, clicks "Send to AFFILIO" (1 action per video). The extension sends the file the page plays, with its id and author, to the R0B import using the operator's AFFILIO session (no API key in the extension). | Which media the page plays (the web player's stream) vs. what Douyin offers for download (watermarked) is a permission question for the owner. CLAUDE.md §6 forbids browser automation for publishing and analytics. An ADR should state that this is operator-initiated acquisition, one video at a time. |
| A+. The same extension, given the pasted list | Paste links, Import. The extension opens each link in the operator's browser one at a time. | This is browser automation in the operator's session. Needs an explicit decision, rate limits and a stop on any challenge or CAPTCHA. |
| B. Files from sellers or creators | Ordinary R0B import (drag and drop) plus the link check. | No platform risk; depends on the partner. |
| C. Douyin Open Platform (official API) | Only for accounts that authorise AFFILIO. | Whether it can deliver another account's video file is unverified and unlikely. |

Recommendation: **A** (single video, operator-initiated), with an ADR. Decide A+ separately.

## Implemented now

`POST /api/v1/studio/reup/douyin/check` (editor, workspace access) takes pasted text (one or many
links, share text, bare ids; up to 100 links) and answers, per link: `new`, `in_library`,
`repeated` (same link or video twice), `invalid` (not Douyin), `unsupported` (photo post, live
stream, profile, expired share link) or `unresolved` (share link did not answer; try again).
It downloads nothing.

- **Share links:** redirects are followed by hand.
  - At most 5 hops, 5 s timeout, bodies never read.
  - Only exact Douyin host names; https after the first hop.
  - Every hop's DNS answer must be a public address; anything else is refused before it is
    contacted.
- **Look-ups:** at most 4 at a time.
- **Duplicates:** checked only inside the workspace, so another workspace's copy is never
  mentioned.

## Option A as built (ADR 0019)

1. The operator opens a Douyin video in Chrome and clicks **AFFILIO Reup**
   (`apps/reup-extension`). The extension reads only that tab's address and opens
   `/reup?douyin=<canonical link>` next to it. Photo posts, live streams, profiles and other sites
   only show a hint on the button. The first click ever opens the options page for the AFFILIO
   address.
2. AFFILIO, already signed in or after sign-in (which returns to the same link), checks the link
   at once. If the video is already in the workspace, it says so and asks for nothing.
3. For a new video, the operator chooses its file. It is imported through R0B with platform
   `douyin`, the canonical URL, the video id and class `third_party`. Progress, retry and errors
   are the import panel's; previews and the library follow automatically.

**From Douyin** on the Reup page does the same for pasted links and share texts. A video id
already in the workspace is refused before upload (`source_exists`), and again at registration
for two uploads that race.

Acquisition method: **the file is supplied by the operator.** AFFILIO and the extension never
download from Douyin. Whether Douyin's own download is offered for a given video, and on what
terms, was not verified: it needs a real browser with a signed-in operator.

## Tests

- `tests/test_douyin_links.py`, 32 tests, all network answers mocked: parsing (single, batch,
  share text, bare ids, look-alike hosts, credentials, ports, schemes, photo posts, `modal_id`),
  redirects (relative, chains, off-host, metadata IP, loopback, `file:`, live stream, downgrade,
  loop, DNS answering a private address, timeout), bounded concurrency, metadata, workspace
  isolation, RBAC and limits.
- Live checks (not in the suite): eight links in 0.97 s with the expected states (see the report).

## Not done (scope)

No download, crawling, profile scraping, scheduled harvesting, CAPTCHA handling, watermark removal,
editing or publishing.
