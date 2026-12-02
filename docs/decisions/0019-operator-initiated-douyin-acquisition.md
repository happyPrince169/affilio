# ADR 0019: Operator-initiated Douyin acquisition

Status: accepted for R1 (local, not deployed). Date: 2026-12-02.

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
