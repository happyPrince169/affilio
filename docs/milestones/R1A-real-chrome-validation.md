# R1A: Real Chrome operator validation

Status: **ready for the operator; real Chrome toolbar interaction NOT VERIFIED yet.**
Branch `reup-r1`, worktree `/home/mianguyen/AI/aff/affilio-r1a`. Nothing deployed.

## 1. Extension folder

    /home/mianguyen/AI/aff/affilio-r1a/apps/reup-extension

There is no build step: this folder is the unpacked extension. The `test/` folder and
`README.md` in it are ignored by Chrome. Google Chrome 143 on this workstation parsed and packed
it without errors (in a scratch copy with a throwaway profile; the pack was not used).

Permissions: `activeTab`, `storage`. No host permissions, content scripts, downloads, cookies,
scripting or debugger. The extension has no icon of its own; Chrome shows a grey tile with "A".

## 2. Start AFFILIO locally (local demo database, not production)

From a terminal on this workstation:

    W=/home/mianguyen/AI/aff/affilio-r1a
    PY=/home/mianguyen/AI/aff/affilio/apps/api/.venv/bin/python
    S=/tmp/claude-1000/-home-mianguyen-AI-aff-affilio/7a5a3cca-b356-5473-9712-142a7cc2bc8f/scratchpad
    . $S/r0bdemo.sh                       # demo database and local media folders
    export PYTHONPATH=$W/apps/api/src
    cd $W/apps/api && $PY -m uvicorn affilio.main:app --host 127.0.0.1 --port 8100 &
    MEDIA_SOURCES_WRITABLE=true MEDIA_UPLOADS_WRITABLE=true $PY -m affilio.worker &
    $PY -m affilio.worker.studio &
    cd $W/apps/web/.next/standalone/apps/web && \
      API_INTERNAL_URL=http://127.0.0.1:8100 PORT=3100 HOSTNAME=localhost node server.js &

Or run `bash $S/r1a-start.sh`, and stop with `bash $S/r1a-stop.sh` (it stops only ports
3100/8100 and these workers). The scratch folder is temporary; after a reboot use the commands
above, which need `r0bdemo.sh` there. If it is gone, ask for the stack to be recreated.

Check: http://localhost:3100/login opens. Test account (local demo database only):
`demo@studio.local` / `studio-demo-pass`.

## 3. Install in Chrome (once)

1. Open `chrome://extensions`.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose
   `/home/mianguyen/AI/aff/affilio-r1a/apps/reup-extension`.
4. "AFFILIO Reup 0.1.0" appears with no errors and no warnings. Note anything shown.
5. Click the puzzle icon in the toolbar → pin **AFFILIO Reup** (tooltip: "Send to AFFILIO").
6. Click the pinned button once on any page: the options page opens. Enter
   `http://localhost:3100` → **Save** → "Saved."
7. Open http://localhost:3100 and sign in with the test account.

## 4. Checklist (operator, real Chrome)

Use only videos and files you are allowed to use. The extension never downloads; it only reads
the address of the tab you click it on.

| # | Do | Expected | Result |
|---|----|----------|--------|
| A | Open a normal Douyin video (`www.douyin.com/video/…`, or a video opened from the feed, whose address has `modal_id=`). Click the button. | A new tab next to it: AFFILIO Reup, "Import from Douyin", the link, state **New**, and a file field. | |
| B | Open a photo post (`/note/…`). Click. | No tab opens. Button shows a red "!" for ~6 s; hovering says it is not a single video. | |
| C | Open a profile (`/user/…` without `modal_id`). Click. | As B. | |
| D | Open a live stream (`live.douyin.com/…`). Click. | As B. | |
| E | Open any other site (e.g. `example.com`). Click. | No tab opens. The hint says to open a Douyin video page. | |
| F | Open `https://www.douyin.com/video/7706127554326903360`. Click. | AFFILIO shows **Already here** and asks for no file. (The local demo database holds a synthetic test clip under this id, from R1.) | |
| G | Open a new video you may use, click, then choose the file you have for it (for example from Douyin's own download, if the author offers it). | "Importing", progress on the Reup page, then the video in **Library** with platform douyin, the link and class "Third party". | |
| H | Sign out of AFFILIO (or open the AFFILIO tab in a private window). Click on a video. | The AFFILIO login page opens; after signing in you land on the same Douyin link, already checked. | |
| I | On G's video, click again. Also try choosing a file again in a second tab opened before G finished. | Again: **Already here**, no file field. A second file for the same video is refused or ends as "already in this workspace"; never two sources. | |
| J | `chrome://extensions` → AFFILIO Reup → Details. | Site access: none. Permissions listed: none beyond the active tab. | |

Report each as PASS / FAIL with a screenshot of anything unexpected. Do not send cookies,
passwords or session tokens.

## 5. Status before the operator test

| Check | Status |
|-------|--------|
| Manifest valid in Google Chrome 143 (pack) | PASS (automated, scratch copy) |
| Extension loads and works in Chromium for Testing 151 (unpacked, Douyin page mocked) | PASS (R1, mocked) |
| Toolbar click in real Chrome gives the tab address and opens AFFILIO | NOT VERIFIED |
| A–J in real Chrome | BLOCKED: needs the operator |
| AFFILIO reachable at http://localhost:3100 from this workstation | PASS |
| Douyin reachable from this workstation | PASS (HTTP 200) |
| Link check against the running stack: known video → in_library, live stream → unsupported | PASS (API) |
| Duplicate refused before upload | PASS (automated tests) |
| No production or NAS resource touched | PASS |
