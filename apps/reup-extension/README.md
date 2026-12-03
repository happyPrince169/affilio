# AFFILIO Reup Chrome extension

On a Douyin video page, a small **AFFILIO Reup** panel shows whether the video is new or already
imported, and offers **Send to AFFILIO** (download the file the page plays and import it into the
Source Library) and **Download** (save it with Chrome). The toolbar button opens a popup with the
same status and buttons; nothing opens AFFILIO. Manual file import stays in AFFILIO (From Douyin).
See ADR 0019 (amendment R1B).

Since 0.4, **Add to queue** keeps the file of the video being watched in the browser, and the
popup's Queue Manager sends the whole queue with **Send all to AFFILIO** (or saves it with
**Download all**). One click per video; nothing is opened or listed automatically. See
`docs/milestones/R1C-douyin-batch-queue.md` and ADR 0019 (amendment 0.4).

Since 0.5, a **Category** choice (None, AI chooses, or one of AFFILIO's product categories) goes
with every video sent or queued, together with what the page says about it (hashtags, posting
date, creator id, collection, counters). See `docs/milestones/R1D-source-categories.md`.

- Load: `chrome://extensions` → Developer mode → Load unpacked → this folder. Fixed extension ID
  `kdpklcfnaljiakddjnmkeijldjfadcib`.
- Setup: the options page asks Chrome to let the extension reach the AFFILIO address. AFFILIO must
  list `chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib` in `CORS_ORIGINS`.
- Permissions: `activeTab`, `storage`, `downloads`, `alarms`, `unlimitedStorage`; hosts `www.douyin.com` and Douyin video CDNs;
  AFFILIO's address on request. No cookies, scripting, debugger or request rewriting.
- Tests: `node --test apps/reup-extension/test/*.mjs`. Local browser test (by hand, needs
  Playwright and Chromium): `test/browser/queue.browser.mjs`, see its header.
