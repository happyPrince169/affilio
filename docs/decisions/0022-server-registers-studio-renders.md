# ADR 0022: The server registers what a Studio worker renders

Status: accepted (product owner, 2026-12-09). Implemented locally in S1.1; nothing deployed.

## Context

S1.1 renders an edit and makes the result a final awaiting review. On the NAS the worker can do
both. A worker on another machine (the PC, ADR 0017's dedicated worker) has a database account
that may record measurements and nothing else (`worker-role.sql`): giving it the right to create
finals and lineage would let a compromised PC put anything into the library.

Two ways for the PC to return a render were compared: upload the bytes through the API, or write
them to a folder the PC may write and let it create the rows.

## Decisions

1. **Bytes by file share, the record by the server.** The worker writes the checked render into
   the Studio folder (temp file, checksum, rename, a name made of its content), then asks the
   server to register it: `POST /api/v1/studio/edits/{id}/render` with the path, the SHA-256,
   its worker id and attempt.
2. **The server believes the file, not the caller.** It accepts only the one path this edit's
   content gives, reads and hashes the file itself, probes it and checks it against the edit's
   profile and plan, and only then creates the final, its lineage and ends the edit. The call
   is fenced like every worker write (edit running, same worker, same attempt) and repeatable.
3. **A key that can do only this.** Integration keys (ADR 0013) gain the scope
   `studio:register`; a key reaches this one route and its own identity, nothing else. The key
   lives in the worker's environment (`STUDIO_API_KEY`), never in the repository.
4. **The worker's database account stays narrow.** It may read edits, recipes and tracks, keep
   an edit's place in the queue and append runs. It cannot create or change a final, lineage,
   `final_asset_id` or `cancel_requested`.
5. **The NAS's own worker registers directly**, through the same function.
6. **The Studio folder is a shared folder of its own: `/volume1/AffilioStudio`.** Rights are
   then set per share in DSM: the worker's account reads and writes `AffilioStudio` and only
   reads `ContentFactory` (sources). No sub-folder ACL is needed, and the folder has its own
   recycle-bin and snapshot settings. Nothing requires the Studio folder to be on the same
   share as anything else: a render is written and renamed inside the Studio folder only.

## Consequences

- A worker elsewhere needs: the two shares mounted (sources read-only, Studio read-write), the
  database tunnel with the restricted account, AFFILIO's address and a `studio:register` key.
- The API container needs the Studio folder mounted read-only at least; exporter and publisher
  need it readable before a Studio final can be exported or published.
- A compromised worker can still hand in a video of its own making for an edit it was given.
  It lands as a final awaiting review, with that edit's lineage: a person looks before anything
  is published. It cannot approve, publish, relabel or touch other videos.
- Queue access still goes through the database. A worker that needs no database at all (claims
  and heartbeats through the API) would be a further step, not taken here.
