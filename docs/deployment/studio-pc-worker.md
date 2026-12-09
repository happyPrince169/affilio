# Dedicated Studio worker on a PC

Status: prepared and tested locally. **Nothing is deployed and no NAS setting was changed.** Every
step marked **[NAS]** changes the NAS and needs the owner's approval first.

The NAS keeps the storage, PostgreSQL, the API and the queue. The PC claims jobs, copies the source
to its SSD, processes it and publishes the result. AFFILIO has no Redis; PostgreSQL is the queue.

## Compatibility audit (F0 worker before this change)

| Area | Found | Now |
|------|-------|-----|
| Queue, claim, fencing | usable from another host | unchanged |
| Two workers, one job | claims serialized by an advisory lock; results fenced | unchanged, tested |
| Leases, stale recovery | present, but on **each machine's own clock** | the database's clock |
| Restart after a crash | waited 15 min for the lease | immediate: the slot lock proves the old process is gone |
| Identity | host name, new in every container | stable machine id, slot, install id, admin approval |
| Dropped mount | looked like a missing file and used up attempts | file system type and marker checked; no attempt used |
| Originals | read-only by our code | also refused unless the mount is read-only |
| Processing | directly over the network | verified copy on local SSD |
| Publishing | rename onto a fixed name; a late worker could replace it | content-named, read back, then renamed |
| Long hashing | no heartbeat | heartbeat per 4 MiB |
| Database hiccup | lost the encode | tolerated for half the lease; nothing published without a confirmed lease |
| Database account | the owner's | restricted account, `worker-role.sql` |
| Measurements | queue wait, processing | plus transfer, publish, CPU, memory, disk |
| Empty `MEDIA_STUDIO_PATH=` | **bug: meant the current folder** | means off |

## Network and storage requirements

- Wired LAN, 1 Gb/s at least. A 4K 10-bit source is about 38 MB per second of footage. *Calculated:*
  at 100 MB/s a 10 s clip takes 4 s to fetch; at the 0.3 MB/s seen from the development machine's
  connection it would take 20 minutes. **Measure this first; it can dominate everything.**
- SSD scratch: 1.3 × the largest source per slot, plus `STUDIO_MIN_FREE_BYTES` (5 GB). Suggested 100 GB.
- Memory: 650 MB peak per slot was measured for 4K 50p; plan 1.5 GB per slot.
- Linux with kernel SMB or NFS, Docker or Python 3.12 with ffmpeg. Windows was not considered.
- Time synchronized (NTP). `--check` warns above 5 s; leases do not depend on it.
- The PC runs **the same image as the NAS**; migrate the NAS first, then start the worker.

## Database access (private)

PostgreSQL has no published port and must keep none on the LAN. Proposed: an SSH tunnel.

1. **[NAS]** Publish PostgreSQL on the NAS's loopback only: `127.0.0.1:5432:5432`. Never
   `0.0.0.0`, never a LAN address.
2. **[NAS]** A DSM user for the tunnel, key only, `AllowTcpForwarding local` for that user only, and
   in its `authorized_keys`:
   `restrict,port-forwarding,permitopen="127.0.0.1:5432" ssh-ed25519 …`
3. **[NAS]** As the database owner, after the migrations: run `worker-role.sql`, then
   `\password affilio_studio_worker`.
4. PC, a systemd service: `ssh -N -L 127.0.0.1:15432:127.0.0.1:5432 -o ExitOnForwardFailure=yes
   -o ServerAliveInterval=15 -o ServerAliveCountMax=3 studio-tunnel@NAS` with `Restart=always`.

If DSM does not allow limited forwarding, a WireGuard link with the database bound to that address is
the alternative. Do not open the port to the LAN as a shortcut.

## Media access

1. **[NAS]** A DSM user `studio-worker`: read-only on originals and proxies, read/write on the
   Studio folder only, nothing else; SMB 3 with signing and encryption required.
2. **[NAS]** Create the Studio folder and in it an empty `.affilio-studio-root`. Give the API the same
   folder as `MEDIA_STUDIO_PATH`.
3. PC: credentials in a root-owned file, mode 600. Then `/etc/fstab`:

```
//NAS/…/originals /mnt/affilio/originals cifs ro,vers=3.1.1,seal,credentials=/etc/affilio/smb,uid=1000,gid=1000,nosuid,nodev,noexec,_netdev,nofail 0 0
//NAS/…/proxies   /mnt/affilio/proxies   cifs ro,vers=3.1.1,seal,credentials=/etc/affilio/smb,uid=1000,gid=1000,nosuid,nodev,noexec,_netdev,nofail 0 0
//NAS/…/studio    /mnt/affilio/studio    cifs rw,vers=3.1.1,seal,credentials=/etc/affilio/smb,uid=1000,gid=1000,file_mode=0640,dir_mode=0750,nosuid,nodev,noexec,_netdev,nofail 0 0
```

Three barriers keep originals safe: the DSM account, the read-only mount (the worker refuses to start
otherwise), and code that opens them for reading only.

## Install (after approval)

1. Mounts and tunnel as above; `/srv/affilio-scratch`, owned by the worker's user, mode 700.
2. Copy `infrastructure/docker/studio-worker/` to the PC, `.env.example` to `.env` (mode 600).
3. `docker compose run --rm worker-1 python -m affilio.worker.studio --check` must print `ok`. Its
   list names each problem: `originals_mounted_writable`, `studio_marker_missing`, …
4. `docker compose up -d`. The machine appears under Studio → Rights, brand, baseline → Worker
   machines as `not_enabled`. An admin presses **Allow**.
5. Add one clip and watch it. Raise limits only after measuring.

| Setting | Meaning |
|---------|---------|
| `STUDIO_THREADS` | ffmpeg threads per job |
| `STUDIO_MAX_RUNNING_PER_HOST` | jobs at once on this PC; one slot (process) each |
| `STUDIO_MAX_RUNNING` | jobs at once everywhere; **set the same on every machine** |
| admin `max_running` (API) | lowers a machine's limit without touching it; 0 pauses |
| `WORKER_CPUS`, `WORKER_MEMORY` | container limits; `STUDIO_MAX_LOAD_PER_CPU` waits on a busy PC |

After a share was lost and remounted, restart the container: a bind mount can keep the old one.
Update: pause, wait until idle, pull the new image, start. Rollback: stop the container; queued jobs wait.

## Recovery

| Event | What happens |
|-------|--------------|
| Process or PC dies | On restart the slot's job is re-queued at once and continues after its last stage; the verified input is reused. If the PC stays off, another worker takes it after 15 min |
| Share drops | No new claims; the running job is re-queued without using an attempt |
| Tunnel or database drops | Encoding continues up to 7.5 min; publishing needs a confirmed lease |
| Copy damaged or cut off | Checksum mismatch; `.part`/`.tmp` is discarded and copied again |
| Publishing cut off | The final name never appears |
| PC name used twice | The second machine is refused while the first is alive |

## Edits (S1.1, ADR 0022)

Nothing below has been done on the NAS; each **[NAS]** step needs approval.

The PC renders edits and the server registers them. In addition to the above:

1. **[NAS]** A shared folder `AffilioStudio` (`/volume1/AffilioStudio`) with an empty
   `.affilio-studio-root` in it. DSM rights per share: the worker's account reads and writes
   `AffilioStudio` and only reads `ContentFactory`; nothing else. `MEDIA_STUDIO_PATH` of the API
   points at it (read-only is enough for the API; exporter and publisher need it readable too).
2. **[NAS]** Run the current `worker-role.sql` again after migration `0035` (it now grants
   reading edits and keeping the queue).
3. **[NAS]** An integration key for the worker:
   `python -m affilio.scripts.create_integration_key create --org <slug> --name "Studio PC" --scope studio:register`.
   It is shown once; put it in the PC's `.env` as `STUDIO_API_KEY` (mode 600).
4. PC: `STUDIO_API_URL` = AFFILIO's address as the PC reaches it on the LAN, and mount the
   Studio share read-write, the sources read-only.

The worker compose file does not mount the sources folder yet (`MEDIA_SOURCES_PATH`): edits read
Reup sources, so that read-only mount is added when the PC is set up for them.

Without `STUDIO_API_URL` and `STUDIO_API_KEY` the PC processes footage as before and leaves
edits alone. GPU encoding is still off: the recipe's profile is x264.

## GPU later

CPU only for now; nothing is detected or enabled. The seam is `video.working_copy_args`: one function
builds the command, and the frame count is checked whatever produced the file. Before enabling a GPU:
the frame-map tests must pass with it, and the card must decode **H.264 4:2:2 10-bit** (many do not).
The recipe key must change, so mixed copies can be told apart.

## Benchmark

```
export DATABASE_URL=…/something_bench            # a local throw-away database, migrated
export MEDIA_STUDIO_PATH=/tmp/x
B="python -m affilio.scripts.studio_benchmark ingest --copies 4 --threads 2"
$B --clips CLIPS --work /srv/w --workers 1,2 --output pc.jsonl --baseline baseline.jsonl          # CPU only
$B --clips CLIPS --work /srv/w --workers 1,2 --scratch /srv/affilio-scratch --output pc-scratch.jsonl --baseline baseline.jsonl
$B --originals /mnt/affilio/originals --clips /mnt/affilio/originals/290826/2 --studio TEST_FOLDER_ON_SHARE \
   --work /srv/w --workers 1,2 --scratch /srv/affilio-scratch --output pc-nas.jsonl --baseline baseline.jsonl
```

The first run compares processors, the second adds the SSD, the third the network. Use at least 20
clips and 10 minutes for planning, and watch the NAS (CPU, disk) and the website during the third.
It writes only to the folder given with `--studio`; a test folder on the share is a NAS change **[NAS]**.

Baseline (2026-12-01, i5-6440HQ, 4 CPUs, two real 4K 50p 10-bit clips, 2 copies each, local SSD only):

| Workers × threads | In place | With scratch | Ratio |
|---|---|---|---|
| 1 × 2 | 791 s of footage/h | 739 | 0.93 |
| 2 × 2 | 1,239 | 1,176 | 0.95 |

Per 6 s clip: 61 CPU seconds, 645 MB peak memory, 204 MB read, 207 MB written to SSD, 1.4 s fetch (disk
to disk), 0.04 s publish. Scratch costs 5–7 % here because the disk is local either way; it exists for
safety and for slow links. The baseline file is kept as `docs/deployment/studio-baseline.jsonl`.

## Remaining risks

1. **No PC, real share, tunnel or DSM account was tested.** Drops were simulated. Renaming over SMB,
   read-back through the server's own cache and hanging mounts need a test on the real share.
2. A compromised PC could change `media_file_variants` rows (the account must write them) and so point
   a file entry at another file inside the media folders; it cannot read users, credentials or Pages,
   approve posts, or change ownership. Closing this needs a server-side result step.
3. The same account can read every workspace's media rows: the PC must be trusted with client footage,
   and its SSD encrypted. Scratch is removed after each job; a failed disk is not.
4. A crash between publishing and recording leaves one unreferenced copy on the share. Nothing deletes
   it automatically.
5. `STUDIO_MAX_RUNNING` is each worker's own setting; different values make the total unclear.
6. A mount that hangs (not fails) blocks the process until the kernel gives up; its lease runs out
   and another worker continues.
7. Reading over the network competes with the website and publishing on the NAS; not measured.
8. Open from before: the older media scan's memory, finals not separated by workspace, 11 TB of storage.
