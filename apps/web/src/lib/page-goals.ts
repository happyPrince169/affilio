import type { PageGoal } from "@affilio/shared-types";

/** What a Page is run for (P1). The words people see for each. */
export const PAGE_GOAL_LABELS: Record<PageGoal, { name: string; hint: string }> = {
  affiliate_sales: { name: "Affiliate sales", hint: "Clicks and orders through affiliate links" },
  grow_audience: { name: "Grow the audience", hint: "Followers and reach" },
  engagement: { name: "Engagement", hint: "Keep a community talking" },
  brand: { name: "Brand", hint: "Build a name" },
};
