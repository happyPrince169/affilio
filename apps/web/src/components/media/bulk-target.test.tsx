import type { MediaAssetSummary } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import { BulkReviewBar } from "@/components/media/bulk-review-bar";
import { MediaCard } from "@/components/media/media-card";

const asset = (id: string) =>
  ({
    id,
    title: `Video ${id}`,
    asset_kind: "final",
    status: "active",
    handoff_status: "pending_review",
    categories: [],
  }) as unknown as MediaAssetSummary;

function bar(selected: string[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <BulkReviewBar
        assets={[asset("1"), asset("2")]}
        selected={new Set(selected)}
        onSelect={() => undefined}
        onClose={() => undefined}
      />
    </QueryClientProvider>,
  );
}

describe("sending videos to a Page from the video list (R1E)", () => {
  beforeEach(() => apiFetch.mockReset());

  it("sends the chosen videos to the Page, or back to none of their own", async () => {
    apiFetch.mockImplementation(async (url: string, init?: RequestInit) =>
      init?.method
        ? { changed: 2 }
        : { pages: [{ id: "p1", name: "Shop Page" }], ai_available: true },
    );
    bar(["1", "2"]);
    const choose = (await screen.findByLabelText("Post 2 selected on")) as HTMLSelectElement;
    await waitFor(() => expect(choose.querySelectorAll("option")).toHaveLength(3));
    fireEvent.change(choose, { target: { value: "p1" } });
    await waitFor(() => expect(apiFetch.mock.calls.some(([, init]) => init?.method)).toBe(true));
    const [url, init] = apiFetch.mock.calls.find(([, i]) => i?.method) as [string, RequestInit];
    expect(url).toMatch(/\/studio\/videos\/target$/);
    expect(JSON.parse(String(init.body))).toEqual({ ids: ["1", "2"], account_id: "p1" });

    apiFetch.mockClear();
    fireEvent.change(choose, { target: { value: "none" } });
    await waitFor(() => expect(apiFetch.mock.calls.some(([, i]) => i?.method)).toBe(true));
    const [, cleared] = apiFetch.mock.calls.find(([, i]) => i?.method) as [string, RequestInit];
    expect(JSON.parse(String(cleared.body))).toEqual({ ids: ["1", "2"], account_id: null });
  });

  it("cannot be used with nothing selected, and is absent without Pages", async () => {
    apiFetch.mockResolvedValue({ pages: [{ id: "p1", name: "Shop Page" }], ai_available: false });
    const first = bar([]);
    const choose = (await screen.findByLabelText("Post 0 selected on")) as HTMLSelectElement;
    expect(choose.disabled).toBe(true);
    first.unmount();
    apiFetch.mockResolvedValue({ pages: [], ai_available: false });
    bar(["1"]);
    await waitFor(() => expect(apiFetch).toHaveBeenCalled());
    expect(screen.queryByLabelText("Post 1 selected on")).toBeNull();
  });

  it("shows on the card where a video will be posted", () => {
    render(
      <MediaCard
        asset={asset("1")}
        target={{ media_asset_id: "1", target: { id: "p1", name: "Shop Page" }, origin: "source" }}
      />,
    );
    expect(screen.getByText("→ Shop Page")).toBeTruthy();
    expect(screen.getByTitle("From the video it was made from")).toBeTruthy();
  });
});
