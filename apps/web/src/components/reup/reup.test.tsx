import type { ReupImport, ReupSource, ReupSummary } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const role = vi.hoisted(() => ({ edit: true }));
vi.mock("@/lib/api/client", async (original) => ({
  ...(await original<object>()),
  apiFetch,
}));
vi.mock("@/lib/api/uploads", () => ({
  uploadChunk: async (_id: string, offset: number, chunk: Blob) => ({
    committed_offset: offset + chunk.size,
  }),
}));
vi.mock("@/lib/uploads/sha256", () => ({ sha256Hex: async () => "0".repeat(64) }));
vi.mock("@/components/auth/auth-provider", () => ({
  useAuth: () => ({ can: () => role.edit }),
}));

import { ImportPanel } from "@/components/reup/import-panel";
import { SourceLibrary } from "@/components/reup/source-library";
import {
  type LocalItem,
  nextToStart,
  progressOf,
  useSourceImport,
} from "@/components/reup/use-source-import";
import { ApiError } from "@/lib/api/client";

const summary = (change: Partial<ReupSummary> = {}): ReupSummary => ({
  can_import: true,
  max_file_bytes: 1e10,
  allowed_extensions: [".mp4"],
  uploading: 0,
  processing: 0,
  imported: 0,
  duplicate: 0,
  failed: 0,
  retryable: 0,
  preparing: 0,
  unclassified: 0,
  sources: 2,
  ...change,
});
const source = (id: string): ReupSource =>
  ({
    id,
    title: `Video ${id}`,
    source_class: "unknown",
    source_platform: "manual",
    preview_url: `/preview/${id}`,
    thumbnail_url: null,
    problem: null,
  }) as ReupSource;
const local = (key: number, change: Partial<LocalItem> = {}): LocalItem => ({
  key,
  file: new File(["abcd"], `clip${key}.mp4`),
  workspaceId: "w",
  sourceClass: "unknown",
  batchId: "b",
  state: "waiting",
  offset: 0,
  uploadId: null,
  error: null,
  ...change,
});

type Reply = (url: string, init?: RequestInit) => unknown;
let posts: { url: string; body: Record<string, unknown> }[] = [];
function serve(reply: Reply) {
  posts = [];
  apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method)
      posts.push({ url, body: JSON.parse(String(init.body)) as Record<string, unknown> });
    return reply(url, init);
  });
}
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider
    client={new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })}
  >
    {children}
  </QueryClientProvider>
);
const page = (items: unknown[]) => ({ items, total: items.length, page: 1, page_size: 24 });

beforeEach(() => {
  role.edit = true;
  apiFetch.mockReset();
});

describe("library bulk actions", () => {
  const library = (change: Partial<ReupSummary> = {}) => {
    serve((url, init) => {
      if (init?.method) return { changed: 2, remaining: 0 };
      return url.includes("/platforms") ? [] : page([source("1"), source("2")]);
    });
    return render(<SourceLibrary workspaceId="w" summary={summary(change)} />, { wrapper });
  };

  it("classifies the chosen videos with one choice", async () => {
    library();
    await screen.findByText("Video 1");
    fireEvent.click(screen.getByRole("button", { name: "Select page" }));
    fireEvent.change(screen.getByLabelText("Mark 2 selected as"), { target: { value: "owned" } });
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toEqual({ ids: ["1", "2"], source_class: "owned" });
    await waitFor(() => expect(screen.queryByLabelText("Mark 2 selected as")).toBeNull());
  });

  it("classifies everything unclassified in one action, and keeps going until done", async () => {
    library({ unclassified: 900 });
    let calls = 0;
    const list = apiFetch.getMockImplementation()!;
    apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
      const answer = await list(url, init);
      return init?.method ? { changed: 450, remaining: ++calls === 1 ? 450 : 0 } : answer;
    });
    await screen.findByText("Video 1");
    const choice = screen.getByLabelText("Mark all 900 as");
    expect(choice.querySelector('option[value="unknown"]')).toBeNull();
    fireEvent.change(choice, { target: { value: "third_party" } });
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]?.body).toEqual({ unclassified_in: "w", source_class: "third_party" });
  });

  it("keeps the selection when the change is refused", async () => {
    library();
    await screen.findByText("Video 1");
    fireEvent.click(screen.getByLabelText("Select Video 1"));
    serve(() => {
      throw new ApiError(404, null, "Source not found");
    });
    fireEvent.change(screen.getByLabelText("Mark 1 selected as"), { target: { value: "owned" } });
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(screen.getByLabelText("Mark 1 selected as")).toBeTruthy();
  });

  it("offers a viewer nothing to change", async () => {
    role.edit = false;
    library({ unclassified: 3 });
    await screen.findByText("Video 1");
    expect(screen.queryByText("Select page")).toBeNull();
    expect(screen.queryByLabelText("Mark all 3 as")).toBeNull();
    expect(screen.queryByLabelText("Select Video 1")).toBeNull();
  });

  it("searches on the server", async () => {
    library();
    await screen.findByText("Video 1");
    fireEvent.change(screen.getByLabelText("Search"), { target: { value: "dress" } });
    await waitFor(() =>
      expect(apiFetch.mock.calls.some(([url]) => String(url).includes("q=dress"))).toBe(true),
    );
  });

  it("says why the library could not be loaded", async () => {
    serve((url) => {
      if (url.includes("/platforms")) return [];
      throw new Error("The server is not answering");
    });
    render(<SourceLibrary workspaceId="w" summary={summary()} />, { wrapper });
    expect(await screen.findByText("The server is not answering")).toBeTruthy();
  });
});

describe("import progress and errors", () => {
  const panel = (change: Partial<ReupSummary>, items: LocalItem[] = [], retryLocal = vi.fn()) => {
    serve((url, init) => {
      if (init?.method) return { retried: 1, skipped: 0 };
      return page(
        url.includes("state=failed")
          ? [{ id: "f", original_filename: "bad.mp4", message: "Not a video" } as ReupImport]
          : [],
      );
    });
    render(
      <ImportPanel
        workspaceId="w"
        summary={summary(change)}
        items={items}
        onRetryLocal={retryLocal}
      />,
      { wrapper },
    );
    return retryLocal;
  };

  it("retries failures of both sides with one click", async () => {
    const retryLocal = panel({ failed: 1, retryable: 1 }, [
      local(1, { state: "failed", error: "Connection lost" }),
    ]);
    expect(await screen.findByText(/Not a video/)).toBeTruthy();
    expect(screen.getByText(/Connection lost/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry 2 failed" }));
    expect(retryLocal).toHaveBeenCalledOnce();
    await waitFor(() => expect(posts[0]?.body).toEqual({ workspace_id: "w" }));
  });

  it("has no retry for failures that need another file", async () => {
    panel({ failed: 1, retryable: 0 });
    expect(await screen.findByText(/Not a video/)).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("says nothing when there is nothing to say", () => {
    panel({});
    expect(screen.queryByText(/uploaded/)).toBeNull();
  });

  it("starts a bounded number of files and reports progress by size", () => {
    const items = [1, 2, 3, 4, 5].map((k) => local(k));
    expect(nextToStart(items, 3)).toHaveLength(3);
    items[0]!.state = "sending";
    items[1]!.state = "sent";
    expect(nextToStart(items, 3)).toHaveLength(2);
    items[0]!.offset = 2;
    expect(progressOf(items)).toMatchObject({ total: 5, sent: 1, active: true, percent: 30 });
  });
});

describe("useSourceImport", () => {
  const session = (id: string, change: object = {}) => ({
    id,
    status: "created",
    chunk_bytes: 2,
    committed_offset: 0,
    ...change,
  });

  it("sends every video, states the class once and leaves other files out", async () => {
    let n = 0;
    serve((url) =>
      url.endsWith("/imports") ? session(`u${++n}`) : session("u", { status: "uploaded" }),
    );
    const { result } = renderHook(() => useSourceImport(), { wrapper });
    const files = Array.from({ length: 7 }, (_, i) => new File(["abcd"], `v${i}.mp4`));
    act(() => {
      expect(
        result.current.add([...files, new File(["x"], "notes.txt")], "w", "seller_provided", [
          ".mp4",
        ]),
      ).toEqual({ added: 7, skipped: 1 });
    });
    await waitFor(() => expect(progressOf(result.current.items).sent).toBe(7));
    const created = posts.filter((p) => p.url.endsWith("/imports"));
    expect(created).toHaveLength(7);
    expect(new Set(created.map((p) => p.body.batch_id)).size).toBe(1);
    expect(created[0]?.body.item).toEqual({ source_class: "seller_provided" });
  });

  it("resumes the same upload after a failure", async () => {
    let broken = true;
    serve((url, init) => {
      if (url.endsWith("/imports")) return session("u1");
      if (url.endsWith("/complete")) {
        if (broken) throw new ApiError(409, null, "Busy");
        return session("u1", { status: "uploaded" });
      }
      return init?.method ? null : session("u1", { committed_offset: 4 });
    });
    const { result } = renderHook(() => useSourceImport(), { wrapper });
    act(() => void result.current.add([new File(["abcd"], "v.mp4")], "w", "unknown", [".mp4"]));
    await waitFor(() => expect(result.current.items[0]?.state).toBe("failed"));
    broken = false;
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.items[0]?.state).toBe("sent"));
    expect(posts.filter((p) => p.url.endsWith("/imports"))).toHaveLength(1);
  });
});

describe("categories (R1D)", () => {
  const options = {
    categories: [
      { id: "c1", name: "Fitness" },
      { id: "c2", name: "Pets" },
    ],
    ai_available: true,
  };
  const filed: ReupSource = {
    ...source("1"),
    category: { id: "c1", name: "Fitness" },
    category_origin: "ai",
    category_ai_state: null,
    details: {
      description: "Morning routine",
      hashtags: ["fitness", "hiit"],
      posted_at: "2026-10-13T16:00:00Z", // 14 October, 00:00 in China: read from a day on screen
      collection: { name: "Training", episode: 5, total: 92 },
      stats: { likes: 12154, comments: 379 },
      ai_generated: true,
    },
  };
  const waiting: ReupSource = { ...source("2"), category: null, category_ai_state: "pending" };
  const urls: string[] = [];
  const library = () => {
    urls.length = 0;
    serve((url, init) => {
      urls.push(url);
      if (init?.method) return { ...filed, category: { id: "c2", name: "Pets" } };
      if (url.includes("/categories")) return options;
      return url.includes("/platforms") ? [] : page([filed, waiting]);
    });
    return render(<SourceLibrary workspaceId="w" summary={summary()} />, { wrapper });
  };

  it("shows the category on the card, who chose it, and filters by it", async () => {
    library();
    expect(await screen.findByText("Fitness · AI")).toBeTruthy();
    expect(screen.getByText("AI choosing…")).toBeTruthy();
    const filter = await screen.findByLabelText("Category");
    await waitFor(() => expect(filter.querySelectorAll("option")).toHaveLength(4));
    fireEvent.change(filter, { target: { value: "c2" } });
    await waitFor(() => expect(urls.some((u) => u.includes("category_id=c2"))).toBe(true));
    fireEvent.change(filter, { target: { value: "none" } });
    await waitFor(() => expect(urls.some((u) => u.includes("uncategorized=true"))).toBe(true));
  });

  it("the video's card shows what the platform said and saves another category", async () => {
    library();
    fireEvent.click(await screen.findByText("Video 1"));
    expect(await screen.findByText("Morning routine")).toBeTruthy();
    expect(screen.getByText("#fitness #hiit")).toBeTruthy();
    expect(screen.getByText("Training, episode 5 of 92")).toBeTruthy();
    expect(screen.getByText("12,154 likes · 379 comments")).toBeTruthy();
    expect(screen.getByText("2026-10-14")).toBeTruthy();
    expect(screen.getByText("Category chosen by AI.")).toBeTruthy();
    const choice = screen.getAllByLabelText("Category").at(-1)!;
    fireEvent.change(choice, { target: { value: "c2" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).toMatchObject({ category_id: "c2" });
    expect(posts[0]?.body).not.toHaveProperty("category_ai");
  });

  it("asks AI from the card, and leaves the category alone when nothing changed", async () => {
    library();
    fireEvent.click(await screen.findByText("Video 1"));
    await screen.findByText("Morning routine");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.body).not.toHaveProperty("category_id");
    const choice = screen.getAllByLabelText("Category").at(-1)!;
    await waitFor(() => expect(choice.querySelector('option[value="ai"]')).toBeTruthy());
    fireEvent.change(choice, { target: { value: "ai" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]?.body).toMatchObject({ category_ai: true });
  });
});

describe("the Page a video is for (R1E)", () => {
  const pages = { pages: [{ id: "p1", name: "Shop Page" }], ai_available: true };
  const sent: ReupSource = {
    ...source("1"),
    target: { id: "p1", name: "Shop Page" },
    target_origin: "ai",
    target_ai_state: null,
  };
  const waiting: ReupSource = { ...source("2"), target: null, target_ai_state: "pending" };
  const urls: string[] = [];
  const library = () => {
    urls.length = 0;
    serve((url, init) => {
      urls.push(url);
      if (init?.method) return { changed: 2 };
      if (url.endsWith("/pages")) return pages;
      return url.includes("/platforms") ? [] : page([sent, waiting]);
    });
    return render(<SourceLibrary workspaceId="w" summary={summary()} />, { wrapper });
  };

  it("shows the Page on the card, who chose it, and filters by it", async () => {
    library();
    expect(await screen.findByText("→ Shop Page · AI")).toBeTruthy();
    expect(screen.getByText("AI choosing a Page…")).toBeTruthy();
    const filter = await screen.findByLabelText("Page");
    await waitFor(() => expect(filter.querySelectorAll("option")).toHaveLength(3));
    fireEvent.change(filter, { target: { value: "p1" } });
    await waitFor(() => expect(urls.some((u) => u.includes("target_account_id=p1"))).toBe(true));
    fireEvent.change(filter, { target: { value: "none" } });
    await waitFor(() => expect(urls.some((u) => u.includes("untargeted=true"))).toBe(true));
  });

  it("sends the chosen videos to a Page, to none, or leaves it to AI", async () => {
    library();
    await screen.findByText("Video 1");
    fireEvent.click(screen.getByRole("button", { name: "Select page" }));
    const choose = await screen.findByLabelText("Post 2 selected on");
    await waitFor(() => expect(choose.querySelectorAll("option")).toHaveLength(3));
    fireEvent.change(choose, { target: { value: "p1" } });
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]?.url).toMatch(/\/sources\/target$/);
    expect(posts[0]?.body).toEqual({ ids: ["1", "2"], account_id: "p1" });

    await waitFor(() => expect(screen.queryByLabelText("Post 2 selected on")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Select page" }));
    fireEvent.change(await screen.findByLabelText("Post 2 selected on"), {
      target: { value: "none" },
    });
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[1]?.body).toEqual({ ids: ["1", "2"], account_id: null });

    await waitFor(() => expect(screen.queryByLabelText("Post 2 selected on")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Select page" }));
    fireEvent.click(await screen.findByRole("button", { name: "Let AI choose the Page" }));
    await waitFor(() => expect(posts).toHaveLength(3));
    expect(posts[2]?.url).toMatch(/\/sources\/target\/ai$/);
    expect(posts[2]?.body).toEqual({ ids: ["1", "2"] });
  });
});
