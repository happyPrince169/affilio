import { describe, expect, it } from "vitest";

import { findNavItem, navSection } from "@/config/navigation";

describe("navigation", () => {
  it("lists the daily work first, in order", () => {
    expect(navSection("daily").map((i) => i.title)).toEqual([
      "Today",
      "Exceptions",
      "Products",
      "Videos",
      "Pages",
      "Purchases",
      "Campaigns",
    ]);
  });

  it("keeps placeholders out of the menu", () => {
    const shown = [...navSection("daily"), ...navSection("more")].map((i) => i.href);
    expect(shown).not.toContain("/analytics");
    expect(shown).not.toContain("/assistant");
  });

  it("matches the most specific item", () => {
    expect(findNavItem("/distribution/campaigns/abc")?.title).toBe("Campaigns");
    expect(findNavItem("/distribution/queue")?.title).toBe("Distribution");
    expect(findNavItem("/today")?.title).toBe("Today");
    expect(findNavItem("/products/1")?.title).toBe("Products");
    expect(findNavItem("/analytics")?.title).toBe("Analytics");
    expect(findNavItem("/productsX")).toBeUndefined();
  });
});
