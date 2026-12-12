# ADR 0025: Originals leave the NAS for a cloud archive by the operator's hand; AFFILIO proposes and records

Status: accepted (product owner, 2026-12-12). Decision 7's measurement is implemented
locally (L1 step 1, branch `l1-storage-measure`); not deployed. Nothing else is implemented:
in particular the originals root is still read-only everywhere (decision 2).
Milestone: `docs/milestones/L1-storage-lifecycle.md`. Builds on ADR 0005 (read-only roots) and
`docs/milestones/R3.1-capacity.md`.

## Context

R3.1 found that originals are the first limit of the system, before processing: the NAS had
about 11 TB free, Studio deletes nothing, and camera originals are about 1 TB for 180 videos
(calculated from 15 clips of 10 s a video at 305 Mb/s, a guess until real numbers exist).
Nothing in AFFILIO says how long anything is kept. Maintenance removes expired sessions, OAuth
attempts and abandoned upload staging, and nothing else.

What the owner said (2026-12-12):

- The archive is in the cloud.
- The workflow is not settled; about three shoots a month; time from shoot to publication is
  not known yet.
- There are no clients. Obligations about client footage are decided when there is one.

Rules that already hold and are not reopened: originals, proxies, finals and Reup sources are
read-only to every AFFILIO process (ADR 0005, CLAUDE.md 6b); every delete asks the operator
again first.

## Decisions

1. **The archive is cloud object storage, written by a DSM tool, not by AFFILIO.** The operator
   uploads with the NAS's own software. AFFILIO holds no cloud credential, gains no dependency
   and no outbound path to storage. Provider and tool are open (see Open questions).
2. **AFFILIO removes an original only on the operator's confirmed list, and does nothing else
   under that root** (owner, 2026-12-12: AFFILIO is allowed write access to the originals
   folder). This amends ADR 0005 and CLAUDE.md 6b for the originals root, when step 3 of L1
   ships; until then the root stays read-only and the old rule holds. The permission is
   narrow:
   - Only the worker gets the originals root writable, and only when the server setting that
     allows removal is on (off by default; the same cap as ADR 0015). The API, publisher and
     exporter keep it read-only.
   - The only operations are: move a confirmed file into AFFILIO's own holding folder on the
     same share, and remove a file from that folder when its holding time is over. No file is
     created, written, truncated or renamed in place; nothing is "cleaned up".
   - Before a file is moved, its size, modification time and fingerprint must equal the
     record's; otherwise it is refused and reported. Every path goes through
     `RootBinding.resolve()`; symbolic links are refused.
   - Each removal is audited: who confirmed, which list, which outcome, when.
   - The holding folder exists because a file removed from inside a container does not pass
     through the share's recycle bin (to be confirmed on the NAS). It keeps a removed file 30
     days, during which it can be put back; only then is the space freed.

   Proxies, finals and Reup sources stay read-only to every process: AFFILIO proposes, the
   operator removes.
3. **A candidate leaves the NAS in one of two ways, chosen by the operator per list or per
   file: archived, or deleted for good** (owner, 2026-12-12).
   - *Archived*: removed from the NAS only after its cloud copy is verified, which means the
     object exists and its size and checksum equal the NAS file's. After the recycle bin's 30
     days the cloud copy is the only one; that is accepted, with the provider's durability as
     the argument.
   - *Deleted for good*: no copy is made anywhere. Archive is the choice offered first;
     deleting needs its own confirmation that names the number of files and their bytes and
     says that nothing is uploaded. The share's recycle bin keeps the file 30 days; after that
     it cannot be brought back. This is the main risk of this ADR.

   In both cases AFFILIO removes the original from the NAS as decision 2 describes, after
   the operator's confirmation. For an archived file the operator states that the cloud copy
   was verified: AFFILIO holds no cloud credential and cannot check it. A final, and footage
   of a project not yet published, is never a candidate for either.
4. **Retention is by class of data, in settings, not in code.** Defaults:

   | Class | Kept on the NAS | Then | Who |
   |---|---|---|---|
   | Original used in a published final | 90 days after publication | archive | operator |
   | Original used in nothing | 180 days after the shoot | archive | operator |
   | Proxy | 12 months after its original left | remove | operator |
   | Final (uploaded or Studio) | no limit | reviewed yearly | n/a |
   | Reup source | 30 days after its localized final is approved; 90 days unused | remove | operator |
   | Studio working copy | 30 days after its project closes | remove (regenerable) | AFFILIO, confirmed |
   | Render replaced by Rework | newest two kept; older after 14 days | remove | AFFILIO, confirmed |
   | Publish-ready export | 30 days after a successful publication | remove (regenerable) | AFFILIO, confirmed |
   | Thumbnail | no limit | n/a | n/a |
   | Upload staging | 48 hours (exists) | removed | AFFILIO |
   | Database dump | 14 daily, 8 weekly, 12 monthly | remove | backup script |

   The 90 and 180 days are starting values chosen without measurements. They are reviewed
   after three months of recorded intake (decision 7).
5. **Archived and deleted are states, not losses of the record.** Today a file that disappears
   gets `missing_since`. A file the operator archived is recorded as archived, with when, by
   whom and a label for where (a bucket and prefix name, never a credential or a URL with a
   secret). A file deleted for good is recorded as deleted, with when and by whom, and no
   location. In both cases its rows, lineage and thumbnail stay, so a final still shows what it
   was made from; only an archived file can be restored. A file that vanished without being on
   a confirmed list stays "missing" and is shown as a fault. A deleted file's proxy has no use
   and is proposed for removal with it, not twelve months later.
6. **Client footage has no rule yet.** When the first client exists, retention and destruction
   for their footage are decided then, before their footage is archived or removed.
7. **Free space is measured as runway.** Runway = free bytes of a volume / bytes it takes in
   30 days. The rate is the measured growth of the used space (a daily sample of each root's
   volume, so it counts whatever fills the volume, AFFILIO's or not) once a week of samples
   exists, and until then the bytes AFFILIO indexed in the last 30 days. Under 3 months:
   warning, archive early. Under 1 month: Studio takes no new footage and uploads are refused
   until space is freed. Intake per day is recorded so the windows in decision 4 can be set
   from numbers.
8. **Archived originals are kept in the cloud at least 24 months.** Destroying an archived
   original is a separate, confirmed act by the owner, never scheduled; it moves the record
   from archived to deleted.

## Consequences

- Originals on the NAS stop growing without bound: about intake x (shoot-to-publication time +
  window). At the R3.1 guess of 1 TB a month and one month to publication, about 4 TB.
- Re-editing from an archived original needs a restore first; cold tiers can take hours and
  charge for retrieval. Proxies stay 12 months so footage can still be viewed and chosen.
- One copy after 30 days for an archived file, none for a deleted one. An owner who wants two
  copies pays for a second destination; the procedure does not change.
- Deleting instead of archiving costs nothing to store and cannot be undone after the recycle
  bin empties. Which footage is worth neither keeping nor archiving is the operator's call,
  list by list.
- Uploading about 1 TB a month needs the uplink for it; not measured.
- AFFILIO gains a report, a state, a measurement and a confirmed cleanup of regenerable files.
  No new service.

## Open questions

- Provider, storage tier, and the DSM tool. The tool must keep cloud objects when the NAS file
  is removed (an upload-only sync or an archive task, not a mirror). To be confirmed on the
  NAS's DSM version before anything is removed.
- Monthly cost of storage and of one restore; uplink speed.
- Encryption before upload and where its key is kept (not in the database backups).
- Whether the cloud copy is also the off-NAS backup of finals, which today have none recorded.

## Alternatives considered

- **AFFILIO uploads and deletes itself.** Fewer steps for the operator; needs a cloud
  credential in the application and write access to roots that are read-only by mount.
  Uploading stays rejected. Removing was first rejected too, then allowed by the owner for
  originals on a confirmed list (decision 2); automatic removal, without a person's
  confirmation, stays rejected.
- **External drives.** Cheapest; the owner chose the cloud.
- **More disks only.** Postpones the question and leaves originals without an off-site copy.
