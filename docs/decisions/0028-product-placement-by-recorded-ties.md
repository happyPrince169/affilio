# ADR 0028: A post's products come from ties people recorded; AFFILIO suggests on weaker ones, explains, and keeps the choice; no vector store yet

Status: accepted for v0 (product owner, 2026-12-15, with the decisions recorded in the
specification). Not implemented. Specification: `docs/milestones/PM1-product-matching.md`.
Follows ADR 0024, which left open which products a video may be linked to. Builds on ADR 0007
(snapshots), 0014 (field ownership), 0018 (lineage) and 0022 (the worker's narrow account).

## Context

The owner wants a scheduled video to carry the affiliate product that fits both the video and
the channel, chosen or proposed by AFFILIO with its reasons. A preliminary design named hard
filters, a score in four parts, an automatic decision on strong lineage, and new tables
including vectors in PostgreSQL.

Read against the code (PM1, "What exists today"), four things decide the shape of a first
version:

- The only tie between a video and a product is a row a person made
  (`product_media_links`). Lineage ties a final to the video it was made from and carries no
  product.
- A product is outside the category tree that videos and channels share: its category is free
  text.
- There is no performance data, no stock, and no validity of a link.
- PostgreSQL on the NAS is `postgres:17-alpine`, without pgvector, and holds every queue and
  the registry of the whole system.

## Decisions

1. **Recorded ties first, and only they attach by themselves.** A product a person linked to
   the video is attached as Autopilot does today, when its state is `testing` or `winner`.
   Everything weaker is offered and never attached without a person, on a fully automatic
   Page too: a `shortlisted` product, and the ties AFFILIO derives (the video's source is
   linked; a production job names one product and this final; the product is in the video's
   category, which is how a Reup video gets a recommendation of ours beside someone else's
   product).
2. **A suggestion is a row with its arithmetic.** For each post: the candidates, each score by
   component, the reasons in words, the filters that removed a product, the engine's version,
   and what was decided, by whom and when. It is written when the post is planned and not
   recomputed, so an explanation is always of the decision that was taken.
3. **A product gets a place in the category tree, chosen by AI from the organization's list and
   corrected by people**, never written by ingest. Without it a product cannot be compared
   with a channel's rules at all. It reuses the categorising Reup sources already have (R1D);
   being related to the video's category is enough for a product to be suggested.
3a. **Who categorises is a choice, not code**: the provider and model are chosen as ADR 0029
    decides for every AI job. This ADR adds no provider code.
4. **The Studio worker never writes a decision.** Its database account gets no right on
   suggestions, on a post's links or on product links. If it later computes features, it
   inserts features and nothing else; the server turns features into suggestions.
5. **No vector store now, and not pgvector on the NAS when vectors come.** v0 has no vectors.
   When v1 adds them, they are kept as plain columns (an array of floats per product and per
   video) and compared in the application: a catalogue of hundreds to a few thousand products
   against one video is a few thousand dot products, milliseconds in Python.
   pgvector would mean changing the image of the production database: `postgres:17-alpine`
   does not ship it. Whether an Alpine build with pgvector exists, or the Debian-based
   pgvector image would have to replace it, was not checked; either way it is a change of the
   one database everything depends on, for an index that is not needed at this size. Revisit
   when a measured query is too slow.
6. **Nothing is learned until there is something to learn from.** Weights are constants with a
   version. Learning them waits for M4 (clicks and orders per post), which does not exist.
7. **Filters that have no data are not pretended.** "Out of stock" and "outside the campaign"
   are not in v0: no field says either. A product's affiliate link is opened every two weeks
   and a dead one is filtered; the owner states that Shopee allows a link's owner to open it.
   Only the answer's status is read.

## Consequences

- v0 is small and safe: for a video with a linked product nothing changes but the record of
  why; the new behaviour is the suggestion on videos that have no link today.
- Its value depends on how many videos have a recorded tie, which is not known and must be
  counted before building.
- Products are placed in the category tree by AI, once each, at a few hundred tokens a
  product; people correct what is wrong.
- One migration: columns on `products`, one table. No new service, no change of database
  image, no job on the PC.
- A person can see, for any post, what was offered, what was taken and who took it, which
  nothing records today.
- Words and images (v1) remain possible without undoing anything here: they add candidates
  with a tie of their own and a component of their own.

## Alternatives considered

- **pgvector now.** Changes the production database image for a feature with no vectors yet.
- **A separate vector service.** A new service to run and back up on the NAS; CLAUDE.md rules
  out new distributed infrastructure without a documented need.
- **Attach on derived ties automatically.** A job or a source names a product for reasons that
  are not "this final shows it"; a wrong product under a published video is worse than none.
- **Let the PC worker write suggestions.** It would give a machine outside the NAS the right
  to decide what is linked under a public post.
- **Start with embeddings.** Needs product images kept, a model, a queue and storage before a
  single suggestion can be explained, and cannot be judged without performance data.

## Amended 2026-12-14, after two counts on production

Every link on the 77 linked posts was put there by a person, about four a post, from a basket
of thirteen products; one approved final in 92 has a linked product and none has a product
category; all 53 products are `discovered`. The owner then decided, and the specification
records as decisions 10 to 14:

- Autopilot **fills** the post instead of only suggesting: the best candidates, up to the
  limit. A post waits for a person, on every Page, when any product on it is `discovered`
  (from AffiScout) or `shortlisted`, or came by a tie weaker than one to that very video. The
  person may change the products and approves.
- A person's choice on a post is also recorded as the video's product, marked as from a post.
- A video's product category is chosen by AI as a product's is.
- The repeat period on a Page is a preference, not a ban.

Decision 4 is unchanged: the server writes all of this; the Studio worker writes none of it.
