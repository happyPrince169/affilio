# ADR 0025: Originals leave the NAS for a cloud archive by the operator's hand; AFFILIO proposes and records

Status: accepted (product owner, 2026-12-12). Decision 7's measurement is implemented
locally (L1 step 1, branch `l1-storage-measure`); not deployed. Nothing else is implemented.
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
2. **AFFILIO never removes an original, proxy, final or source.** It lists candidates; the
   operator archives and removes them on the NAS. This is the existing rule, restated because
   this ADR is where one would be tempted to relax it.
3. **A file leaves the NAS only after its cloud copy is verified.** Verified means: the object
   exists and its size and checksum equal the NAS file's. The share's recycle bin keeps the
   removed file 30 days more, so for a month there are two copies. After that the cloud copy is
   the only one; that is accepted, with the provider's durability as the argument, and is the
   main risk of this ADR.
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
5. **An archived file is a state, not a loss.** Today a file that disappears gets
   `missing_since`. A file the operator archived is recorded as archived, with when, by whom
   and a label for where (a bucket and prefix name, never a credential or a URL with a
   secret). Its rows, lineage, thumbnails and finals stay. A file that vanished without being
   on a confirmed list stays "missing" and is shown as a fault.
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
   original is a separate, confirmed act by the owner, never scheduled.

## Consequences

- Originals on the NAS stop growing without bound: about intake x (shoot-to-publication time +
  window). At the R3.1 guess of 1 TB a month and one month to publication, about 4 TB.
- Re-editing from an archived original needs a restore first; cold tiers can take hours and
  charge for retrieval. Proxies stay 12 months so footage can still be viewed and chosen.
- One copy after 30 days. An owner who wants two pays for a second destination; the procedure
  does not change.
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

- **AFFILIO uploads and deletes itself.** Fewer steps for the operator; needs write access to
  roots that are read-only by mount, a cloud credential in the application, and automatic
  deletion of the one thing that cannot be remade. Rejected.
- **External drives.** Cheapest; the owner chose the cloud.
- **More disks only.** Postpones the question and leaves originals without an off-site copy.
