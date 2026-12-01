import type { StudioRights } from "@affilio/shared-types";
import { describe, expect, it } from "vitest";

import { rightsState } from "@/components/studio/manage-panel";
import { frameAt, secondsInside, timecode } from "@/components/studio/shared";

describe("frames and player time", () => {
  it.each([
    [30, 1],
    [50, 1],
    [30000, 1001],
    [24000, 1001],
  ])("round-trips every frame at %d/%d", (num, den) => {
    for (const frame of [0, 1, 29, 30, 1799, 107_891])
      expect(frameAt(secondsInside(frame, num, den), num, den)).toBe(frame);
  });

  it("reads a frame boundary as the frame that starts there", () => {
    expect(frameAt((90 * 1001) / 30000, 30000, 1001)).toBe(90);
  });

  it("shows minutes, seconds and frames", () => {
    expect(timecode(0, 50, 1)).toBe("0:00.00");
    expect(timecode(3149, 50, 1)).toBe("1:02.49");
    expect(timecode(30, 30000, 1001)).toBe("0:01.00");
  });
});

describe("rightsState", () => {
  const now = new Date("2026-12-01T00:00:00Z");
  const rights = { revoked_at: null, starts_at: null, expires_at: null } as StudioRights;
  it("reports what the rights are worth today", () => {
    expect(rightsState(rights, now)).toBe("Valid");
    expect(rightsState({ ...rights, expires_at: "2026-11-30T00:00:00Z" }, now)).toBe("Expired");
    expect(rightsState({ ...rights, starts_at: "2026-12-02T00:00:00Z" }, now)).toBe("Not started");
    expect(rightsState({ ...rights, revoked_at: "2026-11-01T00:00:00Z" }, now)).toBe("Revoked");
  });
});
