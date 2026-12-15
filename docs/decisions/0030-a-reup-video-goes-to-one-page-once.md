# ADR 0030: A Reup video is for one Page and is posted once; the parts of a cut are a series on that Page

Status: accepted (product owner, 2026-12-15). Built locally, not deployed. Specification:
`docs/milestones/R1E-reup-one-page.md`. Follows ADR 0018 (lineage from a source to its
finals), 0024 (Autopilot plans what was approved) and 0027 (a long version cut into parts),
whose open point on scheduling parts it closes.

## Context

Autopilot lets an approved video travel: one Page a day, never twice on the same Page. For
videos taken from elsewhere the owner wants the opposite: one Page, once. The Page should be
known from the moment the video is imported, and the parts cut from one long video should
reach the audience in order, one after another.

## Decisions

1. **The Page belongs to the source**, not to each final. One field on the Reup source says
   which Page it is for and who said so (a person or AI). Every final made from it, the
   Vietnamese version and each part of a cut, inherits it by lineage. Nothing is copied onto
   finals, so changing the source's Page moves everything not yet planned.
2. **Once per platform, for every video.** A video, Reup or the shop's own, has at most one
   post per platform that is not cancelled, whoever plans it; another channel may have it
   only on another platform (owner, 2026-12-15). The rule is enforced where posts are
   created, not only in the planner.
3. **Chosen as early as import**, in the extension, beside the category; later for many at
   once in the library; by AI when asked. AI's choice is marked, can be changed, and never
   replaces a person's.
4. **Autopilot obeys the Page.** With a Page, the video is planned only there; without one,
   the routing rules choose as today and rule 2 keeps it there.
5. **A cut is a series.** Its parts are planned in their order on the source's Page, each in
   the Page's next slot after the one before, with no other video between. A part that is
   not ready holds the ones after it, visibly.
6. **The planner asks Studio, it does not read Studio's tables.** Two service functions
   answer "which Page is this final for" and "which series is it in, at which place".

## Consequences

- R1's "one Page a day, never twice on a Page" is replaced by "once per platform" for all
  videos. Only Reup videos carry a Page and can be a series.
- A Page can be held by an unreviewed part. Today shows it, and a person can skip.
- One more AI job, with its own choice of model.
- PM1's tie "chosen before on another Page" has no case left for Reup videos.

## Alternatives considered

- **The Page on each final.** Has to be copied at every render and falls out of step when
  the source's Page is changed.
- **A rule only in the planner.** A person scheduling by hand could still post a Reup video
  twice.
- **A general "series" object** (as sketched in R3). More than is needed: the cut plan
  already holds the parts and their order.
