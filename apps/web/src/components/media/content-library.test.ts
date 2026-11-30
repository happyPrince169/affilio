import { describe, expect, it } from "vitest";

import { parseFilters, serializeFilters } from "@/components/media/content-library";

describe("Videos tabs in the URL", () => {
  it("opens on Library, and keeps Published and All in the address", () => {
    expect(parseFilters(new URLSearchParams("")).view).toBe("library");
    expect(parseFilters(new URLSearchParams("view=published")).view).toBe("published");
    expect(parseFilters(new URLSearchParams("view=all")).view).toBeUndefined();
    expect(serializeFilters({ view: "library" })).toBe("");
    expect(serializeFilters({ view: "published" })).toBe("?view=published");
    expect(serializeFilters({})).toBe("?view=all");
  });
});
