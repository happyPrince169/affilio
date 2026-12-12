import type { StorageReport, StorageVolume } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import {
  basisText,
  runwayLevel,
  runwayText,
  StorageCard,
} from "@/components/settings/storage-card";

const TB = 1024 ** 4;

function volume(overrides: Partial<StorageVolume> = {}): StorageVolume {
  return {
    root_keys: ["originals", "finals"],
    total_bytes: 20 * TB,
    free_bytes: 11 * TB,
    measured_growth_bytes: null,
    history_days: 0,
    tracked_intake_bytes: 0,
    runway_months: null,
    runway_basis: null,
    ...overrides,
  };
}

function report(overrides: Partial<StorageReport> = {}): StorageReport {
  return {
    measured_at: "2026-12-12T10:00:00Z",
    window_days: 30,
    volumes: [volume()],
    roots: [],
    intake_days: [],
    ...overrides,
  };
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <StorageCard />
    </QueryClientProvider>,
  );
}

describe("runway", () => {
  it("is graded by the limits of ADR 0025", () => {
    expect(runwayLevel(null)).toBe("unknown");
    expect(runwayLevel(0.9)).toBe("critical");
    expect(runwayLevel(1)).toBe("warning");
    expect(runwayLevel(2.9)).toBe("warning");
    expect(runwayLevel(3)).toBe("ok");
  });

  it("never states months when the volume is not filling", () => {
    expect(runwayText(volume())).toBe("Not filling at the moment");
    expect(runwayText(volume({ runway_months: 4.5 }))).toBe("About 4.5 months left");
    expect(runwayText(volume({ runway_months: 900 }))).toBe("More than 10 years left");
  });

  it("says whether the rate was measured or estimated", () => {
    expect(
      basisText(
        volume({ runway_basis: "measured", measured_growth_bytes: TB, history_days: 12 }),
        30,
      ),
    ).toContain("Measured: the volume grew by 1.0 TB per 30 days (from 12 days of samples)");
    expect(
      basisText(volume({ runway_basis: "tracked", tracked_intake_bytes: TB, history_days: 2 }), 30),
    ).toContain("Estimate: 1.0 TB indexed by AFFILIO");
    expect(basisText(volume(), 30)).toContain("no samples yet");
    expect(basisText(volume({ measured_growth_bytes: -5, history_days: 20 }), 30)).toContain(
      "did not grow",
    );
  });
});

describe("StorageCard", () => {
  beforeEach(() => apiFetch.mockReset());

  it("shows free space, runway and intake days", async () => {
    apiFetch.mockResolvedValue(
      report({
        volumes: [
          volume({ runway_months: 2.5, runway_basis: "tracked", tracked_intake_bytes: 4 * TB }),
        ],
        roots: [
          {
            key: "originals",
            name: "Original videos",
            configured: true,
            measured: true,
            tracked_files: 120,
            tracked_bytes: 8 * TB,
            tracked_intake_bytes: 4 * TB,
          },
          {
            key: "proxies",
            name: "Proxy videos",
            configured: true,
            measured: false,
            tracked_files: 0,
            tracked_bytes: 0,
            tracked_intake_bytes: 0,
          },
        ],
        intake_days: [{ day: "2026-12-10", files: 40, added_bytes: TB }],
      }),
    );
    renderCard();

    expect(await screen.findByText("About 2.5 months left")).toBeInTheDocument();
    expect(screen.getByText(/11 TB free of 20 TB \(45% used\)/)).toBeInTheDocument();
    expect(screen.getByText("Original videos")).toBeInTheDocument();
    expect(screen.getByText(/Not measured.*proxies/)).toBeInTheDocument();
    expect(screen.getByText("2026-12-10")).toBeInTheDocument();
    expect(apiFetch).toHaveBeenCalledWith("/api/v1/media/storage");
  });

  it("says so when nothing can be measured", async () => {
    apiFetch.mockResolvedValue(report({ volumes: [] }));
    renderCard();

    expect(await screen.findByText("No volume could be measured")).toBeInTheDocument();
    expect(screen.getByText(/No originals indexed/)).toBeInTheDocument();
  });
});
