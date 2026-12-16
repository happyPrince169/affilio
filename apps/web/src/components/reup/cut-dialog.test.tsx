import type { StudioCutPart, StudioCutPlan, StudioLocalization } from "@affilio/shared-types";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (original) => ({
  ...(await original<object>()),
  apiFetch,
}));

import { makeQueryClient } from "@/components/providers/app-providers";
import { clock, cutButtonLabel, CutDialog } from "@/components/reup/cut-dialog";

const part = (change: Partial<StudioCutPart>): StudioCutPart => ({
  number: 1,
  start_ms: 0,
  end_ms: 70_000,
  duration_ms: 70_000,
  over_reel: false,
  first_line: 1,
  last_line: 3,
  lines: 3,
  title: "Tập một",
  first_text: "Mở đầu tập một",
  last_text: "Hết tập một",
  edit_id: null,
  edit_status: null,
  edit_progress: null,
  final_asset_id: null,
  ...change,
});

const plan = (change: Partial<StudioCutPlan> = {}): StudioCutPlan => ({
  id: "p1",
  localization_id: "l1",
  revision: 0,
  state: "proposed",
  auto: false,
  origin: "writer",
  note: null,
  error: null,
  line_count: 6,
  reel_ms: 90_000,
  cost_micro_usd: 30_000,
  parts: [
    part({}),
    part({
      number: 2,
      start_ms: 70_000,
      end_ms: 200_000,
      duration_ms: 130_000,
      over_reel: true,
      first_line: 4,
      last_line: 6,
      title: "Tập hai",
      first_text: "Mở đầu tập hai",
      last_text: "Hết tập hai",
    }),
  ],
  lines: [1, 2, 3, 4, 5, 6].map((n) => ({ number: n, start_ms: n * 30_000, text: `Câu ${n}` })),
  created_at: "2026-12-14T09:00:00Z",
  proposed_at: "2026-12-14T09:01:00Z",
  confirmed_at: null,
  finished_at: null,
  ...change,
});

const version = (cut: StudioLocalization["cut"]): StudioLocalization =>
  ({ id: "l1", source_title: "Fifteen episodes", cut }) as StudioLocalization;

function open(row: StudioLocalization) {
  return render(
    <QueryClientProvider client={makeQueryClient()}>
      <CutDialog row={row} onClose={() => undefined} />
    </QueryClientProvider>,
  );
}

const sent = (suffix: string) =>
  apiFetch.mock.calls
    .filter(([url, init]) => String(url).endsWith(suffix) && (init as RequestInit)?.body)
    .map(([, init]) => JSON.parse(String((init as RequestInit).body)) as unknown);

beforeEach(() => apiFetch.mockReset());

describe("cutting a long version", () => {
  it("says on the row where the cut stands", () => {
    const cut = { estimate_micro_usd: 1, plan_id: "p1", parts: 15, auto: false };
    expect(cutButtonLabel({ ...cut, plan_id: null, state: null, parts: 0 })).toBe("Cut into parts");
    expect(cutButtonLabel({ ...cut, state: "asked", parts: 0 })).toBe("Finding where to cut…");
    expect(cutButtonLabel({ ...cut, state: "proposed" })).toBe("Review 15 parts");
    expect(cutButtonLabel({ ...cut, state: "cutting" })).toBe("Cutting 15 parts…");
    expect(cutButtonLabel({ ...cut, state: "done", parts: 1 })).toBe("1 part made");
    expect(cutButtonLabel({ ...cut, state: "cancelled" })).toBe("Cut into parts");
    expect(clock(65_400)).toBe("1:05");
  });

  it("says what asking costs and asks, with or without looking first", async () => {
    apiFetch.mockResolvedValue(plan({ state: "asked", parts: [] }));
    open(
      version({ estimate_micro_usd: 90_000, plan_id: null, state: null, parts: 0, auto: false }),
    );

    expect(screen.getByText(/Reading costs about \$0\.09/)).toBeInTheDocument();
    expect(screen.getByText(/you look at the parts first/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /Cut without asking me/ }));
    expect(screen.getByText(/none is posted by itself/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Propose parts" }));

    await waitFor(() => expect(sent("/l1/cut")).toEqual([{ auto: true, again: false }]));
    expect(await screen.findByRole("status")).toHaveTextContent("Reading the script");
  });

  it("shows the parts, lets a person join and split, and cuts only on a yes", async () => {
    apiFetch.mockImplementation(async (_url: string, init?: RequestInit) =>
      init?.method === "POST" ? plan({ state: "cutting" }) : plan(),
    );
    open(
      version({ estimate_micro_usd: 1, plan_id: "p1", state: "proposed", parts: 2, auto: false }),
    );

    expect(await screen.findByDisplayValue("Tập một")).toBeInTheDocument();
    expect(screen.getByText(/2 parts proposed/)).toBeInTheDocument();
    expect(screen.getByText(/1 is longer than 1:30.*not posted as a Reel/)).toBeInTheDocument();
    expect(screen.getByText("2:10")).toBeInTheDocument();
    expect(screen.getByText("“Mở đầu tập hai”")).toBeInTheDocument();
    expect(sent("/confirm")).toEqual([]);

    // Join: part 2 no longer begins anywhere.
    fireEvent.click(screen.getByRole("button", { name: "Join with part 1" }));
    await waitFor(() =>
      expect(sent("/p1/parts")).toEqual([{ parts: [{ first_line: 1, title: "Tập một" }] }]),
    );

    // Split part 1 at its third line.
    fireEvent.click(screen.getAllByRole("button", { name: "Split" })[0] as HTMLElement);
    fireEvent.click(await screen.findByRole("button", { name: /Câu 3/ }));
    await waitFor(() =>
      expect(sent("/p1/parts")[1]).toEqual({
        parts: [
          { first_line: 1, title: "Tập một" },
          { first_line: 3, title: "" },
          { first_line: 4, title: "Tập hai" },
        ],
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Cut into 2 parts" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/v1/studio/cuts/p1/confirm", { method: "POST" }),
    );
    expect(await screen.findByText(/The parts are being made/)).toBeInTheDocument();
  });

  it("shows how the parts are coming along, and offers the failed ones again", async () => {
    apiFetch.mockResolvedValue(
      plan({
        state: "failed",
        error: "1 of 2 parts were not made",
        parts: [
          part({ edit_status: "succeeded" }),
          part({ number: 2, first_line: 4, last_line: 6, title: "Tập hai", edit_status: "failed" }),
        ],
      }),
    );
    open(version({ estimate_micro_usd: 1, plan_id: "p1", state: "failed", parts: 2, auto: false }));

    expect(await screen.findByText("1 of 2 parts were not made")).toBeInTheDocument();
    expect(screen.getByText("Made")).toBeInTheDocument();
    expect(screen.getByText("Failed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Join|Split/ })).toBeNull(); // no longer a draft
    fireEvent.click(screen.getByRole("button", { name: "Try the failed parts again" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/api/v1/studio/cuts/p1/retry", { method: "POST" }),
    );
  });
});
