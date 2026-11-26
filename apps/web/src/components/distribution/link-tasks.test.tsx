import type { LinkDelivery, LinkWorkQueue } from "@affilio/shared-types";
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
vi.mock("@/components/auth/auth-provider", () => ({
  useAuth: () => ({ can: () => true }),
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/distribution/link-tasks" }));

import { LinkTasks, minutesToDeadline } from "@/components/distribution/link-tasks";

function delivery(overrides: Partial<LinkDelivery> = {}): LinkDelivery {
  const now = Date.now();
  return {
    id: "d-1",
    job_id: "job-1",
    social_account_id: "acc-1",
    is_mock: true,
    page_name: "Deals Page",
    reel_url: "https://www.facebook.com/reel/1",
    reel_published_at: new Date(now - 600_000).toISOString(),
    product: { id: "p-1", name: "Mini fan", platform: "shopee", platform_product_id: "1_2" },
    affiliate_url: "https://s.shopee.vn/AbC",
    expected_comment: "Mua ngay\nhttps://s.shopee.vn/AbC",
    placement: "first_comment",
    pin_if_supported: true,
    link_status: "link_incomplete",
    request_status: "rejected",
    verification: "not_verified",
    pin_status: "pending",
    caption_verified: null,
    target_strategy: "video_id",
    target_object_id: "v-1",
    comment_id: null,
    comment_url: null,
    send_count: 1,
    posted_at: null,
    verified_at: null,
    failure_code: "permission_denied",
    failure_reason: "Requires pages_manage_engagement",
    exception_kind: "permission_failure",
    exception_opened_at: new Date(now - 60_000).toISOString(),
    sla_due_at: new Date(now + 14 * 60_000).toISOString(),
    sla_overdue: false,
    automation_deadline_at: new Date(now - 300_000).toISOString(),
    automation_stalled: false,
    retry_eligible: true,
    retry_requires_confirmation: false,
    retry_blocked_reason: null,
    resolved_at: null,
    resolved_by_label: null,
    resolution_note: null,
    ...overrides,
  };
}

function queue(items: LinkDelivery[], enabled = true): LinkWorkQueue {
  return {
    automation_enabled: enabled,
    automation_budget_seconds: 300,
    sla_seconds: 900,
    target_strategy: "video_id",
    pinning_supported: false,
    items,
  };
}

function renderTasks() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LinkTasks />
    </QueryClientProvider>,
  );
}

describe("LinkTasks", () => {
  beforeEach(() => apiFetch.mockReset());

  it("shows what the operator needs to finish a task", async () => {
    apiFetch.mockResolvedValue(queue([delivery()]));
    renderTasks();
    expect(await screen.findByText("Deals Page")).toBeInTheDocument();
    expect(screen.getByText("Permission problem")).toBeInTheDocument();
    expect(screen.getByText("Mini fan")).toBeInTheDocument();
    expect(screen.getByText("https://s.shopee.vn/AbC")).toBeInTheDocument();
    expect(screen.getByText(/Requires pages_manage_engagement/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open Reel/ })).toHaveAttribute(
      "href",
      "https://www.facebook.com/reel/1",
    );
    expect(screen.getByRole("button", { name: /Copy comment/ })).toBeEnabled();
    expect(screen.getByText(/Due in 14 min/)).toBeInTheDocument();
    // No claim of notifications, and pinning is stated as manual.
    expect(screen.getByText(/sends no notification/)).toBeInTheDocument();
  });

  it("requires the operator to confirm before retrying an uncertain outcome", async () => {
    apiFetch.mockResolvedValue(
      queue([
        delivery({
          exception_kind: "reconciliation_required",
          failure_code: "comment_outcome_unknown",
          request_status: "unknown",
          retry_requires_confirmation: true,
        }),
      ]),
    );
    renderTasks();
    const retry = await screen.findByRole("button", { name: /Retry automatically/ });
    expect(retry).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox"));
    expect(retry).toBeEnabled();
    await userEvent.click(retry);
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("/link-deliveries/d-1/retry"),
        expect.objectContaining({ body: JSON.stringify({ confirm_no_comment: true }) }),
      ),
    );
  });

  it("offers no retry when automation cannot fix the task", async () => {
    apiFetch.mockResolvedValue(
      queue([
        delivery({
          affiliate_url: null,
          expected_comment: null,
          failure_code: "missing_affiliate_link",
          exception_kind: "link_incomplete",
          retry_eligible: false,
          retry_blocked_reason: "Automation cannot fix this; complete it manually",
        }),
      ]),
    );
    renderTasks();
    expect(await screen.findByText(/complete it manually/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Retry automatically/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Copy comment/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /I posted it manually/ })).toBeEnabled();
  });

  it("says plainly when automation is off", async () => {
    apiFetch.mockResolvedValue(queue([], false));
    renderTasks();
    expect(await screen.findByText("Comment automation is switched off")).toBeInTheDocument();
    expect(screen.getByText("No link needs attention.")).toBeInTheDocument();
  });
});

describe("minutesToDeadline", () => {
  it("is negative once the deadline has passed", () => {
    const now = Date.parse("2026-11-26T10:00:00Z");
    expect(minutesToDeadline(delivery({ sla_due_at: "2026-11-26T09:50:00Z" }), now)).toBe(-10);
    expect(minutesToDeadline(delivery({ sla_due_at: null }), now)).toBeNull();
  });
});
