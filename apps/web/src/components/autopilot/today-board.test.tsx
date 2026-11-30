import type { PlanResponse, TodayCard } from "@affilio/shared-types";
import { describe, expect, it } from "vitest";

import {
  cardsForTab,
  dayLabel,
  formatTime,
  groupByDay,
  groupSkips,
  localDay,
  pickedFromCard,
} from "@/components/autopilot/today-board";

describe("localDay", () => {
  it("returns the day in the given time zone and shifts it", () => {
    const late = new Date("2026-11-27T20:30:00Z"); // 03:30 on the 28th in Hanoi
    expect(localDay(late, "Asia/Ho_Chi_Minh")).toBe("2026-11-28");
    expect(localDay(late, "UTC")).toBe("2026-11-27");
    expect(localDay(late, "Asia/Ho_Chi_Minh", 1)).toBe("2026-11-29");
    expect(localDay(new Date("2026-12-31T20:00:00Z"), "Asia/Ho_Chi_Minh", 1)).toBe("2027-01-02");
  });
});

describe("formatTime", () => {
  it("shows the time in the organization's zone", () => {
    expect(formatTime("2026-11-28T01:00:00Z", "Asia/Ho_Chi_Minh")).toBe("08:00");
    expect(formatTime(null, "UTC")).toBe("no time");
  });
});

describe("groupSkips", () => {
  it("groups skipped videos by reason, largest first", () => {
    const plan = {
      skipped: [
        { media_asset_id: "1", media_title: "A", reason: "no_product", detail: null },
        { media_asset_id: "2", media_title: "B", reason: "no_affiliate_link", detail: null },
        { media_asset_id: "3", media_title: "C", reason: "no_product", detail: null },
      ],
    } as unknown as PlanResponse;
    expect(groupSkips(plan)).toEqual([
      { reason: "no_product", titles: ["A", "C"] },
      { reason: "no_affiliate_link", titles: ["B"] },
    ]);
  });
});

describe("pickedFromCard", () => {
  it("lists each product once, in link order", () => {
    const card = {
      links: [
        { url: "https://s.shopee.vn/a", product_id: "1", product_name: "Áo" },
        { url: "https://s.shopee.vn/b", product_id: null, product_name: null },
        { url: "https://s.shopee.vn/c", product_id: "2", product_name: "Quần" },
        { url: "https://s.shopee.vn/d", product_id: "1", product_name: "Áo" },
      ],
    } as unknown as TodayCard;
    expect(pickedFromCard(card)).toEqual([
      { id: "1", name: "Áo" },
      { id: "2", name: "Quần" },
    ]);
  });
});

describe("groupByDay and dayLabel", () => {
  it("groups cards by planned day in order", () => {
    const card = (id: string, day: string) =>
      ({ planned_for: day, publication: { id } }) as unknown as TodayCard;
    const groups = groupByDay([
      card("a", "2026-12-02"),
      card("b", "2026-11-30"),
      card("c", "2026-12-02"),
    ]);
    expect(groups.map((g) => [g.day, g.cards.length])).toEqual([
      ["2026-11-30", 1],
      ["2026-12-02", 2],
    ]);
    expect(dayLabel("2026-11-30")).toBe("Mon 30/11");
  });
});

describe("cardsForTab", () => {
  const card = (id: string, status: string, at: string | null) =>
    ({ publication: { id, status, scheduled_at: at } }) as unknown as TodayCard;
  const cards = [
    card("late", "scheduled", "2026-12-01T10:00:00Z"),
    card("posted-old", "published", "2026-11-29T08:00:00Z"),
    card("soon", "ready_for_review", "2026-11-30T16:00:00Z"),
    card("posted-new", "published", "2026-11-30T08:00:00Z"),
    card("dropped", "cancelled", null),
  ];
  const ids = (tab: Parameters<typeof cardsForTab>[1]) =>
    cardsForTab(cards, tab).map((c) => c.publication.id);

  it("shows what is coming, soonest first; published and skipped apart, newest first", () => {
    expect(ids("upcoming")).toEqual(["soon", "late"]);
    expect(ids("published")).toEqual(["posted-new", "posted-old"]);
    expect(ids("skipped")).toEqual(["dropped"]);
  });
});
