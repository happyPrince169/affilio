import type { DouyinLink } from "@affilio/shared-types";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api/client", async (original) => ({ ...(await original<object>()), apiFetch }));
vi.mock("@/lib/api/uploads", () => ({
  uploadChunk: async (_id: string, offset: number, chunk: Blob) => ({
    committed_offset: offset + chunk.size,
  }),
}));
vi.mock("@/lib/uploads/sha256", () => ({ sha256Hex: async () => "0".repeat(64) }));

import { DouyinImport } from "@/components/reup/douyin-import";
import { useSourceImport } from "@/components/reup/use-source-import";
import { progressOf } from "@/components/reup/use-transfers";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { ApiError } from "@/lib/api/client";

const ID = "7706127554326903360";
const link = (state: DouyinLink["state"], change: Partial<DouyinLink> = {}): DouyinLink => ({
  text: `https://www.douyin.com/video/${ID}`,
  state,
  video_id: ID,
  url: `https://www.douyin.com/video/${ID}`,
  message: state === "new" ? null : "why",
  ...change,
});
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>
);
const open = (initialText: string, onFile = vi.fn(() => true)) => {
  render(
    <Dialog open>
      <DialogContent>
        <DouyinImport
          workspaceId="w"
          initialText={initialText}
          allowedExtensions={[".mp4"]}
          onFile={onFile}
        />
      </DialogContent>
    </Dialog>,
  );
  return onFile;
};

beforeEach(() => {
  apiFetch.mockReset();
});

describe("Import from Douyin", () => {
  it("checks the link the extension sent without another click", async () => {
    apiFetch.mockResolvedValue([link("new")]);
    const onFile = open(`https://www.douyin.com/video/${ID}`);
    const input = await screen.findByLabelText(`Video file for ${ID}`);
    expect(JSON.parse(String(apiFetch.mock.calls[0]?.[1]?.body))).toEqual({
      workspace_id: "w",
      text: `https://www.douyin.com/video/${ID}`,
    });
    fireEvent.change(input, { target: { files: [new File(["abcd"], "saved.mp4")] } });
    expect(onFile).toHaveBeenCalledWith(expect.any(File), {
      source_platform: "douyin",
      source_url: `https://www.douyin.com/video/${ID}`,
      source_video_id: ID,
      source_class: "third_party",
    });
    expect(await screen.findByText("Importing")).toBeTruthy();
    expect(screen.queryByLabelText(`Video file for ${ID}`)).toBeNull(); // no second upload
  });

  it("asks for nothing when the video is already here, not a video, or listed twice", async () => {
    apiFetch.mockResolvedValue([
      link("in_library", { message: "Already in this workspace" }),
      link("unsupported", {
        video_id: null,
        url: null,
        text: "https://www.douyin.com/note/1",
        message: "Not a video (photo post, live stream, profile or expired share link)",
      }),
      link("repeated"),
    ]);
    open("x");
    expect(await screen.findByText("Already in this workspace")).toBeTruthy();
    expect(screen.getByText(/Not a video \(photo post/)).toBeTruthy();
    expect(screen.queryByLabelText(/Video file for/)).toBeNull();
  });

  it("waits for a paste when opened by hand, and says why a check failed", async () => {
    apiFetch.mockImplementation(async () => {
      throw new ApiError(401, null, "Your session has ended; sign in again");
    });
    open("");
    expect(apiFetch).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Douyin links"), {
      target: { value: "https://v.douyin.com/a/" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Check links" }));
    expect(await screen.findByText("Your session has ended; sign in again")).toBeTruthy();
  });

  it("keeps the row open when the file is not a video", async () => {
    apiFetch.mockResolvedValue([link("new")]);
    open(
      `https://www.douyin.com/video/${ID}`,
      vi.fn(() => false),
    );
    const input = await screen.findByLabelText(`Video file for ${ID}`);
    fireEvent.change(input, { target: { files: [new File(["x"], "notes.txt")] } });
    expect(screen.getByLabelText(`Video file for ${ID}`)).toBeTruthy();
  });

  it("imports the file with where it came from", async () => {
    apiFetch.mockImplementation(async (url: string) =>
      String(url).endsWith("/imports")
        ? { id: "u1", status: "created", chunk_bytes: 2, committed_offset: 0 }
        : { id: "u1", status: "uploaded", chunk_bytes: 2, committed_offset: 4 },
    );
    const { result } = renderHook(() => useSourceImport(), { wrapper });
    const item = {
      source_platform: "douyin",
      source_url: `https://www.douyin.com/video/${ID}`,
      source_video_id: ID,
      source_class: "third_party" as const,
    };
    act(
      () =>
        void result.current.add([new File(["abcd"], "saved.mp4")], "w", "unknown", [".mp4"], item),
    );
    await waitFor(() => expect(progressOf(result.current.items).sent).toBe(1));
    const created = apiFetch.mock.calls.find(([url]) => String(url).endsWith("/imports"));
    expect(JSON.parse(String(created?.[1]?.body)).item).toEqual(item);
  });
});
