import type { HandoffBulkResult, MediaAssetSummary } from "@affilio/shared-types";
import { describe, expect, it } from "vitest";

import { pendingOnPage, summarizeResults } from "@/components/media/bulk-review-bar";

const asset = (id: string, extra: Partial<MediaAssetSummary>) =>
  ({
    id,
    asset_kind: "final",
    status: "active",
    handoff_status: "pending_review",
    ...extra,
  }) as MediaAssetSummary;

describe("pendingOnPage", () => {
  it("picks active finals still waiting for review", () => {
    const page = [
      asset("a", {}),
      asset("b", { handoff_status: "approved" }),
      asset("c", { asset_kind: "footage", handoff_status: null }),
      asset("d", { status: "missing" }),
    ];
    expect(pendingOnPage(page)).toEqual(["a"]);
  });
});

describe("summarizeResults", () => {
  const r = (ok: boolean, error: string | null = null) =>
    ({ asset_id: "x", ok, status: ok ? "approved" : null, error }) as HandoffBulkResult;
  it("counts successes and names the first failure", () => {
    expect(summarizeResults([r(true), r(true)], "approved")).toBe("2 approved");
    expect(summarizeResults([r(true), r(false, "Asset not found")], "approved")).toBe(
      "1 approved, 1 not: Asset not found",
    );
  });
});
