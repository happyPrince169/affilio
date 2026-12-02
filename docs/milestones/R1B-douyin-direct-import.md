# R1B: Douyin direct importer (Chrome extension panel)

Status: **implemented locally; real Chrome on real Douyin NOT VERIFIED yet.** Branch `reup-r1`,
worktree `/home/mianguyen/AI/aff/affilio-r1a`. Decisions: ADR 0019 amendment R1B. Not deployed.

## What the operator does

Open a Douyin video → **Send to AFFILIO** in the panel, or in the popup of the toolbar button → the
video is in the Source Library. Nothing opens AFFILIO; the popup and the panel show the same state,
and the work continues when the popup closes.
One click when Douyin gives the page a whole file. Otherwise the panel says why, and the operator
uses Douyin's own download or a file they hold, then imports it in AFFILIO (fallback).

| Panel shows | Means |
|-------------|-------|
| New | not in the chosen workspace |
| Already imported | in the workspace; Send is off, Download stays on |
| Unsupported | not a single video (photo post, profile, live stream, feed without a video id) |
| Downloading / Uploading / Processing, with a bar | sending |
| Imported | in the Source Library |
| Sign in | AFFILIO session missing or expired: sign in, then Retry |
| Verify | Douyin asks for verification or login, or refused the file: complete it on the page, then Retry |
| Failed | with the reason; Retry where it can help |

## How it works

| Part | Does |
|------|------|
| `panel.js` (content script, `www.douyin.com` only) | Watches the address (Douyin changes video without reloading). Picks the video in view: playing first, then largest. Reads its `https` sources, the page title and the creator. Detects known challenge and login elements. Acts only on clicks. |
| `background.js` | Status: R1 `/douyin/check`. Send: fetches the file (no Douyin cookies), checks it is MP4 or WebM, takes SHA-256, runs the R0B import (`/studio/reup/imports`, chunks with SHA-256, complete) and waits for the worker. Download: `chrome.downloads` to `Downloads/AFFILIO Reup/`. At most 2 imports at a time. A refused or broken transfer keeps the file and session for Retry. |
| `importer.js` | The steps above, testable without Chrome. |
| `popup.html`, `popup.js` | Toolbar popup (v0.3): asks the panel of the active Douyin tab for its state and presses its buttons. |
| AFFILIO | Unchanged apart from configuration: `CORS_ORIGINS` lists the extension's fixed origin. A known video is refused before upload, and duplicates are decided at registration (R1). |

Metadata: platform `douyin`, canonical URL, video id, creator (when the page shows it), title
from the page title, SHA-256 checked by the server, class `third_party`.

## Tests

| Kind | What | Result |
|------|------|--------|
| Unit (Node, mocked network) | 13 tests: page detection, permissions and forbidden APIs in the code, AFFILIO errors (login, CSRF, offline), media fetch (fallback address, 403, HTML instead of video, too large, cut off), chunked upload with SHA-256, offset resync, transient retries, resume, duplicate refusal, file names | PASS |
| Real Chromium for Testing 151, extension v0.2 unpacked, local AFFILIO; Douyin and its CDN replaced by a local HTTPS stand-in (DNS mapped; every other host unresolvable) | sign-in notice → Retry; New → Send → Imported in 2.5 s with correct title, platform, URL, class, creator, SHA-256 equal to the source file; reload → Already imported, Send off; 403 → Verify notice → Retry → Imported; CAPTCHA element → Verify, nothing fetched; `blob:` player → fallback message; photo post and profile → Unsupported; Download → file complete, same size | PASS (mocked Douyin) |
| Google Chrome 143 manifest check (pack, scratch copy) | v0.2 manifest and files | see report |
| Real Chrome, real Douyin | checklist below | NOT VERIFIED (operator) |

Test-only differences: AFFILIO's address was pre-granted in a copy of the manifest (Chrome's
permission prompt cannot be automated).

## Operator checklist (real Chrome, real Douyin)

Setup:
1. AFFILIO must run with `CORS_ORIGINS` including
   `chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib`. The R1A start script does this.
2. In `chrome://extensions`, remove the old unpacked copy, then **Load unpacked**
   `/home/mianguyen/AI/aff/affilio-r1a/apps/reup-extension`. The ID changes once, to the fixed
   one; the address is asked again.
3. Options page: `http://localhost:3100` → **Save and allow** → accept Chrome's question → it
   shows "Connected as …" (sign in to AFFILIO first if it asks).

| # | Do | Expected |
|---|----|----------|
| 1 | Open a video you may use (`/video/…`, or a video opened from the feed with `modal_id=`) | Panel at the bottom right: **New** |
| 2 | **Send to AFFILIO** | Downloading → Uploading → Processing → **Imported**; the video in Library with its title, creator, link, Third party |
| 3 | Reload the page | **Already imported**, Send off |
| 4 | **Download** | file in `Downloads/AFFILIO Reup/` |
| 5 | Photo post, profile, live stream | **Unsupported** |
| 6 | Sign out of AFFILIO, Send on a new video | **Sign in** → sign in → **Retry** → imported |
| 7 | If Douyin shows a verification or login | **Verify** → complete it → **Retry** |
| 8 | A video whose panel says the file cannot be saved directly | fallback: Douyin's own download, then **From Douyin** in AFFILIO with that file |
| 9 | `chrome://extensions` → Details | permissions as in ADR 0019 R1B, nothing more |

Report PASS / FAIL per line. Most useful on failure: the panel message, and the result of
`[...document.querySelectorAll('video')].map(v => v.currentSrc.slice(0, 40))` in the page's
DevTools console.

## Known limits

- Whether Douyin's web player uses a plain file (works) or a `blob:` stream (fallback only) is
  not known until the real test.
- If the CDN host is not one of the three listed, Send reports a network failure; Download may
  still work. The host would need adding to the manifest.
- The feed without `modal_id` in the address has no video id: Unsupported.
- The panel picks the video in view; with several large videos visible it could pick the wrong
  one. The title shown after import tells.
- Challenge detection uses known element names; a new kind of challenge shows up as a refused
  file instead.

## v0.3: toolbar popup (operator request)

In real Chrome the toolbar button opened AFFILIO in a new tab. It now opens a popup with the
panel's status, Send to AFFILIO, Download and Retry for the current Douyin tab, and opens no tab.
Real Chromium 151 with the local stand-in: popup **New** → Send → Starting → Downloading →
Uploading → Processing → **Imported**, the page's panel the same, no tab opened. Chrome showed
the popup itself (`chrome.action.openPopup`); its buttons were driven on the same `popup.html`
opened in a tab, because automation cannot reach a toolbar popup.

## Live findings (2026-12-02, Chromium for Testing on the workstation, 7 page visits, no login)

Observed only: no challenge appeared, nothing was solved or bypassed, and no tokens were
recorded (host, path, parameter names and `mime_type` only).

| Mode | Seen | Page | Result |
|------|------|------|--------|
| A | 4 of 6 visits with a player | Visible player is a `blob:` stream. A hidden `<video>` (width 0) holds 3 `<source>`s: two MP4s on `*.zjcdn.com` (`mime_type=video_mp4`) and `www.douyin.com/aweme/v1/play/…` (redirects to `*.douyinvod.com`). All carry `__vid` = the video id. | Each address serves the complete MP4 (8,174,123 bytes, `ftyp`) with **no cookies and no referer**: the extension can download and send it. |
| B | 2 of 6 | Stream only: the player fetches ranges (206) of two separate files on `*.zjcdn.com`, without `__vid`. | No single file to take: the panel says so (fallback). |

Extension 0.3.2 therefore looks through **all** `<video>` elements, hidden ones too, for sources
tagged with this video's `__vid`, as `xdouyin` read `video source`. It prefers the CDN files and
falls back to Douyin's play address. Preloaded feed videos carry other ids and are never taken.

### Page data (`RENDER_DATA`), extension 0.3.3

The operator's Chrome showed layout B (separate `media-video-avc1` and `media-audio-und-mp4a`
range requests, no `<source>` list). The page HTML itself carries
`<script id="RENDER_DATA" type="application/json">` (URL-encoded JSON). On `jingxuan?modal_id=`
pages, `app.videoDetail` has `awemeId`, `desc`, `authorInfo.nickname`, `video.dataSize` and
`video.playAddr` (progressive MP4s on `*.zjcdn.com`). Live check: both addresses served the whole
file without cookies or referer, and its size equalled `dataSize` (8,423,500 bytes).
Plain `/video/<id>` pages did not have it there, but mostly showed layout A.

The panel now tries, in order:
1. `RENDER_DATA`: exact id, title from `desc`, creator, size checked against `dataSize`.
2. Hidden `<source>`s with `__vid`.
3. Network records.

`RENDER_DATA` describes the video the page was loaded with. After Douyin switches video in
place, the id differs and it is not used, and the message asks for a reload.
