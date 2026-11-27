import { describe, expect, it } from "vitest";

import { relative } from "@/components/autopilot/exceptions-view";

describe("relative", () => {
  const now = Date.parse("2026-11-28T10:00:00Z");
  it("speaks in minutes, hours or days", () => {
    expect(relative("2026-11-28T09:48:00Z", now)).toBe("12 min ago");
    expect(relative("2026-11-28T13:00:00Z", now)).toBe("in 3 h");
    expect(relative("2026-11-25T10:00:00Z", now)).toBe("3 d ago");
    expect(relative(null, now)).toBeNull();
  });
});
