"use client";

import type { SocialAccount, SocialAccountUpdate } from "@affilio/shared-types";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Bot, LoaderCircle, Sparkles } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { accountQueries, updateAccount } from "@/lib/api/accounts";
import { suggestPageStyle } from "@/lib/api/autopilot";

export const CAPTION_PLACEHOLDERS = [
  "product_name",
  "price",
  "category",
  "hashtags",
  "title",
] as const;

/** Unknown `{placeholders}` in a template, as the API would refuse them. */
/** R1.8: placeholders for videos posted without an affiliate link. */
export const NO_LINK_PLACEHOLDERS = ["title"] as const;

export function unknownPlaceholders(
  template: string,
  allowed: readonly string[] = CAPTION_PLACEHOLDERS,
): string[] {
  const used = [...template.matchAll(/\{([^{}]*)\}/g)].map((m) => m[1] ?? "");
  return used.filter((name) => !allowed.includes(name));
}

/** Per-Page autopilot settings (R1). Admins only; everything is off until switched on. */
export function AutopilotSettingsDialog({ account }: { account: SocialAccount }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [enabled, setEnabled] = useState(account.autopilot_enabled);
  const [auto, setAuto] = useState(account.auto_approve);
  const [limit, setLimit] = useState(String(account.daily_post_limit));
  const [start, setStart] = useState(String(account.posting_window_start_hour));
  const [end, setEnd] = useState(String(account.posting_window_end_hour));
  const [template, setTemplate] = useState(account.caption_template ?? "");
  const [noLinkTemplate, setNoLinkTemplate] = useState(account.no_link_caption_template ?? "");
  const [voice, setVoice] = useState(account.caption_voice ?? "");

  const limitN = Number(limit);
  const startN = Number(start);
  const endN = Number(end);
  const unknown = unknownPlaceholders(template);
  const problems = [
    !Number.isInteger(limitN) || limitN < 1 || limitN > 30
      ? "Posts per day must be between 1 and 30."
      : null,
    !Number.isInteger(startN) ||
    !Number.isInteger(endN) ||
    startN < 0 ||
    endN > 24 ||
    startN >= endN
      ? "The posting window must start before it ends (hours 0–24)."
      : null,
    unknown.length ? `Unknown placeholder: ${unknown.map((n) => `{${n}}`).join(", ")}` : null,
    unknownPlaceholders(noLinkTemplate, NO_LINK_PLACEHOLDERS).length
      ? "The caption for videos without a link can only use {title}."
      : null,
  ].filter((p): p is string => p !== null);

  const suggest = useMutation({
    mutationFn: () => suggestPageStyle(account.id),
    onSuccess: (style) => {
      setVoice(style.voice);
      setTemplate(style.caption_template);
      setNoLinkTemplate(style.no_link_template);
      toast.success("AI suggestion filled in. Review it, then Save.");
    },
    onError: (error) => toast.error("AI could not suggest", { description: error.message }),
  });

  const save = useMutation({
    mutationFn: () => {
      const body: SocialAccountUpdate = {
        autopilot_enabled: enabled,
        auto_approve: enabled && auto,
        daily_post_limit: limitN,
        posting_window_start_hour: startN,
        posting_window_end_hour: endN,
        caption_template: template.trim() || null,
        no_link_caption_template: noLinkTemplate.trim() || null,
        caption_voice: voice.trim() || null,
      };
      return updateAccount(account.id, body);
    },
    onSuccess: (saved) => {
      toast.success(
        saved.autopilot_enabled
          ? `Autopilot on for ${saved.display_name}`
          : "Autopilot settings saved",
      );
      void queryClient.invalidateQueries({ queryKey: accountQueries.all() });
      setOpen(false);
    },
    onError: (error) => toast.error("Could not save", { description: error.message }),
  });

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <Bot /> Autopilot
        </Button>
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Autopilot · {account.display_name}</DialogTitle>
          <DialogDescription>
            When on, AFFILIO plans posts for this Page every day from approved videos that are
            linked to a product. You approve them on Today, unless fully automatic is on.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <label className="flex items-start gap-3 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={enabled}
              onChange={(e) => {
                setEnabled(e.target.checked);
                if (!e.target.checked) setAuto(false);
              }}
            />
            <span>
              <span className="font-medium">Autopilot on</span>
              <span className="block text-muted-foreground">
                Only Pages with autopilot on receive planned posts.
              </span>
            </span>
          </label>
          <label className="flex items-start gap-3 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={auto}
              disabled={!enabled}
              onChange={(e) => setAuto(e.target.checked)}
            />
            <span>
              <span className="font-medium">Fully automatic</span>
              <span className="block text-muted-foreground">
                Publish planned posts without the daily review. Leave off until this Page has run
                well with review.
              </span>
            </span>
          </label>
          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1.5">
              <Label htmlFor="ap-limit">Posts per day</Label>
              <Input
                id="ap-limit"
                type="number"
                min={1}
                max={30}
                value={limit}
                onChange={(e) => setLimit(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="ap-start">From (hour)</Label>
              <Input
                id="ap-start"
                type="number"
                min={0}
                max={23}
                value={start}
                onChange={(e) => setStart(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="ap-end">Until (hour)</Label>
              <Input
                id="ap-end"
                type="number"
                min={1}
                max={24}
                value={end}
                onChange={(e) => setEnd(e.target.value)}
              />
            </div>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ap-template">Caption template</Label>
            <Textarea
              id="ap-template"
              rows={4}
              value={template}
              placeholder={
                "{product_name} – chỉ {price}đ\nLink sản phẩm ở bình luận đầu tiên 👇 (link tiếp thị liên kết)\n{hashtags}"
              }
              onChange={(e) => setTemplate(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Placeholders: {CAPTION_PLACEHOLDERS.map((n) => `{${n}}`).join(" ")}. Leave empty for
              the default. Use a different wording per Page so captions are not identical.
            </p>
          </div>
          <div className="flex items-center justify-between gap-2 rounded-lg border p-3">
            <p className="text-sm text-muted-foreground">
              Let AI write this Page&apos;s voice and both caption templates. Review, then Save.
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              disabled={suggest.isPending}
              onClick={() => suggest.mutate()}
            >
              {suggest.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />} Suggest
              with AI
            </Button>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ap-voice">Page voice (for AI captions)</Label>
            <Textarea
              id="ap-voice"
              rows={3}
              maxLength={2000}
              value={voice}
              placeholder="Ví dụ: Nam 20–35 tuổi, dân văn phòng. Giọng trẻ trung, hài hước nhẹ, 1–2 emoji, hashtag #antormen."
              onChange={(e) => setVoice(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Who the Page talks to and how. Used when AI captions are on (Settings → Automation).
            </p>
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="ap-nolink-template">Caption for videos without an affiliate link</Label>
            <Textarea
              id="ap-nolink-template"
              rows={3}
              value={noLinkTemplate}
              placeholder={"{title}\nTheo dõi Page để xem thêm 👍"}
              onChange={(e) => setNoLinkTemplate(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              The link is optional: approved videos without one are posted after product videos,
              oldest first, with no link comment. {"{title}"} is the product name, or the
              video&apos;s name. Leave empty to use {"{title}"} alone.
            </p>
          </div>
          {problems.length ? (
            <ul className="space-y-1 text-sm text-destructive">
              {problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          ) : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={save.isPending || problems.length > 0}>
            {save.isPending ? <LoaderCircle className="animate-spin" /> : null} Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
