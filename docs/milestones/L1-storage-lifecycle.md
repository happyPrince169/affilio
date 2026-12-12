# L1: Storage lifecycle, so the NAS does not fill with originals

- **Status:** step 1 implemented and verified locally (2026-12-12), not deployed; steps 2 to 5
  not started. ADR 0025 accepted 2026-12-12
- **Decision:** ADR 0025. Builds on R3.1 (capacity) and ADR 0005 (read-only roots)

## Scope

In this order; each step is useful without the next.

1. **Measure.** Free bytes of each root's volume and bytes added per day, per root; intake per
   shoot day. A card under Settings shows free space, the last 30 days' intake and the runway
   in months. No action is taken on it yet.
2. **Propose.** A report of candidates by the classes and windows of ADR 0025 decision 4:
   file, class, reason, size, date it became a candidate; total bytes. Exported as a list of
   root-relative paths the operator feeds to the upload tool, or removes. Read-only.
3. **Record and remove.** The operator confirms a list, or files of it, as one of two outcomes
   (ADR 0025 decision 3): **archived**, with a location label and the statement that the cloud
   copy was verified, or **deleted for good**, with none. Archived is offered first; deleted
   asks again, naming count and bytes and saying that nothing was uploaded. The worker then
   moves each confirmed original into AFFILIO's holding folder on the same share, after
   checking that it is still the file on record, and removes it from there after 30 days
   (ADR 0025 decision 2). Until then a person can put it back. The file's record becomes
   archived or deleted; a file gone without confirmation stays missing and is flagged.
   Proxies, finals and sources are still only proposed.
4. **Guard.** Runway under 3 months warns; under 1 month Studio enrols no new footage and
   upload sessions are refused, with a message that says why.
5. **Clean what can be remade.** Studio working copies, replaced renders and exports past
   their window, listed first, removed only after a confirmation that names count and bytes.
   Only under the roots AFFILIO already writes.

## Not in scope

- Any write, rename or delete under proxies, finals or sources. Under originals: anything but
  the removal of confirmed files in step 3 (ADR 0025 decision 2).
- Uploading to the cloud, cloud credentials, restore from the cloud.
- Rules for client footage (ADR 0025 decision 6).
- The media scan loading a whole root into memory (R3.1 limit); it needs its own change.

## Before step 3 is used on production

Done by the operator, outside the code:

- Provider and DSM tool chosen; shown on one test folder that removing the NAS file leaves the
  cloud object, and that one file restores with the same checksum.
- Shown on a test folder whether a file removed by the worker reaches the share's recycle bin
  (expected: no, hence the holding folder), and that the scan skips the holding folder.
- The originals share mounted writable in the worker only, and the server setting that allows
  removal turned on: a deployment the operator approves and runs.
- CLAUDE.md 6b and ADR 0005 amended to say what decision 2 says.
- Cost of a month's storage and of one restore known.

## Acceptance criteria

| Criterion | How it will be shown |
|---|---|
| Runway is computed from recorded intake and is absent, not zero, when there is no intake | service tests |
| Each class becomes a candidate exactly at its window, and never a final or a file in use by an unpublished project | service tests per class |
| The report and export never open a file | test with unreadable roots |
| A confirmed file becomes archived or deleted, as recorded, on the next scan; an unconfirmed one missing | scan tests |
| Deleted is never recorded without its own confirmation; a final or footage of an unpublished project is refused for both | API tests |
| The guard refuses enrolment and uploads under the limit and lifts when space returns | API tests |
| The worker moves only confirmed originals whose size, time and fingerprint match the record, into the holding folder, and removes from it only after the holding time; with the setting off, or the root read-only, nothing is touched | tests with a writable and a read-only root |
| A held file can be put back and is then present again; every removal is audited | tests |
| Cleanup removes only regenerable files under writable roots, only after confirmation, and is audited | tests; `RootBinding.resolve()` on every path |
| Migration has a working downgrade; models and migration agree | `tests/test_migrations.py` |

## Risks

- A candidate rule that is wrong proposes footage still needed. The operator reviews every
  list, and the windows are long to start with.
- One cloud copy after the recycle bin empties (ADR 0025 decision 3).
- The windows are guesses until step 1 has run for three months.

## Step 1 as built (2026-12-12)

- `media_storage_samples` (migration `0039_media_storage_samples`): size and free space of
  each root's volume, one row per root and day, written by the worker's hourly maintenance
  from a `statvfs`. No file is opened.
- `GET /api/v1/media/storage`: per volume the size, free space, measured growth, tracked
  intake and runway with its basis (`measured` or `tracked`); per root the files and bytes
  AFFILIO has; the days originals were indexed in the last 90 days. Bytes and counts only.
- Settings → Storage shows it. Runway under 3 months and under 1 month is coloured; nothing
  is refused (that is step 4).
- Roots are taken as one volume when they share a device, or have the same size and free
  space within 64 MiB (Synology shared folders are btrfs subvolumes with a device each).

| Criterion (step 1) | Evidence |
|---|---|
| Runway from recorded intake; absent, not zero, without intake | `test_media_storage.py::test_no_intake_and_no_history_gives_no_runway`, `::test_tracked_intake_gives_the_runway_until_there_is_history` |
| Old and missing files are not intake | `::test_old_and_missing_files_are_not_intake` |
| Measured growth replaces the estimate after a week; freed space states no runway | `::test_measured_growth_replaces_tracked_intake_after_a_week`, `::test_a_short_history_and_freed_space_state_no_measured_runway` |
| One sample per root and day; an unreachable root is not sampled | `::test_samples_are_one_per_root_and_day`, `::test_an_unreachable_root_is_not_sampled` |
| No path in the answer; a session is needed | `::test_the_endpoint_reports_sizes_and_no_path`, `::test_the_endpoint_needs_a_session` |
| Migration and models agree, downgrade works | `tests/test_migrations.py` |
| The card states measured or estimated, and never months for a volume that is not filling | `storage-card.test.tsx` |

Limits of step 1:

- Intake days are the days AFFILIO indexed the files (UTC), not the shoot days.
- Tracked intake knows only `media_file_variants`: Studio working copies and anything written
  by other software are seen by the measured growth alone, so the first week underestimates.
- The volume grouping was tested with synthetic readings, not on the NAS.
- A root the API container does not mount is reported as not measured.
