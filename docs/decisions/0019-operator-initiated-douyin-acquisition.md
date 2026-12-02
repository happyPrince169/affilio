# ADR 0019: Operator-initiated Douyin acquisition

Status: accepted for R1, amended for R1B (local, not deployed). Date: 2026-12-02.

## Context

Reup needs videos that exist on Douyin. R1's feasibility test found that a server cannot read
Douyin videos without circumventing its access controls: an anti-bot challenge, and signed
requests made by obfuscated code (docs/milestones/R1-douyin-importer.md). CLAUDE.md §6 forbids
browser automation, cookie replay and scraping for publishing and analytics.

## Decision

1. **A person starts every acquisition, one video at a time.** The AFFILIO Reup Chrome extension
   acts only when the operator clicks it on a Douyin video page they opened themselves. It reads
   that tab's address (`activeTab`) and opens AFFILIO with the canonical video link. Nothing runs
   in the background, nothing is crawled, and no page is opened by the extension except AFFILIO.
2. **AFFILIO never fetches Douyin media.** The operator supplies the file: one Douyin's own
   download offers (where the author allows it) or one they otherwise hold and may use. AFFILIO
   does not read playback streams, remove watermarks or alter the file. Opening a video in Chrome
   does not authorise downloading it; whether a file may be used is the owner's responsibility,
   outside AFFILIO (ADR 0018).
3. **Provenance stays with the file.** The link fixes platform, canonical URL and video id. The
   source is registered as `third_party` until someone reclassifies it, and every R0A–R0C
   safeguard (lineage, usage confirmation, workspace isolation) applies.
4. **The extension holds no credentials.** The operator signs in to AFFILIO in the page it opens.
   The extension stores only the AFFILIO address, and its permissions are `activeTab` and
   `storage`: no host access, content scripts, downloads, cookies or scripting.
5. **One pipeline.** The file enters through the R0B source import (resumable upload, SHA-256,
   duplicates, worker, previews, library). A video id this workspace already has is refused
   before upload and, for races, at registration.

## Why this is not the prohibited automation

CLAUDE.md §6 forbids AFFILIO operating platforms on its own: posting, reading statistics,
replaying sessions. Here no platform is operated by software: the operator browses Douyin as
any user does and gives AFFILIO a link and a file. Automating the operator's browser, for example
opening pasted links one after another, would cross that line and needs a separate decision.

## Consequences

- One click on Douyin, then one file choice in AFFILIO, per video. Batches of pasted links are
  checked in AFFILIO; each new video still needs its file.
- Automatic acquisition stays impossible until a permitted mechanism exists (an official API or
  files delivered by partners).
- The extension does not depend on Douyin's page structure, only on its address format.

## Amendment R1B: direct acquisition (product owner decision, 2026-12-02)

Supersedes decision 2 and the R1 restriction on reading the page's media element.

1. **Copyright and usage permissions are managed by the owner outside AFFILIO.** AFFILIO adds
   no approval workflow, documents or legal review. Sources stay `third_party` until someone
   reclassifies them, and R0A–R0C lineage and usage confirmation are unchanged.
2. **Direct acquisition in the operator's Chrome.** On a Douyin video page, the extension's
   panel reads the video element the operator is watching. Send to AFFILIO downloads that
   file in the extension and uploads it through the R0B import with platform, canonical URL,
   video id, creator and SHA-256. Download saves it with Chrome's downloads. Everything starts
   with a click. There is no crawling, no harvesting and no background work.
3. **Access challenges belong to the operator.** CAPTCHA, verification and logins are completed
   by the operator on the page. The panel detects them where it can (known challenge elements,
   or a refused file) and says so, and Retry continues. The extension does not solve challenges,
   does not send Douyin cookies, does not reproduce signed requests, does not reassemble
   segmented or encrypted streams (MSE `blob:` players) and does not alter files.
4. **Fallback.** When no whole file is available, the operator uses Douyin's own download or a
   file they hold, and imports it in AFFILIO (From Douyin, or the toolbar button).
5. **Permissions.**
   - Fixed: `activeTab`, `storage`, `downloads`; hosts `www.douyin.com` and Douyin's video CDNs
     (`*.douyinvod.com`, `*.zjcdn.com`, `*.douyincdn.com`); one content script on
     `www.douyin.com`.
   - Asked for at setup: AFFILIO's own address only (optional host permission).
   - The extension has a fixed ID (manifest `key`), so AFFILIO lists
     `chrome-extension://kdpklcfnaljiakddjnmkeijldjfadcib` in `CORS_ORIGINS`. Requests then
     pass the existing CSRF check with the operator's session cookie, sent by Chrome. The
     extension never reads, stores or sends credentials itself.

