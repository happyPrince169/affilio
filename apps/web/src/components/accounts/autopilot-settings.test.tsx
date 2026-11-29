import { describe, expect, it } from "vitest";

import {
  NO_LINK_PLACEHOLDERS,
  unknownPlaceholders,
} from "@/components/accounts/autopilot-settings-dialog";
import { autopilotProductHint } from "@/components/products/linked-products-card";

describe("unknownPlaceholders", () => {
  it("accepts the documented placeholders", () => {
    expect(unknownPlaceholders("{product_name} – {price}đ {category} {hashtags}")).toEqual([]);
  });

  it("reports anything else", () => {
    expect(unknownPlaceholders("{name} {price} {}")).toEqual(["name", ""]);
  });
});

describe("autopilotProductHint", () => {
  it("explains why a video is skipped or usable", () => {
    expect(autopilotProductHint(0, false)).toMatch(/pick the product/);
    expect(autopilotProductHint(2, true)).toMatch(/more than one/);
    expect(autopilotProductHint(1, false)).toMatch(/no affiliate link/);
    expect(autopilotProductHint(1, true)).toMatch(/can plan/);
  });
});

describe("no-link caption placeholders (R1.8)", () => {
  it("allows only {title}", () => {
    expect(unknownPlaceholders("{title}\nXem thêm", NO_LINK_PLACEHOLDERS)).toEqual([]);
    expect(unknownPlaceholders("{title} {price}", NO_LINK_PLACEHOLDERS)).toEqual(["price"]);
  });
});
