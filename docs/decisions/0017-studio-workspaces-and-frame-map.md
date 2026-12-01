# ADR 0017: Studio workspaces, working copies and the frame map

Status: accepted for F0 (not deployed). Date: 2026-12-01.

## Context

AFFILIO Studio turns raw footage, of the shop and of production clients, into a searchable shot
library. Until now every library query was scoped by organization only, and all footage sits in
one read-only originals root. The external proxy worker makes 10-bit HEVC proxies that browsers
cannot play. Shots need boundaries that stay exact when a later step goes back to the original.

## Decisions

1. **A workspace is a scope inside the organization**, not a second tenant. `workspaces` and
   `workspace_members` belong to `identity`, so `media` can refer to them. Owners and admins
   enter every workspace; others enter internal ones, and client ones when granted. What a person
   may not enter answers "not found".
2. **Ownership is a column of the media asset** (`media_assets.workspace_id`), set once and never
   moved. A workspace may own a folder of the originals root; a file there belongs to it from its
   first row. Client footage is hidden from the ordinary library at `media.service` (list, stats,
   `get_asset`), which every other module already goes through. So it cannot be linked, filmed
   against or published.
3. **Reuse across workspaces needs recorded rights**, checked when requested and again on every
   read. Revoking or expiry takes effect at once. Lent assets can be viewed, never changed.
4. **`studio_assets` extends `media_assets` one to one.** Files stay `media_file_variants`, with
   one new kind `working`, so there is one registry of files.
5. **One working copy** (`studio-wc-v1`: H.264, full frame, long edge ≤ 1920, CFR, AAC 48 kHz, key
   frame each second, no B-frames) serves preview, shot detection and slate reading. It is not a
   master: cutting and reframing go back to the original.
6. **The frame map is the source of truth.** Integer packet timestamps and Fractions;
   `k = round_half_up((pts − pts0) · tb · rate)`. CFR sources map frame to frame. A copy whose
   frame count differs from the map is refused. Shots and takes are stored in working frames,
   end-exclusive, with source frames beside them.
7. **The queue follows the export queue**: PostgreSQL, SKIP LOCKED, heartbeat, fenced writes. One
   job per asset; stages are committed one by one and resume.
8. **Slates** carry `AFS1:<shoot>:<look or ->`. A slate counts only inside the clip's own
   workspace and project. SKUs come from the look, never from the picture.
9. **New dependency `zxing-cpp`** (Apache 2.0): reads and draws QR codes, needs nothing else.

## Consequences

- With `MEDIA_STUDIO_PATH` unset nothing new is written and older code can read every row.
- Finals are still scoped by organization only: client deliveries must not be uploaded as finals
  until that is designed.
- Working copies cost about 1–4 % of the original size (measured in the milestone document).
