import type {
  ReupDashboard,
  ReupFinalUsage,
  ReupSource,
  UploadOptions,
} from "@affilio/shared-types";
import { QueryClientProvider, useMutation } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const role = vi.hoisted(() => ({ edit: true }));
vi.mock("@/lib/api/client", async (original) => ({
  ...(await original<object>()),
  apiFetch,
}));
vi.mock("@/lib/api/uploads", async (original) => ({
  ...(await original<object>()),
  uploadChunk: async (_id: string, offset: number, chunk: Blob) => ({
    committed_offset: offset + chunk.size,
  }),
}));
vi.mock("@/lib/uploads/sha256", () => ({ sha256Hex: async () => "0".repeat(64) }));
vi.mock("@/components/auth/auth-provider", () => ({
  useAuth: () => ({ can: () => role.edit }),
}));

import { makeQueryClient } from "@/components/providers/app-providers";
import { FinalUploadDialog } from "@/components/reup/final-upload-dialog";
import { LineageDialog } from "@/components/reup/lineage-dialog";
import { Overview } from "@/components/reup/overview";
import { useFinalUpload } from "@/components/reup/use-final-upload";
import { progressOf } from "@/components/reup/use-transfers";
import { UsageConfirmHost } from "@/components/reup/usage-confirm";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ApiError } from "@/lib/api/client";
import { usageFinalOf } from "@/lib/usage-prompt";

const FP = "f".repeat(64);
const usage = (change: Partial<ReupFinalUsage> = {}): ReupFinalUsage => ({
  media_asset_id: "final",
  lineage_fingerprint: FP,
  sources: [
    { media_asset_id: "a", title: "Clip A", source_class: "third_party", method: "declared" },
    { media_asset_id: "b", title: "Clip B", source_class: "owned", method: "declared" },
    { media_asset_id: "m", title: "Same file", source_class: "unknown", method: "content_match" },
  ],
  confirmation_required: true,
  confirmation: null,
  blocked_code: "usage_confirmation_required",
  blocked_reason: "confirm",
  statement: "I confirm that I have verified the necessary usage permissions outside AFFILIO.",
  ...change,
});
const blocked = () =>
  new ApiError(
    409,
    {
      code: "usage_confirmation_required",
      message: "An operator must confirm",
      request_id: null,
      details: { media_asset_id: "final" },
    } as never,
    "",
  );

let calls: { url: string; method: string; body: Record<string, unknown> }[] = [];
function serve(reply: (url: string, method: string) => unknown) {
  calls = [];
  apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({
      url,
      method,
      body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {},
    });
    return reply(url, method);
  });
}
const posted = (part: string) => calls.filter((c) => c.method !== "GET" && c.url.includes(part));
function wrap() {
  const client = makeQueryClient();
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  };
}

beforeEach(() => {
  role.edit = true;
  apiFetch.mockReset();
});

describe("usage confirmation", () => {
  it("recognises the refusal and the video it is about", () => {
    expect(usageFinalOf(blocked())).toBe("final");
    expect(usageFinalOf(new Error("x"))).toBeNull();
  });

  it("asks once, then runs the refused action again by itself", async () => {
    let approvals = 0;
    serve((url, method) => {
      if (url.endsWith("/confirmation")) return usage({ blocked_code: null });
      if (method === "GET") return usage();
      return null;
    });
    const approve = vi.fn(async () => {
      approvals += 1;
      if (approvals === 1) throw blocked();
      return "approved";
    });
    const Wrapper = wrap();
    function Approve() {
      const m = useMutation({ mutationFn: approve });
      return (
        <>
          <button onClick={() => m.mutate(undefined)}>Approve</button>
          <span>{m.data ?? m.status}</span>
        </>
      );
    }
    render(
      <Wrapper>
        <Approve />
        <UsageConfirmHost />
      </Wrapper>,
    );
    fireEvent.click(screen.getByText("Approve"));
    expect(await screen.findByText("Confirm source usage")).toBeTruthy();
    expect(await screen.findByText("Clip A")).toBeTruthy();
    expect(screen.queryByText("Clip B")).toBeNull(); // owned: nothing to confirm about it
    fireEvent.change(screen.getByLabelText("Used for"), { target: { value: "paid_ads" } });
    fireEvent.click(screen.getByRole("button", { name: "I confirm" }));
    await waitFor(() => expect(screen.getByText("approved")).toBeTruthy());
    expect(posted("/confirmation")[0]?.body).toEqual({
      expected_fingerprint: FP,
      usage_context: "paid_ads",
      accept_statement: true,
    });
    expect(approve).toHaveBeenCalledTimes(2);
  });

  it("lets a viewer read but not confirm", async () => {
    role.edit = false;
    serve((url) =>
      url.includes("/dashboard")
        ? ({
            sources_ready: 3,
            sources_unclassified: 0,
            projects: [],
            attention: [
              { final_id: "final", title: "Edit 1", state: "needs_confirmation", message: "x" },
            ],
            attention_total: 1,
            failed_imports: 2,
            retryable_imports: 1,
            failed_sources: 0,
            failed_uploads: 0,
          } satisfies ReupDashboard)
        : usage(),
    );
    const Wrapper = wrap();
    render(
      <Wrapper>
        <Dialog open>
          <DialogContent>
            <Overview workspaceId="w" onLibrary={vi.fn()} onProject={vi.fn()} />
          </DialogContent>
        </Dialog>
      </Wrapper>,
    );
    expect(await screen.findByText("Edit 1")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    expect(screen.getByText("2 imports failed")).toBeTruthy();
  });
});

describe("lineage correction", () => {
  const dialog = () => {
    const done = vi.fn();
    serve((url, method) => (method === "GET" ? usage() : usage()));
    const Wrapper = wrap();
    render(
      <Wrapper>
        <Dialog open>
          <DialogContent>
            <LineageDialog
              finalId="final"
              candidates={[{ media_asset_id: "c", title: "Clip C", source_class: "owned" }]}
              onDone={done}
            />
          </DialogContent>
        </Dialog>
      </Wrapper>,
    );
    return done;
  };

  it("adds without questions", async () => {
    const done = dialog();
    fireEvent.click(await screen.findByLabelText("Clip C"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(posted("/sources")[0]?.body).toEqual({
      source_asset_ids: ["a", "b", "m", "c"],
      expected_fingerprint: FP,
    });
  });

  it("asks why a source is removed and never lets a matched copy go", async () => {
    const done = dialog();
    expect((await screen.findByLabelText("Same file")).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByLabelText("Clip A"));
    const save = screen.getByRole("button", { name: "Save" });
    expect(save.hasAttribute("disabled")).toBe(true);
    fireEvent.change(screen.getByLabelText("Why remove it?"), {
      target: { value: "Not in the cut" },
    });
    fireEvent.click(save);
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(posted("/sources")[0]?.body).toEqual({
      source_asset_ids: ["b", "m"],
      expected_fingerprint: FP,
      reason: "Not in the cut",
    });
  });
});

describe("final upload from a project", () => {
  const options: UploadOptions = {
    facets_enabled: true,
    can_submit_for_others: false,
    owners: [{ id: "o", slug: "hang", name: "Hang" }],
    product_categories: [{ id: "p", slug: "m", name: "Men" }],
    content_types: [
      { id: "c1", slug: "r", name: "Review" },
      { id: "c2", slug: "t", name: "Try-on" },
    ],
    allowed_extensions: [".mp4"],
    limits: {} as UploadOptions["limits"],
  };
  const sources = [
    { id: "s1", title: "Clip A", source_class: "third_party" },
    { id: "s2", title: "Clip B", source_class: "owned" },
  ] as ReupSource[];

  it("ticks the project's sources and only asks what has more than one answer", async () => {
    serve(() => options);
    const start = vi.fn();
    const Wrapper = wrap();
    render(
      <Wrapper>
        <Dialog open>
          <DialogContent>
            <FinalUploadDialog sources={sources} onStart={start} />
          </DialogContent>
        </Dialog>
      </Wrapper>,
    );
    fireEvent.change(await screen.findByLabelText("Video files"), {
      target: { files: [new File(["abcd"], "edit.mp4")] },
    });
    expect(screen.queryByLabelText("Production owner")).toBeNull();
    const upload = screen.getByRole("button", { name: "Upload video" });
    expect(upload.hasAttribute("disabled")).toBe(true); // content type still open
    fireEvent.change(screen.getByLabelText("Content type"), { target: { value: "c2" } });
    fireEvent.click(screen.getByLabelText("Clip B"));
    fireEvent.click(upload);
    expect(start.mock.calls[0]?.[1]).toEqual({
      production_owner_category_id: "o",
      product_category_id: "p",
      content_type_id: "c2",
      source_ids: ["s1"],
    });
    fireEvent.click(screen.getByLabelText("Clip A"));
    expect(upload.hasAttribute("disabled")).toBe(true); // a project video has a source
  });

  it("offers the category the project's sources were filed under (R1D)", async () => {
    serve(() => ({
      ...options,
      product_categories: [
        { id: "p", slug: "m", name: "Men" },
        { id: "p2", slug: "f", name: "Fitness" },
      ],
    }));
    const filed = sources.map((s) => ({ ...s, category: { id: "p2", name: "Fitness" } }));
    const Wrapper = wrap();
    render(
      <Wrapper>
        <Dialog open>
          <DialogContent>
            <FinalUploadDialog sources={filed as ReupSource[]} onStart={vi.fn()} />
          </DialogContent>
        </Dialog>
      </Wrapper>,
    );
    const choice = (await screen.findByLabelText("Product category")) as HTMLSelectElement;
    expect(choice.value).toBe("p2"); // still a choice the editor can change
  });

  it("a tie between the sources' categories offers nothing", async () => {
    window.localStorage.clear(); // nothing remembered from an earlier upload either
    serve(() => ({
      ...options,
      product_categories: [
        { id: "p", slug: "m", name: "Men" },
        { id: "p2", slug: "f", name: "Fitness" },
      ],
    }));
    const split = [
      { ...sources[0], category: { id: "p", name: "Men" } },
      { ...sources[1], category: { id: "p2", name: "Fitness" } },
    ];
    const Wrapper = wrap();
    render(
      <Wrapper>
        <Dialog open>
          <DialogContent>
            <FinalUploadDialog sources={split as ReupSource[]} onStart={vi.fn()} />
          </DialogContent>
        </Dialog>
      </Wrapper>,
    );
    const choice = (await screen.findByLabelText("Product category")) as HTMLSelectElement;
    expect(choice.value).toBe("");
  });

  it("starts at the project and continues as an ordinary upload", async () => {
    serve((url) =>
      url.includes("/finals")
        ? { id: "u1", status: "created", chunk_bytes: 2, committed_offset: 0 }
        : { id: "u1", status: "uploaded", chunk_bytes: 2, committed_offset: 4 },
    );
    const { result } = renderHook(() => useFinalUpload(), { wrapper: wrap() });
    act(() =>
      result.current.add([new File(["abcd"], "edit.mp4")], "p1", {
        production_owner_category_id: "o",
        product_category_id: "p",
        content_type_id: "c",
        source_ids: ["s1"],
      }),
    );
    await waitFor(() => expect(progressOf(result.current.items).sent).toBe(1));
    expect(posted("/projects/p1/finals")[0]?.body).toMatchObject({
      filename: "edit.mp4",
      size: 4,
      source_ids: ["s1"],
    });
    expect(posted("/media/uploads/u1/complete")).toHaveLength(1);
  });
});
