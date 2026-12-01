# R0A-1: Reup foundation

Status: implemented locally on `reup-r0a1` (from `studio-f0` `34d7373`); not deployed, not accepted.
Decisions: ADR 0018. No UI, import route, project or Douyin code (R0B, R0C, R1).

## API (`/api/v1/studio/reup`)

| Route | Who | What |
|-------|-----|------|
| `GET sources/{id}` | workspace access | one source |
| `PATCH sources/{id}` | editor | classify; audited |
| `GET finals/{id}` | workspace access | lineage, fingerprint, confirmation, what blocks it |
| `PUT finals/{id}/sources` | editor | confirm or correct the sources (needs the fingerprint seen) |
| `POST finals/{id}/confirmation` | editor | the statement, for the fingerprint seen |

`POST /media/uploads` takes an optional `source_asset_ids`; without it nothing changes.
`reup.register_source` is a service function for R0B's import; no route calls it yet.

## Where it is enforced

| Point | Covers |
|-------|--------|
| `exports.enqueue_export` | manual, publisher, autopilot and command-line exports |
| `ExportGenerator._execute` | an export queued before the sources changed |
| `publishing._blocked_reason`, `assert_publishable_target` | approve, schedule, scheduled and manual release, start, retry, revalidate, dispatch |
| `publishing.start`, `prepare` | assisted posting; also approved, present and visible (new) |
| `engine._step_validate` | before an upload session is opened |
| `engine._step_finalize` | under a row lock, before the publish request is recorded as sent |
| `planner._plan` | autopilot leaves the video out and names the reason |
| `library_visible` | library, statistics, streams, products, production, reports, autopilot list |

## Remaining bypasses

1. An edit uploaded without naming its sources (no lineage, no question).
2. An editor can reclassify or remove a declared source; both are audited.
3. A final downloaded and posted by hand.
4. A replaced final file is matched when it is scanned, not before; publishing already refuses a file
   that differs from its record.
5. Equal bytes are recognised by size and sampled content; any re-encode is not.
6. A client's source does not affect a shop video that was approved before it was registered.
7. Uploading a file identical to a client's final answers "duplicate" and names its id, as for any
   final; the id opens nothing.

## Rollback

Until a source folder is configured and a source registered, older code runs on this schema. After
that: back up, `alembic downgrade 0030_studio_workers` (finals with lineage return to review,
source records are removed, files stay), then the older image. Client finals keep their workspace.
Publications already approved stay approved: cancel those of finals with lineage, because older
code does not check a final again in assisted posting.
