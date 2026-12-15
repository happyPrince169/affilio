import type { StudioLocalization } from "@affilio/shared-types";
import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiFetch = vi.hoisted(() => vi.fn());
const role = vi.hoisted(() => ({ edit: true }));
vi.mock("@/lib/api/client", async (original) => ({
  ...(await original<object>()),
  apiFetch,
}));
vi.mock("@/components/auth/auth-provider", () => ({
  useAuth: () => ({ can: () => role.edit }),
}));
vi.mock("next/link", () => ({
  default: (props: { href: string; children: ReactNode }) => (
    <a href={props.href}>{props.children}</a>
  ),
}));

import { makeQueryClient } from "@/components/providers/app-providers";
import { LOCALIZATION_BADGE_TONES, localizationLine } from "@/components/reup/labels";
import { Localizations } from "@/components/reup/localizations";

const row = (change: Partial<StudioLocalization> = {}): StudioLocalization => ({
  id: "l1",
  workspace_id: "w",
  source_id: "s1",
  source_title: "Fitness clip",
  source_seconds: 15.5,
  state: "ready",
  stage: "requested",
  reason: null,
  mode: "voiceover",
  speed: 1,
  revision: 0,
  notes: [],
  notices: [],
  waiting_for_tomorrow: false,
  attempt: 1,
  error_code: null,
  error: null,
  stats: { language: "zh", lines: 7, voice: "Hải Đăng", sped_up: 3, fastest: 1.3 },
  cost_micro_usd: 8726,
  cost_estimate_micro_usd: null,
  cost_approved_micro_usd: null,
  any_cost: false,
  edit_id: "e1",
  edit_progress: 100,
  final_asset_id: "f1",
  created_at: "2026-12-10T03:00:00Z",
  finished_at: "2026-12-10T03:01:00Z",
  calls: [],
  cut: null,
  ...change,
});

function show(rows: StudioLocalization[]) {
  apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (init?.method === "POST") return rows[0];
    if (/localizations\/[^?/]+$/.test(url)) return rows.find((r) => url.endsWith(r.id));
    return url.includes("attention_only") ? rows.filter((r) => r.state !== "ready") : rows;
  });
  return render(
    <QueryClientProvider client={makeQueryClient()}>
      <Localizations workspaceId="w" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  apiFetch.mockReset();
  role.edit = true;
});

describe("Vietnamese versions", () => {
  it("gives each state's badge a colour of its own", () => {
    const fills = Object.values(LOCALIZATION_BADGE_TONES).map(
      (tone) => tone.split(" ").find((name) => name.startsWith("bg-")) ?? "",
    );
    expect(new Set(fills).size).toBe(fills.length);
    // The three seen most: ready, in progress, check it.
    expect(LOCALIZATION_BADGE_TONES.ready).toContain("bg-emerald-600");
    expect(LOCALIZATION_BADGE_TONES.processing).toContain("bg-sky-600");
    expect(LOCALIZATION_BADGE_TONES.needs_attention).toContain("bg-amber-400");
  });

  it("tells a person once when a video was long or cost more than it should", async () => {
    window.localStorage.setItem("affilio.localization-notices", "[]");
    const long = row({
      id: "l9",
      source_title: "Forty-seven minutes",
      cost_micro_usd: 910_000,
      notices: [
        { code: "over_cost_limit", cost_micro_usd: 910_000, limit_micro_usd: 200_000 },
        { code: "long_video", parts: 7, phrases: 1240, duration_ms: 2_806_552 },
      ],
    });
    const seen = () =>
      JSON.parse(window.localStorage.getItem("affilio.localization-notices") ?? "[]") as string[];
    const { unmount } = show([row(), long]);

    expect(await screen.findByRole("status")).toHaveTextContent("1 video has a notice");
    expect(
      screen.getByText(
        "Cost $0.91, more than the $0.20 one video is meant to cost. It was finished all the same.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/A long video \(47 min, 1240 phrases\).*7 parts/)).toBeInTheDocument();
    // It is a notice, not a failure: the video is still there to watch.
    expect(screen.getAllByRole("button", { name: "Watch" })).toHaveLength(2);
    expect(seen()).toEqual(["l9:0:over_cost_limit", "l9:0:long_video"]);

    // Shown again on the page, not announced again.
    unmount();
    show([row(), long]);
    expect(await screen.findByRole("status")).toBeInTheDocument();
    expect(seen()).toHaveLength(2);
  });

  it("asks before a video costs more than it should, and an approval continues it", async () => {
    window.localStorage.setItem("affilio.localization-notices", "[]");
    const asking = row({
      id: "l7",
      source_title: "Forty-seven minutes",
      state: "awaiting_approval",
      stage: "transcribed",
      final_asset_id: null,
      cost_micro_usd: 0,
      cost_estimate_micro_usd: 1_090_000,
      notices: [
        {
          code: "cost_approval",
          cost_micro_usd: 0,
          estimate_micro_usd: 1_090_000,
          limit_micro_usd: 200_000,
          stop_micro_usd: 5_000_000,
        },
      ],
    });
    show([asking]);

    expect(await screen.findByText("Needs your approval")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Expected to cost about $1.09, more than the $0.20 one video is meant to cost. Nothing is spent yet. It is an estimate.",
      ),
    ).toBeInTheDocument();
    // A yes or a no, nothing else: it cannot be reworked while it waits.
    expect(screen.queryByRole("button", { name: "Rework" })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Approve about $1.09" }));

    const sent = () =>
      apiFetch.mock.calls
        .filter(([url]) => String(url).endsWith("/l7/approve-cost"))
        .map(([, init]) => JSON.parse(String((init as RequestInit).body)) as unknown);
    await waitFor(() => expect(sent()).toEqual([{ any_cost: false }]));

    // The other yes: whatever it comes to, and the button says where that ends.
    fireEvent.click(screen.getByRole("button", { name: "Whatever it costs, up to $5.00" }));
    await waitFor(() => expect(sent()).toEqual([{ any_cost: false }, { any_cost: true }]));
  });

  it("asks before a line loses its voice, and shows the line", async () => {
    const asking = row({
      id: "l8",
      source_title: "Pets",
      state: "awaiting_approval",
      stage: "scripted",
      final_asset_id: null,
      notices: [
        {
          code: "lines_approval",
          lines: [
            { number: 17, text: "Cái gì cơ", source: "什么", start_ms: 61_000, end_ms: 61_200 },
          ],
        },
      ],
    });
    show([asking]);

    expect(
      await screen.findByText(
        "1 line cannot be spoken in the time it has, whatever was tried. Every other line keeps its voice.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("Line 17")).toBeInTheDocument();
    expect(screen.getByText("Cái gì cơ")).toBeInTheDocument();
    expect(screen.getByText("什么")).toBeInTheDocument();
    // This is not a question of cost: no cost buttons, and it can still be stopped.
    expect(screen.queryByRole("button", { name: /Approve about/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Finish without this line's voice" }));
    await waitFor(() =>
      expect(
        apiFetch.mock.calls.some(([url]) => String(url).endsWith("/l8/approve-unspoken")),
      ).toBe(true),
    );
  });

  it("offers approval only to those who may approve", async () => {
    role.edit = false;
    show([
      row({
        id: "l8",
        state: "awaiting_approval",
        final_asset_id: null,
        cost_estimate_micro_usd: 500_000,
        notices: [{ code: "cost_approval", estimate_micro_usd: 500_000, limit_micro_usd: 200_000 }],
      }),
    ]);

    expect(await screen.findByText("Needs your approval")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Approve/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  });

  it("says on every row what the video cost, reworks included", async () => {
    show([
      row({ id: "c1", source_title: "Cheap", cost_micro_usd: 28_564 }),
      row({ id: "c2", source_title: "Reworked", cost_micro_usd: 226_316, revision: 2 }),
      row({ id: "c3", source_title: "Free", cost_micro_usd: 0, reason: "no_speech" }),
    ]);

    expect(await screen.findByText("Cost $0.03")).toBeInTheDocument();
    expect(screen.getByText("Cost $0.23, made again 2 times")).toBeInTheDocument();
    expect(screen.getAllByText(/^Cost /)).toHaveLength(2); // nothing is said of what cost nothing
  });

  it("lets the one who reworks tick: finish it whatever it costs", async () => {
    show([row()]);
    fireEvent.click(await screen.findByRole("button", { name: "Rework" }));

    const tick = await screen.findByRole("checkbox", { name: /Finish it whatever it costs/ });
    expect(tick).not.toBeChecked();
    expect(screen.getByText(/stops and asks you first/)).toBeInTheDocument();
    fireEvent.click(tick);
    expect(screen.getByText(/It will not stop to ask/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Rework" }));

    await waitFor(() => {
      const sent = apiFetch.mock.calls.find(([url]) => String(url).endsWith("/l1/rework"));
      expect(JSON.parse(String((sent?.[1] as RequestInit).body))).toEqual({
        mode: "voiceover",
        speed: 1,
        any_cost: true,
      });
    });
  });

  it("shows no notice when there is none", async () => {
    show([row()]);
    expect(await screen.findByText("Fitness clip")).toBeInTheDocument();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows each video with one plain sentence and the right next step", async () => {
    show([
      row(),
      row({ id: "l2", source_title: "Music only", state: "ready", reason: "no_speech" }),
      row({
        id: "l3",
        source_title: "Being made",
        state: "processing",
        stage: "scripted",
        final_asset_id: null,
      }),
      row({
        id: "l4",
        source_title: "Broke",
        state: "failed",
        error: "ffmpeg failed",
        final_asset_id: null,
      }),
    ]);
    expect(await screen.findByText("Fitness clip")).toBeInTheDocument();
    expect(screen.getByText("2 to review · 1 in progress")).toBeInTheDocument();
    expect(
      screen.getByText("Vietnamese voice over the original sound, with subtitles."),
    ).toBeInTheDocument();
    expect(screen.getByText(/Nobody speaks in this video/)).toBeInTheDocument();
    expect(screen.getByText("Recording the voice")).toBeInTheDocument();
    expect(screen.getByText("ffmpeg failed")).toBeInTheDocument();
    // Finished videos can be watched right here; only stuck ones offer another try.
    expect(screen.getAllByRole("button", { name: "Watch" })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Details" })).toHaveLength(2);
    expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Stop" })).toHaveLength(1);
    // No technical word reaches the list.
    for (const word of ["transcribed", "scripted", "ASR", "recipe", "ffprobe"])
      expect(screen.queryByText(new RegExp(`\\b${word}\\b`))).toBeNull();
  });

  it("retries, stops and filters", async () => {
    show([
      row({ id: "l4", state: "failed", error: "boom", final_asset_id: null }),
      row({
        id: "l3",
        source_title: "Being made",
        state: "waiting",
        stage: "queued",
        final_asset_id: null,
      }),
      row({ id: "l1", source_title: "Fine" }),
    ]);
    fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("/studio/localizations/l4/retry"),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("/studio/localizations/l3/cancel"),
        expect.objectContaining({ method: "POST" }),
      ),
    );
    fireEvent.click(screen.getByRole("button", { name: "Only what needs me" }));
    await waitFor(() => expect(screen.queryByText("Fine")).toBeNull());
    expect(screen.getByRole("button", { name: "Only what needs me" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("reworks a finished video the way that is chosen", async () => {
    show([
      row({ mode: "subtitles", speed: 1 }),
      row({ id: "l3", source_title: "Being made", state: "processing", final_asset_id: null }),
    ]);
    expect(
      await screen.findByText("Vietnamese subtitles are in place, on the original sound."),
    ).toBeInTheDocument();
    // Only what is finished can be made again.
    expect(screen.getAllByRole("button", { name: "Rework" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Rework" }));
    // The dialog opens on how the video was made; the three ways and the speeds are offered.
    expect(screen.getByRole("radio", { name: /Subtitles only/ })).toBeChecked();
    expect(screen.getByRole("radio", { name: /Vietnamese voice only/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: /Vietnamese voice over the original/ }));
    fireEvent.click(screen.getByRole("button", { name: /A little faster/ }));
    fireEvent.click(screen.getAllByRole("button", { name: "Rework" }).at(-1)!);
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("/studio/localizations/l1/rework"),
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ mode: "voiceover", speed: 1.1, any_cost: false }),
        }),
      ),
    );
  });

  it("viewers see everything and change nothing", async () => {
    role.edit = false;
    show([row({ state: "failed", error: "boom", final_asset_id: null })]);
    expect(await screen.findByText("boom")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Rework" })).toBeNull();
    expect(screen.getByRole("button", { name: "Details" })).toBeInTheDocument();
  });

  it("keeps the technical story in the details", async () => {
    show([
      row({
        notes: ["left out: price 99 yuan", "Chinese text on screen (overlay); nothing was covered"],
        calls: [
          {
            stage: "script",
            provider: "affilio-api",
            model: "m",
            status: "started",
            cost_micro_usd: 0,
          },
        ],
      }),
    ]);
    expect(await screen.findByText("2 notes for the reviewer")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Watch" }));
    expect(await screen.findByText("left out: price 99 yuan")).toBeInTheDocument();
    // The result plays in place, and the way to approval is one click from it.
    const player = screen.getByLabelText("The Vietnamese version");
    expect(player.getAttribute("src")).toContain("/media/assets/f1/stream");
    expect(screen.getByRole("link", { name: /Review video/ })).toHaveAttribute(
      "href",
      "/content/f1",
    );
    expect(screen.getByText("Hải Đăng")).toBeInTheDocument();
    expect(screen.getByText("3 (fastest 1.30×)")).toBeInTheDocument();
    expect(screen.getByText("$0.0087")).toBeInTheDocument();
    expect(screen.getByText(/may have been charged/)).toBeInTheDocument();
    expect(screen.getByText(/Voice recorded/)).toBeInTheDocument();
  });

  it("says when nothing exists yet and why a video waits", async () => {
    show([]);
    expect(await screen.findByText(/No Vietnamese versions yet/)).toBeInTheDocument();
    expect(localizationLine(row({ state: "waiting", waiting_for_tomorrow: true }))).toMatch(
      /tomorrow/,
    );
    expect(localizationLine(row({ state: "waiting" }))).toMatch(/Studio PC/);
    expect(
      localizationLine(row({ state: "processing", stage: "requested", edit_progress: 40 })),
    ).toBe("Rendering the video (40%)");
    expect(localizationLine(row({ reason: "voice_fallback" }))).toMatch(/subtitles/);
  });
});
