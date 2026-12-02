# AFFILIO Reup Chrome extension

Click it on a Douyin video page: AFFILIO Reup Studio opens with that video, says whether the
workspace already has it, and asks for the video file. ADR 0019 explains what it does and does
not do.

- Load: `chrome://extensions` → Developer mode → Load unpacked → this folder. The first click
  opens the options page for the AFFILIO address.
- Permissions: `activeTab` (the clicked tab's address, only when clicked) and `storage` (the
  AFFILIO address). No host access, no content scripts, no downloads, no cookies.
- Tests: `node --test apps/reup-extension/test/extension.test.mjs`
