import type { ProductRemoval } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import { DeleteProducts, removalSummary } from "@/components/products/delete-products";

function show(ids: string[], onDone = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <DeleteProducts ids={ids} onDone={onDone} />
    </QueryClientProvider>,
  );
  return onDone;
}

describe("deleting products", () => {
  beforeEach(() => apiFetch.mockReset());

  it("says what was deleted and what was kept, with the reason", () => {
    const result: ProductRemoval = {
      deleted: ["a", "b"],
      kept: [
        { product_id: "c", name: "Áo polo", reason: "on_posts" },
        { product_id: "d", name: "Áo len", reason: "purchased" },
      ],
      not_found: [],
    };
    expect(removalSummary(result)).toBe(
      "2 deleted, 2 kept: Áo polo (its link is on a post) and 1 more",
    );
    expect(removalSummary({ deleted: ["a"], kept: [], not_found: [] })).toBe("1 deleted");
  });

  it("asks before it deletes, and nothing happens when the person keeps them", async () => {
    show(["a", "b"]);
    fireEvent.click(screen.getByRole("button", { name: /Delete 2/ }));
    expect(await screen.findByText("Delete 2 products for good?")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Keep them" }));
    await waitFor(() => expect(screen.queryByText("Delete 2 products for good?")).toBeNull());
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("deletes after a yes and leaves the kept ones selected", async () => {
    apiFetch.mockResolvedValue({
      deleted: ["a"],
      kept: [{ product_id: "b", name: "Áo polo", reason: "on_posts" }],
      not_found: [],
    });
    const onDone = show(["a", "b"]);
    fireEvent.click(screen.getByRole("button", { name: /Delete 2/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(onDone).toHaveBeenCalledWith(["b"]));
    const [url, init] = apiFetch.mock.calls[0] as [string, RequestInit];
    expect(url).toMatch(/\/autopilot\/products\/remove$/);
    expect(JSON.parse(String(init.body))).toEqual({ ids: ["a", "b"] });
  });

  it("cannot be pressed with nothing selected", () => {
    show([]);
    expect((screen.getByRole("button", { name: /Delete/ }) as HTMLButtonElement).disabled).toBe(
      true,
    );
  });
});
