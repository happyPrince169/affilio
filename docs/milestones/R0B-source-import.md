# R0B: Source import and library

Status: implemented locally on `reup-r0b` (from `reup-r0a1` `481f29b`); not deployed, not accepted.
Builds on ADR 0018. No acquisition, no editing, no publishing. NAS preparation:
`docs/deployment/reup-sources.md`.

## What the operator does

| Job | Actions |
|-----|---------|
| Import a batch | 1 (drop files or a folder) or 2 (Import videos, choose files) |
| Classify 50 new videos | 0 when "New videos are" is set before importing, else 1 ("Mark all 50 as") |
| Duplicates | 0 |
| Retry everything that can be retried | 1 |
| Find a video | type in Search (title, file name, creator, video id, link) |
| Technical configuration | 0 |

"New videos are" starts at "Not sure yet" on every page load. Nothing is read from file names or
platforms. A file that cannot be a video is listed with the reason and needs no action; failures
leave the list after 7 days.

## How it works

Browser → `POST reup/imports` → existing `PATCH /media/uploads/{id}/chunk` (SHA-256 per chunk,
resumable) → `POST …/complete` → `SourceImporter` in the media worker (the editor upload finalizer
with different folders and duplicate rule) → source + Studio ingest job. `media_uploads.purpose`
tells the two kinds apart; every ordinary upload route sees `final` only.

    <sources>/staging/<organization>/<token>.part
    <sources>/<workspace>/<YYYY>/<MM>/<import id>.<ext>      written once, never changed

Thumbnails and working copies are made by the existing workers. Until a working copy exists, the
preview plays the original.

| Route (`/api/v1/studio/reup`) | Who |
|-------------------------------|-----|
| `GET summary`, `imports`, `imports/{id}`, `sources`, `sources/{id}`, `platforms` | workspace access |
| `POST imports`, `imports/{id}/complete`, `retry`, `sources/classify`; `PATCH sources/{id}` | editor with workspace access |

An import can be continued only by its uploader or an admin. Bulk classification is all or nothing
per request (500), audited per source. "Mark all" covers what nobody has classified; it never
changes an answer already given.

## Corrections to R0A-1

- **Duplicate disclosure (6A).** A final is compared only with finals of the same scope
  (`dedupe_scope`: the library, or one client). A file identical to a client's final is an ordinary
  upload whose publishing is refused without naming anything. Remaining: that refusal tells the
  uploader the bytes are restricted somewhere.
- **Uploads released by a storage outage were never taken up again.** Fixed for both kinds.
- **Two processes creating the media roots at once** could fail one of them. Fixed.

## R0C designs (not implemented)

**Lineage correction (6B).** The statements meant different things. The *source record and file*
used by a final cannot be removed (foreign key without cascade). The *link* "this final uses this
source" is an editor's statement and can be corrected (`PUT finals/{id}/sources`), except links
recorded because the bytes are equal. The smallest mechanism is what exists plus a reason: one
screen showing the sources, the same route with a required `reason`, the before and after lists
and the reason in the audit record. The fingerprint already makes an old confirmation invalid and
two simultaneous corrections collide. A published final keeps its record: the correction is only
appended. No new table.

**Project-linked upload (6C).** An edit project lists its sources. "Upload finished video" inside
the project calls the existing `POST /media/uploads` with `source_asset_ids` taken by the *server*
from the project (the browser sends only `edit_project_id`), so the editor types nothing and cannot
leave one out. Corrections use the screen above. The ordinary Upload page stays as it is. Needs one
nullable column (`media_uploads.edit_project_id`).

## Remaining bypasses

1. A re-encoded edit uploaded on the ordinary page without its sources (R0C reduces this).
2. Editors can correct declared sources and classes; audited.
3. A final downloaded and posted by hand.
4. A replaced final file is matched when scanned; publishing already refuses changed files.
5. A client's source does not affect a shop video approved before it was registered.

## Rollback

`alembic downgrade 0031_reup_lineage` removes the import records (sources and files stay) and
marks finals that are only allowed by the scoped rule as duplicates. Back up first.
