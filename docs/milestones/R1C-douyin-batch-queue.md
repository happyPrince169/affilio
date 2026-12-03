# R1C: Douyin batch queue (extension 0.4)

Status: **implemented locally on `reup-extension-batch-04`; not merged, not installed in the
operator's Chrome, not tested on real Douyin or real AFFILIO.** Decision: ADR 0019, amendment 0.4.

## What the operator does

1. Open a Douyin video. Press **Add to queue** on the panel (or in the toolbar popup).
2. Keep browsing and adding. Nothing has to finish first.
3. Click the extension's toolbar button. The popup lists the queue.
4. Press **Send all to AFFILIO** once. The popup can be closed.
5. Look at the results; only failed entries need attention.

**Send to AFFILIO** and **Download** for a single video work as before.

| Entry shows | Means | Actions |
|-------------|-------|---------|
| Queued | the file is in the browser, waiting | Remove |
| Sending | being uploaded, or AFFILIO is checking it | Cancel |
| Imported | AFFILIO confirmed it | Remove |
| Already in AFFILIO | the workspace has this video | Remove |
| Failed | with the reason | Retry, or "Open the video" when the file must be fetched again; Remove |
| Cancelled | stopped by the operator; the file is kept | Retry, Remove |

Also in the popup: **Stop** (ends the run after the video in hand), **Download all** (saves
every kept file once to `Downloads/AFFILIO Reup/`), **Clear finished** (removes Imported and
Already in AFFILIO, and their files).

In code the statuses are `QUEUED`, `TRANSFERRING`, `COMPLETED`, `DUPLICATE`, `FAILED`,
`CANCELLED`.

## How it works

| Part | Does |
|------|------|
| `panel.js` | New button. Sends the same page reading (`findMedia`) as Send. Does not lock the panel: answers carry the video id and are shown only while that video is on screen. |
| `queue.js` | The queue, testable without Chrome. Add: fetch the file now (`fetchMedia`, unchanged), SHA-256, store. Send all: one video at a time through `upload` and `settle` (unchanged apart from an optional fixed batch id). |
| `queue-store.js` | IndexedDB `affilio-reup`: entries, files and the run state in separate stores, so listing never loads a video. |
| `background.js` | Wires the queue to Chrome. Existing Status, Send and Download are untouched. |
| `popup.html`, `popup.js` | Queue Manager. Makes a small picture and reads the duration from the stored file, and saves files (a service worker cannot do either). |
| AFFILIO | Unchanged. No migration, no configuration. |

### Lifecycle and recovery

- **Every step is written before it is taken.** An entry holds its status, the import id and a
  batch id of its own.
- **Service worker.** Chrome stops an idle worker after about 30 seconds. During a run a light
  extension call every 20 seconds keeps it awake, and an alarm every 30 seconds starts it again
  if it was stopped anyway. On every start the worker resumes a run that was on.
- **Upload interrupted.** The entry keeps its import id; the next pass asks AFFILIO for the
  committed offset and sends only the rest.
- **Create answered but the answer lost.** The next pass looks for the import by the entry's
  batch id before creating one.
- **Complete done but the answer lost.** The next pass reads the import's state. The entry
  becomes Imported only when AFFILIO says so.
- **AFFILIO signed out, unreachable or not set up.** The run pauses with the reason; the
  video in hand goes back to Queued. Send all continues after the operator has fixed it.
- **A file AFFILIO rejects.** That entry fails alone; the rest go on. Retry starts a new import.
- **Stopped while adding.** The entry is marked Failed ("Adding this video was interrupted").

### Storage

- Evidence: a 300 MB file was stored and sent in Chromium 151. Douyin videos seen so far were
  about 8 MB.
- Before a file is stored, free browser storage must exceed its size plus 64 MB; otherwise the
  entry fails with "Not enough browser storage". A refusal by the browser at write time is
  reported the same way.
- Limits: 100 entries; three videos being added at once; AFFILIO's own file-size limit.
- Files are removed only by Remove or Clear finished. `unlimitedStorage` stops Chrome from
  evicting them.

## 0.4.1: which video is on screen (operator's real-Douyin finding, 2026-12-03)

On Douyin search results the operator saw "Already in the queue" on a video that had not been
added, and entries titled with the search page's title. A reading of that page showed that Douyin
keeps the neighbouring videos loaded, with their descriptions and authors, and marks the one on
screen (`data-e2e="feed-active-video"`, `data-e2e-vid`). In that reading the address agreed
with the mark, so a lagging address was **not confirmed** as the cause.

Changed, for the queue and for Send to AFFILIO, Download and the status alike:
- The video is the one Douyin marks as on screen; the address is used when there is no mark.
- Title (the video's description), creator and player are read inside that slide.
- The panel follows a change of the marked video, not only of the address, and ignores an
  answer about a video the operator has left.
- A video that is already queued shows **Queued** before any click.
- Download all no longer waits forever when a small file finishes before it is watched.

Not verified on real Douyin: the fix rests on one page reading and the local stand-in.

## 0.5.3: stopping a long file (operator request, 2026-12-03)

- **Cancel** while a file is being fetched from Douyin: on the panel, in the popup, and on the
  entry in the Queue Manager ("Getting the file… 12.3 of 38.5 MB"). Nothing is kept and the
  entry disappears; the video can be added again.
- **Cancel** during **Send to AFFILIO**: at once while the file is fetched, between chunks while
  it is uploaded. **Retry** continues; chunks already in AFFILIO are not sent again.
- A download that receives nothing for 60 seconds is given up with "Douyin stopped sending the
  file after … MB", instead of waiting for ever.
- Pause: for a queued upload, **Cancel** then **Retry** continues from where AFFILIO has it, and
  **Stop** ends the run after the video in hand. A download from Douyin cannot be paused, only
  cancelled and started again.

### 0.5.4 (the same day)

In real use Cancel on an entry that was being uploaded seemed to do nothing: it took effect only
between two 8 MB chunks, and on a slow line one chunk takes a minute or more. Cancel now cuts the
request in hand, for the queue and for Send to AFFILIO. What AFFILIO has already received stays,
and Retry sends only the rest.

## Tests

| Kind | What | Result |
|------|------|--------|
| Unit (Node, mocked AFFILIO and file fetch) | 18 queue tests: 10 videos, same video twice, video already in AFFILIO, new worker continues a run, interrupted add, network drop, lost create answer, lost complete answer, expired session, rejected file and Retry, cancel/remove/clear, cancel mid-upload, Stop, too large / no storage / no file, AFFILIO offline while adding, queue limit, lost file, popup write limits, code checks. Plus the 13 existing tests | 31 PASS |
| Local browser: Chromium for Testing 151, extension unpacked, Douyin and its video host replaced by a local HTTPS stand-in, AFFILIO replaced by a local server speaking the import API (`test/browser/queue.browser.mjs`) | 15 steps: add 10 across page changes; refresh and add again; Queue Manager with picture, title, creator, duration, size; popup closed and reopened; Download all; Send all with the service worker stopped at 2 of 10 and the popup closed; results and Clear finished; expired session; connection cut during upload; lost complete answer; Remove; single-video Send, Download and duplicate check; profile page; 300 MB file; a feed that keeps one address across swipes | 15 PASS (mocked Douyin, mocked AFFILIO) |
| Real AFFILIO (local or NAS) | the same import API with the real server and worker | NOT RUN |
| Real Chrome, real Douyin | checklist below | NOT RUN (operator) |

Test-only difference: the stand-in AFFILIO address is granted in a copy of the manifest.

## Operator checklist (real Chrome, real Douyin, AFFILIO)

Update, in `chrome://extensions`:
- If Chrome already loads the extension from the folder that now holds 0.4: press reload (↻).
  The saved AFFILIO address stays.
- If it loads another folder (R1B was loaded from the `affilio-r1a` worktree): **Load unpacked**
  the 0.4.1 folder. The ID is the same; if the options page is empty, enter the AFFILIO address
  again and press **Save and allow**.
- Then reload open Douyin tabs once. The two new permissions raise no question.

| # | Do | Expected |
|---|----|----------|
| 1 | On 3 to 5 videos you may use, press **Add to queue** | "Queued" each time; the button counts up |
| 2 | Add one of them again | "Already in the queue" |
| 3 | Toolbar button | the list, with pictures after a moment |
| 4 | **Send all to AFFILIO**, close the popup | after a while, all in the Library |
| 5 | Reopen the popup | all "Imported"; **Clear finished** empties it |
| 6 | Add 2 more, **Download all** | 2 files in `Downloads/AFFILIO Reup/` |
| 7 | Sign out of AFFILIO, **Send all** | "Sign in to AFFILIO, then press Send all" → sign in → Send all → imported |
| 8 | One video with **Send to AFFILIO**, one with **Download** | as before 0.4 |

## Known limits

- Whatever Send to AFFILIO cannot take (stream-only videos, a refused file) cannot be queued
  either; the panel says why.
- The file is held in memory while it is fetched and hashed, as in 0.3. Very large files (GB)
  were not tried.
- Pictures need a codec Chrome can show; otherwise the entry has no picture.
- Download all runs in the popup: closing it midway leaves the remaining files unsaved (they
  stay in the queue and are saved on the next press).
- A cancelled or removed upload leaves its partial import in AFFILIO until it expires there.
- An entry AFFILIO keeps "processing" stays Sending and is asked about every 30 seconds until
  it settles or is cancelled.
- The queue belongs to one Chrome profile on one computer.
- Removing the extension deletes its stored files.
