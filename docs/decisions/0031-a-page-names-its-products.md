# ADR 0031: A Page says how many products its posts carry and from which product categories

Status: accepted (product owner, 2026-12-16: "I want to set the number of products and the
kinds of products added to a channel's posts when I set up Autopilot"). Built locally, not
deployed. A first step of PM1 (`docs/milestones/PM1-product-matching.md`, ADR 0028); it
replaces none of PM1's decisions and builds none of its ties, scores or suggestions.

## Context

Measured on production (PM1, 2026-12-14): a person puts about four products on each
Autopilot post by hand, from a small basket, and one video in 92 has a product linked to it.
Most videos are Reup videos that show nobody's product of ours; the products beside them are
recommendations that suit the Page. The owner wants to say that once, per Page, instead of
choosing on every post.

## Decisions

1. **Two settings on the Page**, with its other Autopilot settings: products per post (0 to
   5) and a list of product categories. 0 keeps what was: a post carries only the products a
   person linked to its video.
2. **The video's own products come first.** Above 0, a post takes the products linked to its
   video (at most the number set), then Autopilot fills the rest from products of the Page's
   categories. A category covers those below it. No category named: any product, also one
   without a category. A post is never padded with products outside the categories.
3. **Which products**: not paused or archived, with an affiliate link. The ones the Page has
   shown least come first, counting posts that are not cancelled and the ones planned in the
   same run, so a small basket rotates. Research score and commission do not order them yet
   (PM1).
4. **A post whose products Autopilot added waits for a person**, also on a fully automatic
   Page (PM1 decided 2 and 10). The post records who chose (`autopilot`, then `human` once a
   person changes the products on Today).
5. **The caption stays the video's** when the video has no product of its own (PM1 decided
   5): the products are beside the video, not what it shows.
6. **A product has a place in the product-category tree** (`products.category_id`), set by a
   person for many at once or by AI when asked, marked `ai` and never over a person's choice.
   Ingest never writes it (ADR 0014). AI is shown the product's name, the category text it
   came with, its seller and its first picture; the picture is given by address, so the
   provider fetches it and this server does not, and a picture that cannot be read is left
   out rather than failing the product. AI follows the model chosen for filing videos
   (`source_category`, ADR 0029); there is no job of its own, so no new choice to make.

7. **Products are filed without being asked** (owner, 2026-12-16). The server's worker takes
   each product that has no category and that nobody has looked at, once, when AI is set up
   and product categories exist. `category_origin` says who looked: `ai` (also when it found
   no fit), `operator` (also when a person chose "no category", which AI then leaves alone).
   The button asks again for the ones AI left unfiled, for use after categories are added.

8. **Categories can be added where products are filed** (owner, 2026-12-16). An admin adds
   one from the product list. AI may add one too: when a product fits no category it names a
   new, broad one (a shop's department, never the product or its brand), which is created
   under the product-category root and reused for the next products; a name that differs
   only in case or spacing is the same category. It stops adding at 40 categories, and
   `PRODUCT_CATEGORIES_AI_ADDS=false` switches it off. This replaces "AI never invents a
   category" for products only; videos are still filed from the list.

## Consequences

- A fully automatic Page with products per post above 0 stops publishing by itself whenever
  Autopilot adds a product. That is the price of decision 4 and is said in the settings.
- With the tree's few categories the list narrows little; the owner can make the tree finer
  at any time.
- What PM1 still owes: reasons per product, the suggestion record, research score on the
  product, the link check, product categories for videos.
