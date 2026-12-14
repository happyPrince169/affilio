# ADR 0026: A long video is voiced whole, in parts; the cost limit of one video tells, it does not stop

Status: accepted (product owner, 2026-12-14: "over the limit is fine, but give a notice in
AFFILIO so the user knows"). Implemented locally; not deployed. Amends ADR 0021 and ADR 0023
(the guard rails of automatic localization).

## Context

On 2026-12-14 a source of 46 min 46 s was asked for in Vietnamese and failed three times
(production, localization `0326d247`). What was found:

- Everything in localization was sized for about ten minutes: 400 phrases, 400 voice lines in
  one mix, a subtitle track that ended at ten minutes and 2,000 cues. The transcript was cut
  at 400 phrases, which reached minute 15:35 of 46:46, without a word to anyone.
- The last phrase's budget is how many characters fit in its time plus the silence after it.
  After the cut the "silence" ran to the end of the video, the budget came to about 32,000
  characters, and the server takes 2,000: it answered 422.
- The worker read that answer wrongly (`details` is a list there) and reported
  `AttributeError: 'list' object has no attribute 'get'` instead of the reason.

The cost limit of one video (`STUDIO_LOCALIZATION_MAX_COST_MICRO_USD`, 20 cents) stopped a
video at "not voiced" once it was passed. A long video passes it by its length alone.

## Decisions

1. **A long video is voiced whole.** Phrases are no longer cut at 400 (the bound is 6,000,
   about four hours of speech; past it the rest is not voiced and a note says so). The script
   is written in parts of 200 phrases, each asked, checked and kept on its own; a rewrite asks
   only for the parts that have a line to shorten. Voice lines past 400 are mixed 100 at a
   time into tracks of the video's length, and those into one. A subtitle track may run three
   hours, 20,000 cues, 4 MiB.
2. **The limit of one video tells; it does not stop.** Past it the video is finished like any
   other and carries a notice: in its notes, in the API (`notices`: `over_cost_limit`), on its
   row under Reup → Vietnamese, in a line above the list, and once as a message when the list
   is opened. A long video carries `long_video` the same way.
3. **A second, higher amount stops** (`STUDIO_LOCALIZATION_STOP_COST_MICRO_USD`, 5 USD, 0 =
   none). It is not a budget: it is there so that a job that runs away, or is reworked
   without end, cannot spend without bound. Past it the result is what the old limit gave:
   the source reframed, not voiced, reason `over_budget`.
4. **A budget never exceeds what a request may carry** (2,000 characters), whatever silence
   follows the phrase.
5. **A refusal is reported as the server worded it**, field included, when the request itself
   was malformed.

## Consequences

- The cost of a video grows with its length. Estimated, not measured: a part of 200 phrases
  is about 6 cents at the list prices in settings, so 47 minutes (about 1,200 phrases) is 35
  cents before rewrites and may reach a dollar with them.
- The server and the worker must both carry the larger limits: a track or recipe made by the
  new worker is refused by an older server. Deploy the NAS and the PC image together.
- Transcripts are made again once (their key gained a version), so that no video keeps a
  transcript cut at 400 phrases. Scripts and voice lines made before are found again.
- The daily limit of videos started is unchanged.

## Not verified

- No long video was run end to end: recognition of 47 minutes on the GPU, 1,200 lines spoken,
  the mix in parts on real audio, a render of 47 minutes and its registration by the NAS.
  The tests use stand-in providers and short videos with the part sizes turned down.
- Whether the rendered final of that length is practical to review and to keep. It is not
  posted as a Reel by AFFILIO (longer than 90 s), as before.

## Alternatives considered

- **Refuse long videos with a clear message.** Simple; the owner wants them voiced.
- **Raise the 400 everywhere.** One request of 1,200 phrases passes the writer's time limit
  and answer size, and a crash would lose the whole script.
- **Drop the limit altogether.** Then nothing bounds a rework loop.
