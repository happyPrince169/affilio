# ADR 0027: A long Vietnamese version is cut into parts where its episodes end; AI proposes, a person confirms

Status: accepted (product owner, 2026-12-14: cut by episode, long parts accepted, under 90 s
preferred, AI proposes and a person confirms, with an option to cut without asking; then "start
building it" on the design below). Implemented locally (C1); not deployed.
Milestone: `docs/milestones/C1-cut-into-parts.md`. Builds on ADR 0021, 0023 and 0026.

## Context

Since ADR 0026 a source of any length gets a Vietnamese version. A 47-minute compilation of
fifteen episodes is then one final of 47 minutes: it can be reviewed and downloaded, and
nothing else. AFFILIO posts Reels of at most 90 s, and a person will not sit through 47
minutes to find where to cut.

What a finished localization already knows makes the cut computable: every phrase with its
start and end (so every silence), the whole Vietnamese script, and where on screen the text
is. A cut placed in a silence never cuts a word.

## Decisions

1. **Parts follow the story.** A part is an episode, or a stretch that ends where a thought
   or a scene does. An episode longer than 90 s is kept whole unless it has a clear break
   inside; two episodes are joined only when neither can stand alone. Under 90 s is preferred
   and never forced (owner).
2. **AI proposes, a person confirms.** The writer reads the numbered script with its times and
   answers with the lines at which a new part begins and a short title for each. AFFILIO turns
   that into parts, moving each cut into the nearest silence, and shows the list: title,
   length, first and last line. A person may join two parts, split one at another line, or
   move a cut, and then confirms. Nothing is rendered before that.
3. **Or it cuts without asking.** Whoever asks may tick "cut without asking": the proposal is
   confirmed as it comes. Every part is still a final awaiting review like any other, so a
   bad cut is rejected there; it is never posted by itself.
4. **Each part is rendered from the source, not cut out of the long final.** A part is an edit
   of the same source with the same recipe, trimmed to its span, with its share of the
   subtitles and of the blurred places, in the part's own time. That costs the render time
   again, and gives parts of first-generation quality that go through everything an edit
   already goes through: the queue, the registration by the server, the category of the
   source, the content type, review.
   Cutting the finished file instead was considered: without re-encoding the cut can only
   fall on a keyframe (every 2 s), and with re-encoding the picture is compressed twice.
5. **The voice is made once.** The script, the spoken lines and the mix are those of the long
   version. A part is given the whole voice track, and the render takes the part's stretch of
   it, as it does of the picture: no file is sliced, and the plan needs nothing the server
   cannot write. Cutting adds one request to the writer and no speech.
6. **What it costs is said first.** The proposal is one request over the whole script: by the
   sizes of ADR 0026 about 2 cents for 200 lines and about 9 for 1,250 (not measured yet). It is recorded on
   the localization and counts toward what that video cost; the button says the estimate.
7. **The long final stays.** It is not removed or rejected by the cut: a person decides. A
   part says which version it was cut from and where.

## Consequences

- A 47-minute source becomes fifteen or more finals to review. The list under Reup →
  Vietnamese must show them as belonging together, or it becomes unreadable.
- A part longer than 90 s is made and can be downloaded; AFFILIO does not post it as a Reel.
  The list says so before the cut is confirmed, part by part.
- The renders take the PC as long again as the long version did.
- A recipe's trim, so far unused by localization, becomes load-bearing: a part's subtitle
  cues, voice slice and blur spans are all in the part's own time.
- The same mechanism would cut a long final that needs no Vietnamese version (footage); that
  is not built here.

## As built

- The whole of it runs on the server and the existing render worker: the plan is a row the
  API writes (`studio_cut_plans`), the proposal is made by the server's own worker between
  its other small jobs (it holds the writer's key), and the parts are ordinary edits. The
  Studio worker's database account needs no new grant.
- A part's final is named for the part and its place: "<title> (3/15)".
- A writer whose answer cannot be used is asked again after ten minutes, three times; then,
  and when it sees only one part, the video is cut at about equal lengths (80 s), each cut
  at the longest silence near it, and the proposal says so.
- A part shorter than five seconds joins the one before it.

## Not decided

- Whether a rework of the long version makes its parts again. Proposed: no; the parts say they
  are of an earlier revision and can be cut again.
- Whether parts are numbered in their titles ("… (3/15)") for posting in order.
- Whether Autopilot may schedule the parts of one source one after another.

## Alternatives considered

- **Cut at equal lengths, at the nearest silence.** No AI, no cost, and parts that begin in
  the middle of a thought. Kept as what happens when the writer's answer cannot be used.
- **A person marks every cut.** The 47 minutes again.
- **Cut before localizing.** Fifteen scripts without each other's context, and fifteen
  approvals of cost.

## Amended 2026-12-16: a part opens with the end of the one before

The owner: "at the cuts, can the next episode repeat one line of the one before?" Each part
after the first begins a little before its own first line, with the last sentence of the part
before (`STUDIO_CUT_RECAP_LINES`, 1; 0 for parts that do not overlap).

- A sentence is one subtitle, not a "line" of the plan: where people talk without a pause a
  line was measured at 56 s on a real video. Never more than 8 s is repeated, and never the
  whole of the part before.
- The plan stays what it was, the video once and in order; the overlap is applied when the
  parts are rendered, and each part's shown length includes what it repeats (`recap_ms`).
- Picture, voice and subtitles repeat together: a part is still a trim of the long version.

## Amended 2026-12-16: a cut can be made again

The owner: "after cutting I still want to be able to cut again." A cut that is done (or
failed, or was stopped) can be asked for again and becomes a plan of its own (migration
0046 drops "one plan per version and revision"; the newest plan is the one that counts).

- Its parts are new videos. The parts of the earlier cut stay as the videos they are: the
  ones already posted stay posted; the others are no longer planned by Autopilot (skipped
  as `replaced_by_new_cut`), and a person rejects the ones they do not want to keep.
- A cut still being proposed, looked at or rendered is not started over.
- Proposing again is paid for again; the voice and the long version are not remade.
