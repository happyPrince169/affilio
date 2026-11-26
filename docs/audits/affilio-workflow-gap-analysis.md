# AFFILIO — End-to-End Workflow and Gap Analysis

- **Date:** 2026-11-26 · **Commit:** `1211cb6` · audit only
- See the [functional review](affilio-functional-review.md) and the
  [feature inventory](affilio-feature-inventory.md).

## 1. The 18-step workflow

"System link" says whether AFFILIO carries the result of the step into the next one, or a
person has to carry it.

| # | Step | Status | Where | System link to next step |
| --- | --- | --- | --- | --- |
| 1 | Discover products on Shopee | Test-verified (extension) | AffiScout, outside this repository | Yes |
| 2 | Score and shortlist candidates | Test-verified (extension) | AffiScore in AffiScout | **Broken link:** the score is not shown in AFFILIO |
| 3 | Send to AFFILIO | Live-verified | `products/ingest.py` | Yes |
| 4 | Register as `discovered` | Live-verified | `Product`, `ProductIngestBatch` | Yes |
| 5 | Review and shortlist | Test-verified | `products/lifecycle.py` | Manual, one product at a time |
| 6 | Request a sample purchase | Test-verified | `procurement.create_request` | Yes |
| 7 | Approve the purchase | Test-verified | `decide_request` | No budget or limit check |
| 8 | Place the order | Test-verified (record only) | `create_order` | A person orders on the platform |
| 9 | Receive the goods | Test-verified | `receive` | Yes, item can be linked to a job |
| 10 | Plan a production job | Test-verified | `production.create_job` | No brief or script |
| 11 | Film | Test-verified (status only) | `ProductionStatus` | — |
| 12 | Edit and upload | Test-verified | uploads, media scan | Yes |
| 13 | Export a publish-ready file | Test-verified | `worker/exporter.py` | Needs the `exports` profile running |
| 14 | Compose publication with caption and link | Test-verified | `publishing/service.py` | Link has no channel tracking id |
| 15 | Approve and schedule | Test-verified | approve, schedule routes | Yes |
| 16 | Publish | Assisted test-verified; Facebook API mock-tested only; others not implemented | `engine.py`, adapters | Depends on a person |
| 17 | Collect views, clicks, orders, commission | **Not implemented** | — | **Chain stops here** |
| 18 | Decide: scale winner, stop loser, reorder | Manual status change without data | `lifecycle.py` | No data to decide with |

**Reading the table.** "Test-verified" means automated tests cover the step; it is not proof
that the step works in daily operation. Only steps 3 and 4 are live-verified. Steps 5 to 15
exist as records and are covered by tests, with two intermittent test failures still
unresolved (functional review, section 2a). Step 16 works only when a person posts by hand. Steps 17 and 18 do not exist, so the loop never closes: the
system cannot tell which of its own products, videos or channels made money.

## 2. What blocks real daily operation

1. **No earnings data (step 17).** Without it, "winner" is an opinion.
2. **No attribution.** Affiliate links are not tagged per channel or publication, so even an
   imported commission report could not be split by video.
3. **Publishing depends on a person for every platform.** Facebook live publishing is built
   but switched off and unproven in production.
4. **No alerts.** Failures wait until someone looks.
5. **No daily work view.** Each role must open several pages to find what needs doing.
6. **Research signal is lost at the border.** Evidence and score sent by the extension are
   stored but never displayed.

## 3. Scale and reliability

| Topic | Today | At target scale |
| --- | --- | --- |
| Products | 5 in production | Hundreds; needs bulk actions and ranking |
| Publishing throughput | One publisher process; 30 Reels per day quota | Dozens of channels need per-channel pacing and several platforms |
| Human steps per video | About 8 screens across 5 pages | Needs a single work queue |
| Failure visibility | Logs and pages | Needs alerts |
| Data safety | Daily dump on the same NAS | Needs off-site copy and a rehearsed restore |
| Test stability | 2 intermittent failures in 3 runs | Needs a deterministic order for status events |

## 4. Business readiness against the target

The target of 1 billion VND per month in net commission is strategic. Nothing in the system
measures progress toward it. The quantities that would have to be visible, and are not:

| Needed measure | Available today |
| --- | --- |
| Commission earned per month | No |
| Commission per product, video, channel | No |
| Cost of samples per product | Yes, in purchase orders, not rolled up |
| Cost of production per video | No |
| Net profit | No |
| Videos published per day per channel | Yes, from publications |
| Conversion from view to click to order | No |
| Time from discovery to first publication | Derivable from timestamps, no report |

No financial result is stated in this audit because none is recorded.

## 5. Gap list

### P0 — blocks the business loop

| Gap | Why it matters |
| --- | --- |
| G1. No store or import for orders and commission | Nothing can be measured |
| G2. No attribution key linking a commission row to channel and publication (Sub_id is a candidate; its presence in reports is unproven) | Imported data could not be split |
| G3. No publishing path proven live end to end | Output volume rests on manual posting |

### P1 — needed for daily operation

| Gap | Why it matters |
| --- | --- |
| G4. No cost and profit roll-up per product | Cannot rank products by return |
| G5. Ingest evidence and score invisible in AFFILIO | Shortlisting ignores research |
| G6. No alerts | Silent failures |
| G7. Audit trail missing for procurement, production, product edits | Spending is not traceable to a user |
| G8. Unresolved intermittent API test failures (VI-1 status-event ordering, VI-2 NAS script test) | The suite cannot be trusted as a gate; VI-1 may also show history in the wrong order |

### P2 — efficiency

| Gap | Why it matters |
| --- | --- |
| G9. No per-role work queue | Time lost navigating |
| G10. No bulk product actions | Slow at hundreds of products |
| G11. No purchase budget or approval limit | Spending control |
| G12. Brief, script and hook library absent | Production quality depends on memory |
| G13. Restore not rehearsed, off-site copy unconfirmed | Recovery risk |

### P3 — later

| Gap | Why it matters |
| --- | --- |
| G14. API publishing for other platforms | Only where an official API is confirmed |
| G15. Video metrics from platform APIs | After commission data, which matters more |
| G16. Assistant (M5) | Needs data to work on |

## 6. Top five priorities

1. Import and store Shopee commission and order data (G1).
2. Establish whether an attribution key exists in Shopee's reports, then add it to links and publications (G2).
3. Prove one publishing path live and record the result (G3).
4. Profit per product from purchase cost and commission (G4).
5. Alerts for failures, plus showing research evidence on the product page (G6, G5).

## 7. Recommended next milestone

**M4A — Commission and performance import**, covering G1, G2 and the first report of G4.
Details are in section 9 of the functional review. It starts with
[M4A.0 data discovery](../milestones/M4A.0-data-discovery.md), which must be answered with real
Shopee files before any schema is designed.
