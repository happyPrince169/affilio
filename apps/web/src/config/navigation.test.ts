import { describe, expect, it } from "vitest";

import { activeMenuHref, findNavItem, navSection } from "@/config/navigation";

describe("navigation", () => {
  it("shows the workflow in five items", () => {
    expect(navSection("main").map((i) => i.title)).toEqual([
      "Today",
      "Products",
      "Videos",
      "Pages",
      "Settings",
    ]);
  });

  it("highlights the parent of a hidden screen", () => {
    expect(activeMenuHref("/purchases/orders/1")).toBe("/products");
    expect(activeMenuHref("/uploads")).toBe("/content");
    expect(activeMenuHref("/studio")).toBe("/content");
    expect(activeMenuHref("/reup")).toBe("/content");
    expect(activeMenuHref("/distribution/publications/abc")).toBe("/today");
    expect(activeMenuHref("/distribution/campaigns/abc")).toBe("/today");
    expect(activeMenuHref("/products/1")).toBe("/products");
  });

  it("matches the most specific item", () => {
    expect(findNavItem("/distribution/campaigns/abc")?.title).toBe("Campaigns");
    expect(findNavItem("/distribution/queue")?.title).toBe("Publishing");
    expect(findNavItem("/productsX")).toBeUndefined();
    expect(findNavItem("/overview")).toBeUndefined();
  });
});
