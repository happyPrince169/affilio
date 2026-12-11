# ADR 0024: Pages have a type, a goal and a concept; Studio finals are classified like other finals

Status: accepted (product owner, 2026-12-11). Implemented locally on branch
`p1-page-profiles-routing`; not deployed. Builds on M3A.1 (channel routing) and ADR 0021.

## Context

AFFILIO already ranks Pages for a final video by category: each Page has a profile and
ALLOW / PREFER / BLOCK rules on the category tree, a documented score, and Autopilot places
approved videos with it (M3A.1, R1). Two things kept this from working for the videos Studio
now makes, and from telling two Pages of one category apart:

- A final rendered by Studio carried no category. The source it was made from had one (chosen
  by a person or by AI from the organization's list, R1D), but nothing passed it on, so
  routing had nothing to score.
- A Page's profile said which categories it takes, not what kind of Page it is. A how-to Page
  and a comedy Page about the same products scored alike.

The owner wants Pages managed by type, goal and concept, so that an approved final can be
sent to the Pages it suits; and wants the same classification to serve, later, for attaching
the right affiliate product links.

## Decisions

1. **A Studio final takes the category of its source.** When the server registers a render
   it gives the final the source's category as a derived assignment (`lineage`), primary
   unless a person chooses another. A person's override is never undone; handing primacy
   back returns it to the source's category. Finals already made get theirs in the migration.
   The category is copied at registration: a source recategorised later does not move its
   finals.
2. **What kind of video it is, and what kind of Page, are values of the content-type facet
   that already exists** (ADR 0011): the organization's own list under Settings →
   Categories, the one uploads are already filed by. A Page's profile names one as its
   `page_type`; a final carries one as a facet assignment. No second list.
   A first version of this ADR's work used a list owned by the code (six kinds); it was
   withdrawn before it was committed, because it would have left two classifications of the
   same thing, one for uploaded videos and one for Studio's.
3. **The script writer names the content type from the organization's list; the server takes
   it only if it is on that list.** The writer already reads every line of the video, so the
   type is one more field of the same answer and costs no extra request. A worker elsewhere
   may not read the category tree: the server adds the list when it writes the script for
   it, and when it registers the render it looks the name up and assigns it (source
   `ai_future`, shown as "chosen by AI") only if the final has no content type yet. A person
   changes it where facets are always changed (the classification card of the video).
4. **Routing scores the match: +30 when the video's content type is the Page's type or under
   it.** Never a penalty and never a block: a different type is a line of explanation for
   the person. The category rules keep their weights (PREFER 100, ALLOW 70) and the
   threshold stays 70, so the type orders Pages that the categories already allow and cannot
   recommend a Page on its own. A content type is a category like any other, so a Page can
   also BLOCK one with an ordinary rule. Engine version `rules-v2`.
5. **A Page's goal and concept are recorded and shown, not scored.**
   Goals: `affiliate_sales`, `grow_audience`, `engagement`, `brand`. The concept is free
   text. Matching free text by a model would give scores nobody can explain or repeat; that
   is a later decision, with evidence.
6. **Nothing here posts.** Recommendations still create nothing; drafts, approval, usage
   confirmation, BLOCK precedence and the publishing gates are as they were.

## Consequences

- Autopilot and the composer use the kind at once: both call the same engine.
- A video with no content type, or a Page with no type, is ranked as before.
- Scripts written before this ADR name no type. Their finals have none until a rework writes
  a new script or a person sets it.
- Migration 0038 gives every organization the content-type facet if it has none and adds the
  types it lacks from: Product showcase, Review, Tutorial, Entertainment, Lifestyle, News.
  They are ordinary categories from then on: renamed, added to or archived in Settings.
- Industries (men's and women's fashion, household, pets, technology, real estate, medical
  services, cosmetics) need nothing new: they are the category tree itself, which sources,
  finals and the Pages' rules already use.

## Next: affiliate links (not in this milestone)

The owner's aim is that what is known about a Page and a video also chooses the product link.
What this ADR leaves ready for it: a final's category (the product category of its source), a
final's content type, and a Page's goal (`affiliate_sales` says a link belongs there at all). What is
missing and needs its own decision: which products a video may be linked to (the product
registry fed by MeoScout holds candidates), who confirms a link, and where a link goes on
each platform. Nothing is attached automatically today.
