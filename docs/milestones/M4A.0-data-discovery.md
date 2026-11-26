# M4A.0 — Shopee affiliate data discovery

- **Status:** Open. Discovery only; blocked on real sample files.
- **Date:** 2026-11-26
- **Precedes:** M4A (commission and performance import), part of [M4](M4-analytics.md)
- **Out of scope:** migrations, models, APIs, parsers, dashboards. None may be started until
  the questions in section 9 are answered from real files.

## 1. Purpose

M4A proposes importing Shopee affiliate order and commission data. Nobody working on AFFILIO
has yet examined such a report. This document records what is actually known, separates it from
what is assumed, and lists the evidence required before design.

**Rule for this document:** a column, field or behaviour is stated only if it was observed.
Everything else is written as a question. No Shopee order or commission column is named here,
because none has been seen.

## 2. Evidence held today

| # | Evidence | Source | Strength |
| --- | --- | --- | --- |
| E1 | Shopee's **Batch Get Link** export has nine columns: `Item Id`, `Item Name`, `Price`, `Sales`, `Shop Name`, `Commission Rate`, `Commission`, `Product Link`, `Offer Link` | One genuine export (MeoScout, 2026-11-07); used again in AffiScout CSV pairing on 2026-11-26. Encoded in AffiScout `src/links/shopee-batch.ts` | Observed, small sample |
| E2 | The single-product Get Link dialog ("Product Offer Link") shows five optional Sub_id inputs before the link | Operator screenshots, 2026-11-26; AffiScout `docs/dom-evidence/README.md` | Observed in the UI only |
| E3 | The Custom Link page shows `sub_id` fields and an Excel upload | MeoScout capability matrix, marked as a screenshot observation | Observed in the UI only |
| E4 | Shopee Open API access was denied for this account | Operator report, 2026-11-06, recorded in MeoScout docs | Reported |
| E5 | AFFILIO holds 5 products, each with an affiliate short link, none created with a recorded Sub_id | Gate 5, 2026-11-26 | Observed |

What E1 is **not**: it is a link export describing offers at the moment of export. `Sales` is
the product's public sold count and `Commission` is the offered amount per sale. It contains no
orders, no clicks, no earned commission and no Sub_id column.

## 3. Shopee affiliate report formats

**Known:** only the Batch Get Link export (E1).

**Unknown:** every performance report. Specifically:

- Which reports the affiliate portal offers for this account (for example click, order or
  conversion, commission or payment reports), and their exact names in the portal.
- File type (CSV or XLSX), encoding, delimiter, header language (English or Vietnamese), and
  whether there are title or summary rows above the header.
- Whether files are downloaded directly or requested and then collected from an export page.
- Maximum date range per export, and how far back history is available.
- Whether the format differs between the web portal and any app export.

## 4. Order and commission fields

**Known:** none.

**Needed, to be confirmed from a real file and not assumed:**

- An order identifier, and whether one order produces one row or one row per item.
- Product identity: item id, shop id, or only a name. This decides whether rows can join to
  `products.platform_product_id` (`<shopId>_<itemId>`).
- Times: click time, order time, completion time, and their timezone.
- Money: item price, quantity, order value, commission amount, commission rate, currency, and
  whether amounts are gross or net of tax and fees.
- Commission components, if Shopee and seller (for example XTRA) commission are reported
  separately.
- Order or commission status values.
- Any channel, referrer or device field.

## 5. Sub_id fields

**Known:** five optional Sub_id inputs exist at link creation (E2), and `sub_id` fields exist on
the Custom Link page (E3).

**Not known, and not to be assumed:**

- Whether any Sub_id value appears in any report.
- If it does, in how many columns and under what names.
- Allowed characters and length; whether values are altered on the way.
- Whether a Sub_id typed in the dialog is carried by the **short** link, and whether it
  survives when the link is shared through each platform.
- Whether links created by Batch Get Link can carry Sub_id at all (E1 has no such column).

Consequence: the 5 links already in AFFILIO were created without a recorded Sub_id. If Sub_id
turns out to be the only attribution key, orders from those links cannot be attributed to a
channel or publication.

## 6. Commission lifecycle

**Known:** nothing from this account's data.

**To establish from two exports of the same period taken some weeks apart:**

- The set of statuses a row can have, and which are final.
- Whether a row's status and amount change in place between exports, or new rows are added.
- How cancellations, returns and refunds appear: a status change, a negative row, or removal.
- The delay between order, validation and payment.
- Whether paid amounts appear in the same report or in a separate payment report, and how the
  two reconcile.

Design implication to hold open: if rows change after first export, an import must update
existing records and keep history, and "re-import is a no-op" (the M4 acceptance wording) is
only true for a byte-identical file.

## 7. Deduplication candidates

None can be chosen yet. Candidates to test against real files:

| Candidate | Depends on |
| --- | --- |
| File hash | Always possible; only catches the identical file |
| Order id | An order id column existing and being stable across exports |
| Order id + item id (+ variation) | One row per item, and item identity present |
| A Shopee conversion or row id | Such a column existing |
| Full-row hash | Rows never changing, which section 6 may disprove |

Overlapping date ranges between exports must be tested explicitly: export the same days twice
in two different ranges and compare.

## 8. Attribution limitations

Stated now so they are not discovered late:

- **Product level** attribution needs item identity in the report. Unproven.
- **Channel and publication level** attribution needs a key that travels with the link and
  returns in the report. Sub_id is the only candidate seen, and it is unproven (section 5).
- One affiliate link reused on several channels cannot be split without such a key.
- AFFILIO does not currently record which affiliate link a publication used as a tracked,
  per-publication value; `AffiliateLink` has no Sub_id or tracking field.
- Affiliate programmes commonly credit orders of products other than the one linked. Whether
  Shopee reports the linked product, the purchased product, or both is unknown and decides
  what "commission per product" can mean.
- The attribution window and the rule when a buyer clicks several affiliates are unknown.
- Views and engagement are not in affiliate reports; they would come from each platform.
- History before the first import may be limited by the export range.

Attribution will be partial. The share of rows that cannot be matched must be shown, as M4
already requires.

## 9. Questions requiring real CSV evidence

1. Which performance reports can this account export, and what are they called?
2. What are the exact headers, in order, of each report?
3. Is there an order id, and is it unique per row?
4. Is item id or shop id present, in which format?
5. Are Sub_id values present? In which columns? Does a value typed in the Get Link dialog come
   back unchanged?
6. Does the short link carry Sub_id through to the order?
7. Which statuses exist, and do rows change between exports?
8. How do cancellations and refunds appear?
9. Do two overlapping exports contain identical rows for the shared days?
10. Which timezone and currency formats are used? Decimal and thousands separators?
11. Is the commission shown gross or net, and is it split into components?
12. Does the purchased product differ from the linked product in any row?
13. How does the payment record reconcile with the order rows?
14. What is the maximum range and the oldest available date?

## 10. Missing sample data

No order, click, commission or payment report exists anywhere in the workspace. Needed from the
operator, unedited, straight from the portal:

| # | File | Why |
| --- | --- | --- |
| R1 | Order or conversion report, most recent full month | Headers, order and product identity, status values (Q2–4, 7, 10–12) |
| R2 | The same report for the same month, exported again at least two weeks later | Lifecycle and row mutation (Q7, 8) |
| R3 | The same report for a range overlapping R1 by about a week | Deduplication (Q9) |
| R4 | Click report for the same period, if the portal offers one | Click data and any Sub_id (Q5) |
| R5 | Commission, payment or billing statement for one completed payout period | Reconciliation and lifecycle (Q11, 13) |
| R6 | A fresh Batch Get Link export | Re-confirm the nine columns of E1 |
| R7 | Screenshots of the portal's report and export pages, including the filter and column pickers | Report names, ranges, export mechanism (Q1, 14) |
| R8 | Sub_id test: one link created through Get Link with a known value in each Sub_id input, at least one click on it, then the R1 and R4 reports covering that click, plus an order if one can be placed legitimately | The only way to answer Q5 and Q6 |

Handling: these files contain commercial data and possibly buyer-related fields. They must not
be committed. Keep them outside the repository; only derived, anonymised fixtures with invented
values may be committed later, after the real headers are known.

If the account has no orders yet, R1–R3 and R5 may be empty. An empty export with headers is
still useful for Q2; lifecycle and deduplication questions then stay open until real orders
exist.

## 11. Exit criteria

M4A.0 closes when each question in section 9 is answered with a reference to a real file, or
is recorded as unanswerable with the reason. Only then is the M4A schema designed.
