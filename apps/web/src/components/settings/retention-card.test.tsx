import type { RetentionCandidate, RetentionCandidatesPage } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import { RetentionCard } from "@/components/settings/retention-card";
import { candidatesExportUrl } from "@/lib/api/retention";

const GB = 1024 ** 3;

function candidate(overrides: Partial<RetentionCandidate> = {}): RetentionCandidate {
  return {
    variant_id: "v1",
    asset_id: "a1",
    title: "Shoot 12 take 3",
    root_key: "originals",
    relative_path: "2026-05/take3.mov",
    size_bytes: 4 * GB,
    kind: "original_unused",
    reference_at: "2026-05-02T08:00:00Z",
    due_at: "2026-10-29T08:00:00Z",
    ...overrides,
  };
}

function report(overrides: Partial<RetentionCandidatesPage> = {}): RetentionCandidatesPage {
  return {
    generated_at: "2026-12-13T09:00:00Z",
    summary: {
      files: 1,
      size_bytes: 4 * GB,
      by_class: [
        { kind: "original_published", window_days: 90, files: 0, size_bytes: 0 },
        { kind: "original_unused", window_days: 180, files: 1, size_bytes: 4 * GB },
        { kind: "source_used", window_days: 30, files: 0, size_bytes: 0 },
        { kind: "source_unused", window_days: 90, files: 0, size_bytes: 0 },
      ],
      held: [{ reason: "final_not_published", files: 2, size_bytes: 9 * GB }],
    },
    items: [candidate()],
    page: 1,
    page_size: 25,
    total: 1,
    total_pages: 1,
    ...overrides,
  };
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <RetentionCard />
    </QueryClientProvider>,
  );
}

describe("RetentionCard", () => {
  beforeEach(() => apiFetch.mockReset());

  it("shows what is due, what is kept back and why", async () => {
    apiFetch.mockResolvedValue(report());
    renderCard();

    expect(await screen.findByText("are due in all.")).toBeInTheDocument();
    expect(screen.getAllByText("1 file · 4.0 GB")).toHaveLength(2);
    expect(screen.getByText("2 files · 9.0 GB")).toBeInTheDocument();
    expect(
      screen.getByText("180 days after the shoot, or after AFFILIO first indexed them"),
    ).toBeInTheDocument();
    expect(screen.getByText("A video made from them is not published yet")).toBeInTheDocument();
    expect(screen.getByText("originals/2026-05/take3.mov")).toBeInTheDocument();
    expect(screen.getByText("2026-10-29")).toBeInTheDocument();
    expect(screen.getByText(/Footage edited outside AFFILIO/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Download the list/ })).toHaveAttribute(
      "href",
      "/api/v1/retention/candidates/export",
    );
    expect(screen.queryByRole("button", { name: /delete|remove/i })).not.toBeInTheDocument();
  });

  it("filters by class and asks the server for it", async () => {
    apiFetch.mockResolvedValue(report());
    renderCard();
    await screen.findByText("are due in all.");

    await userEvent.click(screen.getByRole("button", { name: /Reup sources of approved videos/ }));

    await waitFor(() =>
      expect(apiFetch).toHaveBeenLastCalledWith(
        "/api/v1/retention/candidates?page=1&page_size=25&kind=source_used",
      ),
    );
    expect(candidatesExportUrl("source_used")).toBe(
      "/api/v1/retention/candidates/export?kind=source_used",
    );
  });

  it("says so when nothing is due", async () => {
    apiFetch.mockResolvedValue(
      report({
        items: [],
        total: 0,
        total_pages: 0,
        summary: { ...report().summary, files: 0, size_bytes: 0 },
      }),
    );
    renderCard();

    expect(await screen.findByText("Nothing is due.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Download/ })).not.toBeInTheDocument();
  });
});
