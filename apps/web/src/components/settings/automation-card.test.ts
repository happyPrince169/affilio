import { describe, expect, it } from "vitest";

import { switchState } from "@/components/settings/automation-card";

describe("switchState", () => {
  it("is on only when Settings and the server cap both allow it", () => {
    expect(switchState(true, true)).toBe("On");
    expect(switchState(true, false)).toBe("On, blocked by server");
    expect(switchState(false, true)).toBe("Off");
    expect(switchState(false, false)).toBe("Off");
  });
});
