import { describe, expect, it } from "vitest";

import type { ExceptionItem } from "@affilio/shared-types";

import { relative, unseenCount } from "@/components/autopilot/exceptions-view";

describe("relative", () => {
  const now = Date.parse("2026-11-28T10:00:00Z");
  it("speaks in minutes, hours or days", () => {
    expect(relative("2026-11-28T09:48:00Z", now)).toBe("12 min ago");
    expect(relative("2026-11-28T13:00:00Z", now)).toBe("in 3 h");
    expect(relative("2026-11-25T10:00:00Z", now)).toBe("3 d ago");
    expect(relative(null, now)).toBeNull();
  });
});

describe("unseenCount", () => {
  const item = (ref_id: string, severity: ExceptionItem["severity"]) =>
    ({ kind: "approval", ref_id, severity }) as ExceptionItem;
  const items = [item("a", "info"), item("b", "info"), item("c", "warning"), item("d", "critical")];

  it("counts every reminder until the bell was opened", () => {
    expect(unseenCount(items, [])).toBe(4);
  });
  it("stops counting reminders that were seen, never what needs action", () => {
    expect(unseenCount(items, ["approval:a", "approval:b", "approval:c", "approval:d"])).toBe(2);
    expect(unseenCount(items, ["approval:a"])).toBe(3); // a new reminder is counted
  });
});
