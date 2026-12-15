# ADR 0021: Automatic Vietnamese localization of Reup sources

Status: accepted as a design (2026-12-07). Nothing is implemented or deployed. Builds on ADR 0018,
0019 and 0020; implemented by S1.1 and S1.2. Decisions 3 and 4 are changed by ADR 0023
(2026-12-10: voice-over by default, captions blurred); the text below is as it was written.

## Context

Until now a Reup source waited for an editor to make a final elsewhere and upload it. The owner
wants the default to be automatic: a Douyin video sent by the extension becomes a Vietnamese
version waiting for review, with nobody pressing Edit, choosing a recipe or an AI provider.

## Decisions (product owner, 2026-12-07)

1. **Vietnamese AI dubbing is the default localization.** Vietnamese subtitles on the original
   sound are the fallback when a voice cannot be made or does not pass the checks, not a failure.
2. **It starts by itself when an import completes**, for every eligible source: a video with a
   platform, registered, verified and not a duplicate. Sources registered as `third_party` and
   not yet reclassified are eligible, and their audio and sampled frames may be sent to the
   configured cloud providers. Client workspaces are not eligible (ADR 0018: not publishable).
3. **First version: when a source has speech, its original sound is muted entirely** and
   replaced by the Vietnamese voice. No voice is laid over the original, no speech is separated
   from music, and no music is added. Separation is a later decision (S1.3).
4. **Chinese text in the picture is detected and reported, never covered.** ADR 0020 decision 3
   stands. The reviewer sees the note with the video.
5. **A switch per organization, capped by the server**, as ADR 0015: off by default; runs only
   when `STUDIO_AUTO_LOCALIZATION_ENABLED` and the organization's switch are both on. Turning it
   on does not process sources already in the library; that is a separate, explicit action.
6. **Spending is bounded before it happens**: a limit per video, a limit per day per
   organization, a limit of jobs at once. At a limit jobs wait and Today says so. Nothing moves
   to a more expensive provider by itself.
7. **Localization is not approval.** The result is a final in `pending_review` with its lineage
   recorded by Studio. Usage confirmation, approval, scheduling, export and publishing are
   unchanged. No product link is attached or replaced.
8. **The script never adds facts.** No specification, price, discount, guarantee, medical or
   performance claim that is not in the source; prices and currencies are not converted. A video
   without usable speech is not narrated in the first version: it is reframed and sent to
   "needs attention".
9. **Vietnamese subtitles are on by default together with the voice**, because many viewers
   watch without sound. The policy can turn them off.

Decisions 4 (Chinese text is a note on the result, never a reason to hold it back), 8 (no
narration for videos without speech) and 9 were proposed in the design and confirmed by the
owner on 2026-12-09.

## How (design)

- **Trigger: one row in the import's own transaction.** `SourceImporter._register`
  (`studio/imports.py`) already registers the source, enqueues its ingest job and marks the
  upload completed in one commit, in the worker, after the bytes were verified. The localization
  request is inserted there, unique on (source, policy version). A duplicate import never
  reaches that line. No event bus, outbox service or extension involvement.
- **One queue more, same mechanics**: PostgreSQL lease, fencing, heartbeat, bounded retries and
  resumable stages, as the ingest and export jobs.
- **Every paid result is an artifact** named by the hash of its inputs, parameters, provider and
  model. A stage looks for its artifact before it calls anyone. Each call is recorded before it
  is made and settled after, so a crash in between is visible as "possibly charged".
- **Providers are adapters behind interfaces with mocks** (speech recognition, script, speech
  synthesis), chosen in `Settings`; keys are `SecretStr`. Tests never call a provider.
- **The render is an ordinary S1.1 edit** with an immutable recipe and tracks. Voice needs
  recipe schema version 2 (a voice track, original sound keep or mute).

## Consequences

- Importing can cost money while the switch is on. The limits in decision 6 are part of the
  feature, not an option.
- Material of unknown provenance leaves AFFILIO for cloud providers automatically. The owner
  accepted this; provider retention terms are checked before a provider is enabled.
- Videos with Chinese captions burned in will show them under or beside the Vietnamese ones
  until the owner decides otherwise.
- A synthetic voice may require the platform's AI-content label. The final records that its
  voice is synthetic; applying a label when publishing is a publishing decision, not made here.
- One Vietnamese voice per video; several speakers are not told apart in the first version.

## Amended 2026-12-15: a spoken line may leave its place before asking for fewer words

Seen on production: two videos got subtitles only because six lines ran long and one of
them could not be said in fewer words. The owner: "can't we just dub it and let the lines
move? It can take the space before and the space after."

- A line that does not fit its slot even at the top speed takes the silence around it: it
  may begin up to `STUDIO_VOICE_MAX_EARLY_MS` (800) before its slot when nothing is said
  there, and run past its slot; the lines after it then begin later and catch up at the next
  silence. No line begins more than `STUDIO_VOICE_MAX_LATE_MS` (1500) after its own slot or
  runs past the end of the video. Lines never overlap. Subtitles follow the voice.
- Only past those limits are fewer words asked for, and then of the lines that are too long,
  not of the ones they pushed. Leaving a line unspoken stays the last resort, and what is
  unspoken takes no room from the others.
- A rewrite that shortened some lines and left others as they were is used for the ones it
  shortened; it is no longer refused whole.
- Both limits are the worker's settings (the placing is done on the Studio PC). Set to 0,
  every line stays in its slot as before.

### Same day: the measures are taken one at a time, and a person is asked before a line is left out

The owner: "each measure in turn; a heavier one only when the lighter ones were not enough",
and "when every measure was tried and it still does not fit, ask the person before that line
is dropped; never drop all the other lines".

- The order, lightest first (`voice.place`, the step used is in the version's stats as
  `voice_step`): in its slot at up to 1.3 times; moved into the silence around it within
  the ordinary limits; allowed to begin later (`STUDIO_VOICE_WIDE_LATE_MS`, 3000); then only
  the lines that still do not fit are spoken faster (`STUDIO_VOICE_TOP_SPEED`, 1.5), the
  others as they were. After those, fewer words are asked of the writer, as before.
- A line that fits after none of that is **not left out by itself any more**. The version
  stops (`awaiting_approval`, notice `lines_approval`) and shows the lines: number, the
  Vietnamese, what was said, where. A person agrees (`POST …/approve-unspoken`, editor) and
  the version is finished with every other line spoken and these left to their subtitles;
  or stops it. What was made before the question is used again, nothing is paid twice.
- The fallback "subtitles only on the original sound" is gone: a video no longer loses its
  whole voice because of some lines. `voice_fallback` remains a reason on older versions.
- Not built yet: slowing the picture where speech is dense (the owner's third measure). The
  render applies one speed to picture and voice alike today, so it needs the voice track on
  the output's timeline; it is its own piece of work.
