# R0C: Reup projects, project uploads, lineage correction, confirmation, dashboard

Status: implemented locally on `reup-r0c` (from `reup-r0b` `5fd97db`); not deployed, not accepted.
Builds on ADR 0018 (amended below) and R0B. No new media engine, queue or worker.

## What the operator does

| Job | Actions |
|-----|---------|
| Create a project from videos | select them, then **New project** (1 action after selecting; name made up, editable) |
| Add videos to a project | select, **Add to project** → choose (1 choice) |
| Upload a finished video | **Upload finished video**, choose file, **Upload** (3; categories asked only the first time or when there is more than one; sources are ticked already) |
| Correct its sources | only when wrong: **Sources**, untick/tick, a reason only when removing, **Save** |
| Confirm usage | once per video and lineage: **Confirm usage** (or the dialog that opens by itself when approving, scheduling or exporting) → **I confirm**; the refused action then runs by itself |
| See what needs someone | **Overview** tab |

## How it works

- A Reup project is a Studio project of kind `reup`; Studio's own project list no longer shows them.
- `studio_project_sources` is the project's working list. `studio_project_uploads` links a final
  upload to its project.
- `POST /studio/reup/projects/{id}/finals` creates an **ordinary** editor upload
  (`media.uploads.create_upload`) whose `source_asset_ids` are the project's sources at that
  moment, or exactly the ones the editor left ticked (validated: same workspace, at least one).
  Bytes and completion use the ordinary upload routes; the finalizer records the lineage in the
  final's transaction, as in R0A-1. Later project changes never reach a started upload.
- Ordinary uploads are unchanged.
- Lineage correction uses `PUT /studio/reup/finals/{id}/sources`. Removing a declared source
  needs a reason (3–500 characters). The rule lives in `media.usage.set_sources`, so every
  caller obeys it. The reason is recorded in the `reup.lineage_changed` audit event.
  Equal-byte matches are never removed. The fingerprint makes earlier confirmations invalid.
- Confirmation: unchanged backend (one per final and lineage fingerprint, append-only). The web
  app answers every `usage_confirmation_required` refusal with one dialog and retries the refused
  action after confirming (`MutationCache` in `app-providers.tsx`).

| Route (`/api/v1/studio/reup`) | Who |
|-------------------------------|-----|
| `GET dashboard`, `projects`, `projects/{id}` | workspace access |
| `POST projects`, `projects/{id}/sources`, `projects/{id}/finals`; `PATCH projects/{id}` | editor with workspace access |

Project statuses used: active ("In progress"), completed ("Done"), archived (refuses changes and
uploads; can be reopened).

## Dashboard

Sources ready (and a shortcut to unclassified ones), active projects, finals made of the
workspace's sources that need a confirmation or a correction (the newest 200 finals are
checked, 20 listed), and failures: imports (with retry when it can help), source previews and
project uploads of the last 7 days. A client's finals are not listed: they are not publishable in
R0 and need nobody.

## Remaining bypasses and risks

1. An edit uploaded on the ordinary Upload page without sources (no lineage, no question).
2. Editors can correct declared sources and classes; audited with a reason for removals.
3. A final downloaded and posted by hand.
4. A replaced final file is matched when scanned; publishing already refuses changed files.
5. A client's source does not affect a shop video approved before it was registered.
6. A project's source list is a convenience: an editor can untick sources that were used.
   Equal-byte matches are still recorded, re-encodes are not.
7. Autopilot does not ask: it skips an unconfirmed video and the dashboard lists it.

## Rollback

`alembic downgrade 0032_source_imports` drops the project kind and the two link tables. Reup
projects then appear as Studio projects. Uploads, finals, lineage, confirmations and files stay.
