"use client";

import type { DouyinLink, ReupImportItem } from "@affilio/shared-types";
import { useEffect, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { reupApi } from "@/lib/api/reup";

const STATES: Record<DouyinLink["state"], string> = {
  new: "New",
  in_library: "Already here",
  repeated: "Listed twice",
  invalid: "Not Douyin",
  unsupported: "Not a video",
  unresolved: "Try again",
};

/** What a Douyin video becomes in the library: third party until someone says otherwise. */
export function douyinItem(link: DouyinLink): ReupImportItem {
  return {
    source_platform: "douyin",
    source_url: link.url,
    source_video_id: link.video_id,
    source_class: "third_party",
  };
}

/**
 * Douyin links in, video files out. AFFILIO never downloads from Douyin: the operator supplies
 * each file (for example one saved with Douyin's own download, where the author allows it) and
 * the link only tells where it came from.
 */
export function DouyinImport(props: {
  workspaceId: string;
  initialText: string;
  allowedExtensions: string[];
  onFile: (file: File, item: ReupImportItem) => boolean;
}) {
  const [text, setText] = useState(props.initialText);
  const [links, setLinks] = useState<DouyinLink[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [given, setGiven] = useState<Record<string, string>>({});
  const started = useRef(false);

  const check = async (value: string) => {
    setBusy(true);
    setError(null);
    try {
      setLinks(await reupApi.checkDouyin(props.workspaceId, value));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  useEffect(() => {
    // Opened from the Chrome extension: the link is checked without another click.
    if (props.initialText && !started.current) {
      started.current = true;
      void check(props.initialText);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once, for the link it was opened with
  }, []);

  return (
    <div className="space-y-4">
      <DialogHeader>
        <DialogTitle>Import from Douyin</DialogTitle>
        <DialogDescription>
          Paste links or share texts. For each new video, choose the file you are allowed to use;
          AFFILIO records where it came from and does the rest.
        </DialogDescription>
      </DialogHeader>
      <div className="space-y-1">
        <Label htmlFor="douyin-links" className="text-xs text-muted-foreground">
          Douyin links
        </Label>
        <Textarea
          id="douyin-links"
          rows={3}
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="https://v.douyin.com/… or https://www.douyin.com/video/…"
        />
      </div>
      <Button disabled={busy || !text.trim()} onClick={() => void check(text)}>
        {busy ? "Checking…" : "Check links"}
      </Button>
      {error ? <p className="text-sm text-destructive">{error}</p> : null}
      {links ? (
        links.length === 0 ? (
          <p className="text-sm text-muted-foreground">No links found in the text.</p>
        ) : (
          <ul className="max-h-80 space-y-2 overflow-y-auto text-sm">
            {links.map((link, index) => (
              <li key={`${link.text}-${index}`} className="space-y-1 rounded-lg border p-2">
                <div className="flex items-center gap-2">
                  <Badge variant={link.state === "new" ? "secondary" : "outline"}>
                    {given[link.text] ? "Importing" : STATES[link.state]}
                  </Badge>
                  <span className="truncate">{link.url ?? link.text}</span>
                </div>
                {link.message ? (
                  <p className="text-xs text-muted-foreground">{link.message}</p>
                ) : null}
                {link.state === "new" && !given[link.text] ? (
                  <div>
                    <Label
                      htmlFor={`douyin-file-${index}`}
                      className="text-xs text-muted-foreground"
                    >
                      Video file for {link.video_id}
                    </Label>
                    <input
                      id={`douyin-file-${index}`}
                      type="file"
                      accept={props.allowedExtensions.join(",")}
                      className="block text-xs"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        if (props.onFile(file, douyinItem(link)))
                          setGiven({ ...given, [link.text]: file.name });
                      }}
                    />
                  </div>
                ) : given[link.text] ? (
                  <p className="text-xs text-muted-foreground">{given[link.text]}</p>
                ) : null}
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}
