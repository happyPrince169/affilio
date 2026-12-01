# Reup sources on the NAS (preparation only)

Nothing here has been run. The compose file has not been changed. Every step needs the owner's
approval; the path is a proposal and was not checked on the NAS.

Proposed: `/volume1/ContentFactory/affilio/sources`, holding `staging/` and one folder per
workspace id (AFFILIO creates those). `staging/` must be on the same volume and share as the rest,
because files are placed by an atomic rename.

## Conventions to follow (read from `infrastructure/docker/synology`)

Host paths come from `.env` (`AFFILIO_*_HOST_PATH`). The uploads root is the model: the API sees it
read-only with `staging/` writable on top, the worker sees it writable, everyone else read-only.

| Process | Sources root | `staging/` | Setting |
|---------|--------------|------------|---------|
| api | read-only | read-write | `MEDIA_SOURCES_PATH=/data/sources` |
| worker | read-write | (inside) | same, and `MEDIA_SOURCES_WRITABLE=true` |
| studio worker on the NAS | read-only | none needed | same |
| PC worker | read-only (its own account) | no access | `MEDIA_SOURCES_PATH` on that machine |
| exporter, publisher, web | not mounted | not mounted | unset |

## Check before approving

1. The real convention: `/volume1/ContentFactory/fashion/AFFILIO_UPLOADS` is in use today and the
   proposed folder is elsewhere. Does `/volume1/ContentFactory/affilio` exist, and which ACL would
   it inherit?
2. No other service (proxy worker, Synology Photos, indexing, sync) watches the folder.
3. Free space, recycle bin and snapshot settings of the share. Sources are never removed by
   AFFILIO.
4. The user and group of the containers can write it; the PC worker account cannot.

## Steps (each needs approval)

1. Back up the database; note the running image.
2. Create the folder and `staging/` with the owner and mode of the uploads root.
3. Compose and `.env`: `AFFILIO_SOURCES_HOST_PATH`, the mounts and settings above.
4. Deploy; migrations 0028–0032 run on API start. Studio (F0, R0A-1) is in the same deployment.
5. Verify: `touch` in the root fails from api, works in `staging/`; import one small video; play
   it; import it again ("already here").

Off again: remove `MEDIA_SOURCES_PATH`; importing says it is not set up, files stay.
