# AFFILIO Reup Chrome extension

On a Douyin video page, a small **AFFILIO Reup** panel shows whether the video is new or already
imported, and offers **Send to AFFILIO** (download the file the page plays and import it into the
Source Library) and **Download** (save it with Chrome). The toolbar button opens a popup with the
same status and buttons; nothing opens AFFILIO. Manual file import stays in AFFILIO (From Douyin).
See ADR 0019 (amendment R1B).

- Load: `chrome://extensions` → Developer mode → Load unpacked → this folder. Fixed extension ID
  `kdpklcfnaljiakddjnmkeijldjfadcib`.
- Setup: the options page asks Chrome to let the extension reach the AFFILIO address. AFFILIO must
  list `chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib` in `CORS_ORIGINS`.
- Permissions: `activeTab`, `storage`, `downloads`; hosts `www.douyin.com` and Douyin video CDNs;
  AFFILIO's address on request. No cookies, scripting, debugger or request rewriting.
- Tests: `node --test apps/reup-extension/test/extension.test.mjs apps/reup-extension/test/importer.test.mjs`
