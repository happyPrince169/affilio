# ADR 0026: A long video is voiced whole, in parts; past the cost limit of one video a person is asked first

Status: accepted (product owner, 2026-12-14). Decided twice that day: first "over the limit is
fine, but give a notice in AFFILIO so the user knows" (deployed as `cad5628`), then "AFFILIO
estimates the cost and asks the user to approve when a video passes 20 cents" (decision 2 as
it stands; implemented locally, not deployed). Amends ADR 0021 and ADR 0023.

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
2. **Past the limit of one video a person is asked first** (owner, 2026-12-14, the same day,
   replacing "it tells, it does not stop"). Once a video's length is known the worker
   estimates what its script will cost. If that, or the next request to be paid for, would
   take the video past the limit, the worker pays for nothing more: the version waits in the
   state `awaiting_approval` with the estimate. An admin approves it (it goes back into the
   queue and continues from what was already made) or stops it (cancelled; it can be asked
   for again). An approval allows the estimate and half again, because it is an estimate;
   past that the question is asked again.
   - The estimate is a straight line through eight first requests measured on production
     (25 to 193 phrases, within a quarter of each): input 3,300 + 55 tokens a phrase, output
     150 + 21, at the prices in settings, every part once, times 2.5 for the rewrites that
     usually follow (measured 1.0 to 3.1), plus 1.1 cents for sorting the text on screen.
   - The user is told where they already look: the row under Reup → Vietnamese says
     "Needs your approval" with the estimate and two buttons, a line above the list counts
     such videos, and a message appears once when the list is opened. "Only what needs me"
     includes them. A finished video that cost more than the limit says so the same way
     (`over_cost_limit`), and a long one says `long_video`.
   - The admin may answer "whatever it costs" instead (owner, the same day): the video is
     then allowed up to the amount at which the server stops one, and is not asked about
     again. The button says that amount.
   - The same answer can be given at the start (owner, the same day): whoever asks for a
     Vietnamese version, or reworks one, may tick "finish it whatever it costs", and it is
     then never stopped to ask. Videos localized by themselves have nobody to tick for them:
     the organization's switch "…and finish them whatever they cost" (Settings → Automation,
     off) answers. A rework answers the question again; not ticked, the limit of one video
     applies to the cost of all its revisions together.
   - Every version says what it cost on its row, reworks added in, and Settings → AI costs
     shows today, this month, thirty days and the dearest videos, from the record of each
     paid request. Those are AFFILIO's figures at list prices for localization only, not the
     provider's invoice.
3. **A second, higher amount stops** (`STUDIO_LOCALIZATION_STOP_COST_MICRO_USD`, 5 USD, 0 =
   none). An estimate above it cannot be approved in AFFILIO: the amount is raised on the
   server by whoever runs it. A video that passes it anyway ends as the old limit ended one:
   the source reframed, not voiced, reason `over_budget`.
4. **A budget never exceeds what a request may carry** (2,000 characters), whatever silence
   follows the phrase.
5. **A refusal is reported as the server worded it**, field included, when the request itself
   was malformed.

## Consequences

- The cost of a video grows with its length. By the estimate above, 47 minutes (about 1,200
  phrases) is about 1.1 USD. No long video has been paid for yet, so the factor for rewrites
  is taken from short ones.
- A video whose estimate is under the limit can still stop to ask later, when a rewrite
  would take it over. One of the eight measured (193 phrases, 21.6 cents) would have.
- Costs add up over reworks of one version, so a rework of a video near the limit asks too.
- Migration 0040 adds the state and who approved what. The worker's database account needs
  no new grant: it writes the estimate into `stats` and only reads the approval.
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
