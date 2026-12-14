import type { AiChoice, AiJob, AiJobs } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type * as ClientModule from "@/lib/api/client";

const apiFetch = vi.fn();
vi.mock("@/lib/api/client", async (importOriginal) => {
  const actual = await importOriginal<typeof ClientModule>();
  return { ...actual, apiFetch: (...args: unknown[]) => apiFetch(...args) };
});

import { AiModelsCard, choiceLabel } from "@/components/settings/ai-models-card";

const SONNET: AiChoice = {
  key: "anthropic:claude-sonnet-5-5",
  provider: "anthropic",
  model: "claude-sonnet-5-5",
  input_usd_per_million: 2,
  output_usd_per_million: 10,
  images: true,
};
const HAIKU: AiChoice = {
  key: "anthropic:claude-haiku-5-5",
  provider: "anthropic",
  model: "claude-haiku-5-5",
  input_usd_per_million: 0.1,
  output_usd_per_million: 0.5,
  images: true,
};

function job(overrides: Partial<AiJob>): AiJob {
  return {
    job: "cut",
    current: SONNET,
    is_default: true,
    default_key: SONNET.key,
    unavailable_key: null,
    choices: [SONNET, HAIKU],
    switchable: true,
    fixed_reason: null,
    ...overrides,
  };
}

function jobs(...list: AiJob[]): AiJobs {
  return { jobs: list };
}

function renderCard() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AiModelsCard />
    </QueryClientProvider>,
  );
}

describe("AiModelsCard", () => {
  beforeEach(() => apiFetch.mockReset());

  it("names a choice with its prices", () => {
    expect(choiceLabel(HAIKU)).toBe("claude-haiku-5-5 · $0.10 in / $0.50 out");
  });

  it("shows each job on the server's default and sends a change", async () => {
    apiFetch.mockResolvedValueOnce(jobs(job({})));
    renderCard();
    const select = (await screen.findByLabelText("Cuts of a long video")) as HTMLSelectElement;
    expect(select.value).toBe("");
    expect(screen.getByText(/Server default \(claude-sonnet-5-5/)).toBeTruthy();

    apiFetch.mockResolvedValueOnce(jobs(job({ current: HAIKU, is_default: false })));
    fireEvent.change(select, { target: { value: HAIKU.key } });
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(2));
    const [path, init] = apiFetch.mock.calls[1] as [string, RequestInit];
    expect(path).toMatch(/\/ai\/jobs\/cut$/);
    expect(init.method).toBe("PUT");
    expect(JSON.parse(String(init.body))).toEqual({ choice: HAIKU.key });
    await waitFor(() => expect(select.value).toBe(HAIKU.key));
  });

  it("goes back to the default with null", async () => {
    apiFetch.mockResolvedValueOnce(jobs(job({ current: HAIKU, is_default: false })));
    renderCard();
    const select = await screen.findByLabelText("Cuts of a long video");
    apiFetch.mockResolvedValueOnce(jobs(job({})));
    fireEvent.change(select, { target: { value: "" } });
    await waitFor(() => expect(apiFetch).toHaveBeenCalledTimes(2));
    const [, init] = apiFetch.mock.calls[1] as [string, RequestInit];
    expect(JSON.parse(String(init.body))).toEqual({ choice: null });
  });

  it("says why a job cannot be changed and when a choice is gone", async () => {
    apiFetch.mockResolvedValueOnce(
      jobs(
        job({ job: "script", switchable: false, fixed_reason: "worker_prices" }),
        job({ unavailable_key: "anthropic:gone" }),
      ),
    );
    renderCard();
    const script = (await screen.findByLabelText("Vietnamese script")) as HTMLSelectElement;
    expect(script.disabled).toBe(true);
    expect(screen.getByText(/Stays on the server's model for now/)).toBeTruthy();
    expect(screen.getByText(/anthropic:gone was chosen and is no longer offered/)).toBeTruthy();
  });

  it("says so when the server has no AI", async () => {
    apiFetch.mockResolvedValueOnce(jobs(job({ current: null, choices: [], default_key: null })));
    renderCard();
    expect(await screen.findByText("AI is not set up on this server.")).toBeTruthy();
  });
});
