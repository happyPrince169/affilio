# P1: Page profiles and content types, so approved finals reach the Pages they suit

- **Status:** implemented and verified locally (2026-12-11); not deployed; awaiting acceptance
- **Decision:** ADR 0024. Builds on M3A.1 (channel routing) and S1.2 (Studio finals)

## Scope

In one milestone, in this order:

1. **The break is closed.** A final rendered by Studio takes its source's category
   (`lineage`), so channel routing and Autopilot have something to score. Finals already made
   are given theirs by migration 0038.
2. **Pages say what they are.** `channel_profiles` gains `page_type_id` (a content type),
   `goal`, `concept`; the channel profile dialog edits them in three fields and the Accounts
   list shows type and goal.
3. **Studio finals get a content type, and routing uses it.** The script writer names one of
   the organization's content types; the server assigns it to the final when it is on the
   list. A person changes it on the video's existing classification card. The engine adds 30
   when the video's content type is the Page's type and explains a difference without
   penalising it.

Nothing new to learn on screen: one select and two fields in the Page's profile; videos use
the classification card they already have.

## Lists

Industries are the organization's category tree (Settings → Categories), as before.

Content types are the content-type facet of that tree. Migration 0038 adds any of these an
organization lacks: Product showcase, Review, Tutorial, Entertainment, Lifestyle, News.

| Goal (Page), fixed in code | Meaning |
|---|---|
| `affiliate_sales` | clicks and orders through affiliate links |
| `grow_audience` | followers and reach |
| `engagement` | keep a community talking |
| `brand` | build a name |

## Acceptance criteria and evidence

| Criterion | Evidence |
|---|---|
| A Studio final has its source's category as primary; a person's choice wins and survives | `test_studio_localize.py::test_a_final_takes_its_sources_category_and_the_content_type_the_writer_names` |
| The writer is offered the organization's types and its choice reaches the final; a person's choice replaces it and is not overwritten | same test |
| A name off the list is not taken; no types, no question | `test_a_content_type_that_is_not_the_organizations_is_not_taken` |
| A worker that may not read the tree gets the list from the server | `test_another_machine_asks_the_server_for_its_script`, `test_the_restricted_account_can_localize_and_nothing_more` |
| Type, goal and concept are saved, read back and validated (a type must be a content type) | `test_content_routing.py::test_a_pages_type_is_scored_against_the_videos_content_type` |
| Same category, different types: the matching Page ranks higher (+30), the other is explained, none is blocked | same test |
| Migration up, down, up; models match | `test_migrations.py` |

## Not done, by design

- Goal and concept are not scored (ADR 0024 decision 5).
- No AI classification of finals that do not come from Studio.
- No affiliate link is chosen or attached (ADR 0024, "Next").
- A source recategorised later does not move its finals.
