import type { StudioCostDay, StudioCostSummary } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import {
  againstLastMonth,
  CostsCard,
  dayLabel,
  videoCount,
} from "@/components/settings/costs-card";

function days(costs: Record<string, [number, number]> = {}): StudioCostDay[] {
  return Array.from({ length: 30 }, (_, index) => {
    const day = new Date(Date.UTC(2026, 10, 15 + index)).toISOString().slice(0, 10);
    const [cost, videos] = costs[day] ?? [0, 0];
    return { day, cost_micro_usd: cost, videos };
  });
}

function summary(overrides: Partial<StudioCostSummary> = {}): StudioCostSummary {
  return {
    timezone: "Asia/Ho_Chi_Minh",
    today: "2026-12-14",
    today_micro_usd: 1_310_000,
    month_micro_usd: 2_640_000,
    previous_month_micro_usd: 410_000,
    month_videos: 12,
    month_average_micro_usd: 220_000,
    awaiting_approval: 0,
    limit_micro_usd: 200_000,
    stop_micro_usd: 5_000_000,
    days: days({ "2026-12-11": [330_000, 4], "2026-12-14": [1_310_000, 3] }),
    top: [
      {
        localization_id: "l1",
        title: "Forty-seven minutes",
        month_micro_usd: 1_090_000,
        total_micro_usd: 1_090_000,
        revision: 1,
        state: "ready",
      },
    ],
    ...overrides,
  };
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <CostsCard />
    </QueryClientProvider>,
  );
}

describe("cost words", () => {
  it("names days and counts plainly", () => {
    expect(dayLabel("2026-12-14")).toBe("14 Dec");
    expect(videoCount(1)).toBe("1 video");
    expect(videoCount(3)).toBe("3 videos");
    expect(againstLastMonth(summary())).toBe("$0.41 in all of last month");
    expect(againstLastMonth(summary({ previous_month_micro_usd: 0 }))).toBe("Nothing last month");
  });
});

describe("CostsCard", () => {
  beforeEach(() => apiFetch.mockReset());

  it("shows today, the month, the average and the dearest videos", async () => {
    apiFetch.mockResolvedValue(summary());
    renderCard();

    expect(await screen.findByText("A video, on average")).toBeInTheDocument();
    // Today's amount: on its tile, and in the table that says the bars in words.
    expect(screen.getAllByText("$1.31").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("$2.64")).toBeInTheDocument();
    expect(screen.getByText("$0.22")).toBeInTheDocument();
    expect(screen.getByText("12 videos this month")).toBeInTheDocument();
    expect(screen.getByText("Forty-seven minutes")).toBeInTheDocument();
    expect(screen.getByText("made again 1 time")).toBeInTheDocument();
    expect(
      screen.getByText(/more than \$0\.20 stops and asks first; none goes past \$5\.00/),
    ).toBeInTheDocument();
    expect(screen.getByText(/the provider's invoice is what is owed/)).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/studio/costs");
  });

  it("reads the day under the pointer, and today otherwise", async () => {
    apiFetch.mockResolvedValue(summary());
    renderCard();

    expect(await screen.findByText("14 Dec · $1.31 · 3 videos")).toBeInTheDocument();
    fireEvent.mouseEnter(screen.getByTitle("11 Dec: $0.33, 4 videos"));
    expect(screen.getByText("11 Dec · $0.33 · 4 videos")).toBeInTheDocument();
    // The same numbers as a table, for whoever cannot see the bars.
    expect(screen.getByRole("table", { name: "Cost a day" })).toBeInTheDocument();
  });

  it("says when videos wait for a yes, and when nothing was paid", async () => {
    apiFetch.mockResolvedValue(
      summary({
        awaiting_approval: 2,
        today_micro_usd: 0,
        month_micro_usd: 0,
        month_videos: 0,
        month_average_micro_usd: null,
        days: days(),
        top: [],
      }),
    );
    renderCard();

    expect(await screen.findByText("2 videos waiting for a yes on their cost")).toBeInTheDocument();
    expect(screen.getByText("No video paid for this month")).toBeInTheDocument();
    expect(screen.getByText("Nothing was paid for this month.")).toBeInTheDocument();
    expect(screen.getByText("–")).toBeInTheDocument(); // no average is not a zero
  });
});
