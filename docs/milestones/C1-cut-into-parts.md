# C1: A long Vietnamese version cut into parts

- **Status:** implemented and verified locally (2026-12-14); not deployed; awaiting acceptance.
  The writer's proposal was not tried on a real video
- **Decision:** ADR 0027. Builds on S1.1 (durable render), S1.2 (localization), ADR 0026

## Scope

In this order; each step is tested before the next.

1. **Parts from a script, without AI.** Pure functions: given the phrases with their times and
   the lines at which parts begin, the spans of the parts, each cut moved into the silence
   between two phrases; a part's subtitle cues, blur spans and voice slice in its own time.
   The fallback of equal lengths at the nearest silence.
2. **The plan.** A table for one cut plan per localization and revision: its state (asked,
   proposed, confirmed, cutting, done, failed, cancelled), the parts (span, title, first and
   last line), whether it is confirmed without asking, who confirmed. Migration with a
   working downgrade.
3. **The proposal.** The worker asks the server, as it does for a script; the server asks the
   writer and records the request and its cost on the localization. A refused or unusable
   answer falls back to equal lengths and says so.
4. **The cut.** On confirmation the worker requests one edit per part (same source and
   recipe, trimmed; its cues, its voice slice, its blur spans). The existing render,
   registration, category and review do the rest. The plan is done when its edits are.
5. **The screen.** Under Reup → Vietnamese a finished long version offers "Cut into parts"
   with the estimate. The proposal is a list: title, length (marked when over 90 s), first
   and last line; join, split at a line, confirm, cancel. "Cut without asking" is a tick on
   the same dialog as "finish it whatever it costs". Parts are shown under their version.

## Not in scope

- Cutting a final that has no localization (footage, uploads).
- Posting parts in order, numbering them, or scheduling them (ADR 0027, "Not decided").
- Removing or rejecting the long final.
- A waveform or a player to place a cut by ear: a cut is placed at a line.

## Acceptance criteria

| Criterion | How it will be shown |
|---|---|
| A cut never falls inside a phrase; parts cover the whole video once, in order | unit tests on step 1, with phrases that touch and with long silences |
| A part's cues, voice and blur are in its own time and stay inside it | unit tests; a rendered part checked for length and for a voice where the long one has it |
| The proposal follows the writer's answer when it is usable, equal lengths when it is not | tests with a stand-in writer giving good, bad and no answers |
| Nothing is rendered before a person confirms, unless the tick was set | tests of the plan's states |
| Joining, splitting and moving a cut keep the parts whole and in order | service and API tests |
| A crash loses no part and renders none twice | the same request key gives the same edit; test with a crash between parts |
| Each part is a final awaiting review, with the source's category and its lineage | test through registration |
| The proposal's cost is on the localization and in Settings → AI costs | test |
| Migration has a working downgrade; models and migration agree | `tests/test_migrations.py` |
| The list reads at a glance; parts over 90 s are marked before confirming | web tests, and a look at the rendered screen |

## Risks

- **The writer's cuts on a real compilation are unknown.** Its answer is checked for form, not
  for sense; the review of the list is what catches a bad one. To be tried on the 47-minute
  source before the tick "cut without asking" is recommended to anyone.
- **Render time.** The parts of a long video take about as long to render as the video did.
  Measured once, on production (2026-12-14): the 46 min 46 s version rendered in 21 min 32 s
  on the Studio PC, after 30 minutes of recognition, script, speech and mix.
- **Trim with a voice track was never used.** The render seeks the picture and not the voice;
  a part is therefore given its own slice of the voice rather than the whole track.
- Many parts in the review queue at once.

## As built (2026-12-14)

| Step | What |
|---|---|
| 1 | `studio/cuts.py`: lines of a track, a cut in the silence, parts whole and in order, equal lengths as the fallback, a part's cues and blur in its own time |
| 2 | `studio_cut_plans` (migration `0042_studio_cut_plans`), one per localization and revision |
| 3 | `studio/cut_plans.py`: the writer's proposal (`ClaudeCutter`, the script model, one request), made by the server's worker (`worker/runner.py`); cost on the localization as stage `cut` |
| 4 | `cut_plans.confirm`: one edit per part with request key `cut-<plan>-<nnn>`; `render.plan` takes the part's stretch of the voice track; a part's final is titled "<title> (n/N)" |
| 5 | Reup → Vietnamese: a button on a finished version longer than a Reel; a dialog to ask (with the estimate and "cut without asking me"), to review, join, split at a line, rename, confirm, stop, and to try failed parts again |

API: `POST /studio/localizations/{id}/cut`, `GET /studio/cuts/{id}`, `PUT /studio/cuts/{id}/parts`,
`POST /studio/cuts/{id}/confirm`, `/cancel`, `/retry` (admin, except the read). A localization's
response carries `cut` when it can be cut.

| Criterion | Evidence |
|---|---|
| A cut never falls inside a phrase; parts cover the whole video once, in order | `test_studio_cuts.py::test_a_cut_falls_in_the_silence_never_in_a_line`, `::test_whatever_is_asked_for_the_parts_are_whole_and_in_order` |
| A part's cues, voice and blur are in its own time and stay inside it | `::test_a_part_has_its_own_cues_in_its_own_time`, `::test_a_parts_recipe_is_the_whole_ones_trimmed_with_its_blur_in_its_own_time`, `::test_a_trimmed_render_takes_the_same_stretch_of_the_voice`; rendered: `test_studio_cut_plans.py::test_a_part_has_the_voice_of_its_own_stretch` |
| The proposal follows the writer when usable, equal lengths when not | `test_studio_cut_plans.py::test_no_usable_answer_falls_back_to_equal_lengths_and_says_so`; `test_studio_cuts.py::test_without_a_writer_parts_are_about_as_long_and_cut_at_the_longest_silence` |
| Nothing is rendered before a person confirms, unless the tick was set | `::test_a_long_version_is_proposed_changed_confirmed_and_cut`, `::test_a_part_has_the_voice_of_its_own_stretch` (auto) |
| Joining, splitting and moving keep the parts whole and in order | `::test_a_long_version_is_proposed_changed_confirmed_and_cut`, `::test_the_api_is_for_admins_and_says_why_it_refuses` |
| A confirmed plan renders nothing twice | the same request key gives the same edit (`edits.request`); confirming twice is refused (`not_proposed`) |
| Each part is a final awaiting review, with lineage and its own title | `::test_a_long_version_is_proposed_changed_confirmed_and_cut` |
| The proposal's cost is on the localization | same test (provider call of stage `cut`) |
| Migration has a working downgrade; models and migration agree | `tests/test_migrations.py` |
| The list reads at a glance; parts over 90 s are marked before confirming | `cut-dialog.test.tsx`; the screens were rendered with stand-in data and looked at |

Limits:

- **The writer was never asked about a real video.** Every test uses a stand-in; the prompt,
  the answer's quality and the cost estimate (about 9 cents for 1,250 lines) are untried.
- A crash in the middle of confirming leaves no half plan (one transaction); a crash of the
  server's worker during a proposal is recovered after ten minutes.
- The category of a part is the source's; a part's content type is the long version's.
- Parts do not show as a group in the library: they are told apart by their titles.
- A rework of the long version does not cut it again; its plan stays with the old revision
  and the new one can be asked for.
