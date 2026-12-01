"use client";

import type { StudioShot } from "@affilio/shared-types";
import { STUDIO_PROCESSING_STATUSES } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import {
  Choice,
  Field,
  STATUS_LABELS,
  StatusBadge,
  frameAt,
  secondsInside,
  timecode,
  useStudioChange,
} from "@/components/studio/shared";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import { absoluteApiUrl } from "@/lib/api/media";
import { studioApi, studioQueries } from "@/lib/api/studio";

const ALL = "All";

export function ShotLibrary({ workspaceId }: { workspaceId: string }) {
  const [project, setProject] = useState("");
  const [shoot, setShoot] = useState("");
  const [look, setLook] = useState("");
  const [take, setTake] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => {
      setQ(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(handle);
  }, [search]);

  const projects = useQuery(studioQueries.projects(workspaceId));
  const shoots = useQuery(studioQueries.shoots(workspaceId));
  const assets = useQuery(studioQueries.assets({ workspace_id: workspaceId, page_size: 100 }));
  const takes = useQuery({
    ...studioQueries.takes({ workspace_id: workspaceId, shoot_id: shoot || undefined }),
    enabled: Boolean(shoot),
  });
  const shots = useQuery(
    studioQueries.shots({
      workspace_id: workspaceId,
      project_id: project,
      shoot_id: shoot,
      look_id: look,
      take_id: take,
      studio_asset_id: source,
      status,
      q,
      page,
    }),
  );
  const shootList = (shoots.data ?? []).filter((x) => !project || x.project_id === project);
  const looks = shootList.filter((x) => !shoot || x.id === shoot).flatMap((x) => x.looks);
  const filter = (set: (v: string) => void, ...clears: ((v: string) => void)[]) => {
    return (value: string) => {
      set(value);
      for (const clear of clears) clear("");
      setPage(1);
    };
  };
  const opened = shots.data?.items.find((x) => x.id === open) ?? null;
  const pages = shots.data ? Math.max(1, Math.ceil(shots.data.total / shots.data.page_size)) : 1;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-7 lg:items-end">
        <Field label="Search">
          {(id) => (
            <Input
              id={id}
              value={search}
              placeholder="Label, notes, file"
              onChange={(e) => setSearch(e.target.value)}
            />
          )}
        </Field>
        <Choice
          label="Project"
          empty={ALL}
          value={project}
          onChange={filter(setProject, setShoot, setLook, setTake)}
          options={(projects.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
        />
        <Choice
          label="Shoot"
          empty={ALL}
          value={shoot}
          onChange={filter(setShoot, setLook, setTake)}
          options={shootList.map((x) => ({ value: x.id, label: x.name }))}
        />
        <Choice
          label="Look"
          empty={ALL}
          value={look}
          onChange={filter(setLook, setTake)}
          options={looks.map((x) => ({ value: x.id, label: x.name }))}
        />
        <Choice
          label="Take"
          empty={shoot ? ALL : "Choose a shoot"}
          disabled={!shoot}
          value={take}
          onChange={filter(setTake)}
          options={(takes.data ?? [])
            .filter((t) => !look || t.look_id === look)
            .map((t) => ({
              value: t.id,
              label: `${looks.find((l) => l.id === t.look_id)?.name ?? "No look"} · take ${t.take_order}`,
            }))}
        />
        <Choice
          label="Source"
          empty={ALL}
          value={source}
          onChange={filter(setSource)}
          options={(assets.data?.items ?? [])
            .filter((a) => a.media_type === "video")
            .map((a) => ({ value: a.id, label: a.relative_path ?? a.title }))}
        />
        <Choice
          label="Status"
          empty={ALL}
          value={status}
          onChange={filter(setStatus)}
          options={STUDIO_PROCESSING_STATUSES.map((x) => ({ value: x, label: STATUS_LABELS[x] }))}
        />
      </div>
      {shots.isPending ? (
        <Skeleton className="h-48 rounded-xl" aria-busy />
      ) : shots.isError ? (
        <p className="text-sm text-destructive">{shots.error.message}</p>
      ) : shots.data.items.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No shots match. Add footage on the Footage tab; its shots appear here once processed.
        </p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">{shots.data.total} shots</p>
          <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            {shots.data.items.map((shot) => (
              <li key={shot.id}>
                <ShotCard shot={shot} onOpen={() => setOpen(shot.id)} />
              </li>
            ))}
          </ul>
          {pages > 1 ? (
            <div className="flex items-center gap-2 text-sm">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </Button>
              Page {page} of {pages}
              <Button
                variant="outline"
                size="sm"
                disabled={page >= pages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </div>
          ) : null}
        </>
      )}
      <Dialog open={opened !== null} onOpenChange={(v) => (v ? null : setOpen(null))}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-3xl">
          {opened ? (
            <ShotEditor
              key={`${opened.id}:${opened.version}`}
              shot={opened}
              onClose={() => setOpen(null)}
            />
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ShotCard({ shot, onOpen }: { shot: StudioShot; onOpen: () => void }) {
  const length = (shot.out_seconds - shot.in_seconds).toFixed(1);
  return (
    <button
      type="button"
      onClick={onOpen}
      className="w-full overflow-hidden rounded-xl border bg-card text-left outline-none hover:border-brand/50 focus-visible:ring-2"
    >
      {/* The first frame of the shot, without downloading the clip. */}
      <video
        className="aspect-[4/5] w-full bg-black object-contain"
        src={`${absoluteApiUrl(shot.preview_url)}#t=${secondsInside(shot.in_frame, shot.fps_num, shot.fps_den).toFixed(4)}`}
        preload="metadata"
        muted
        playsInline
      />
      <div className="space-y-1 p-2 text-xs">
        <p className="truncate font-medium">{shot.label || shot.source_title}</p>
        <p className="text-muted-foreground">
          {timecode(shot.in_frame, shot.fps_num, shot.fps_den)} · {length}s
        </p>
        <div className="flex flex-wrap gap-1">
          <StatusBadge status={shot.processing_status} />
          {shot.look_name ? <Badge variant="outline">{shot.look_name}</Badge> : null}
          {shot.take_order ? <Badge variant="outline">Take {shot.take_order}</Badge> : null}
          {shot.reused ? <Badge variant="outline">Reused</Badge> : null}
        </div>
      </div>
    </button>
  );
}

function ShotEditor({ shot, onClose }: { shot: StudioShot; onClose: () => void }) {
  const { can } = useAuth();
  const video = useRef<HTMLVideoElement>(null);
  const [inFrame, setIn] = useState(shot.in_frame);
  const [outFrame, setOut] = useState(shot.out_frame);
  const [label, setLabel] = useState(shot.label ?? "");
  const [notes, setNotes] = useState(shot.notes ?? "");
  const [frame, setFrame] = useState(shot.in_frame);
  const [confirm, setConfirm] = useState(false);
  const editable = can("edit") && !shot.reused;
  const { fps_num: num, fps_den: den } = shot;
  const save = useStudioChange(
    () =>
      studioApi.updateShot(shot.id, {
        version: shot.version,
        in_frame: inFrame,
        out_frame: outFrame,
        label: label || null,
        notes: notes || null,
      }),
    "Shot saved",
  );
  const split = useStudioChange(
    () => studioApi.splitShot(shot.id, { version: shot.version, at_frame: frame }),
    "Shot split",
  );
  const del = useStudioChange(
    () => studioApi.deleteShot(shot.id, shot.version),
    "Shot removed",
    onClose,
  );
  const now = () => frameAt(video.current?.currentTime ?? 0, num, den);
  const seek = (target: number) => {
    if (video.current) video.current.currentTime = secondsInside(Math.max(0, target), num, den);
  };
  const play = () => {
    seek(inFrame);
    void video.current?.play();
  };
  return (
    <div className="space-y-4">
      <DialogHeader>
        <DialogTitle>{shot.label || shot.source_title}</DialogTitle>
      </DialogHeader>
      <video
        ref={video}
        className="max-h-[50vh] w-full bg-black"
        src={absoluteApiUrl(shot.preview_url) ?? undefined}
        controls
        playsInline
        onLoadedMetadata={() => seek(shot.in_frame)}
        onTimeUpdate={() => {
          const at = now();
          setFrame(at);
          if (at >= outFrame && video.current && !video.current.paused) video.current.pause();
        }}
        onSeeked={() => setFrame(now())}
      />
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Button size="sm" variant="outline" onClick={play}>
          Play shot
        </Button>
        <Button size="sm" variant="outline" onClick={() => seek(now() - 1)}>
          −1 frame
        </Button>
        <Button size="sm" variant="outline" onClick={() => seek(now() + 1)}>
          +1 frame
        </Button>
        <span className="font-mono text-xs text-muted-foreground">
          {timecode(frame, num, den)} (frame {frame})
        </span>
        {editable ? (
          <>
            <Button size="sm" variant="outline" onClick={() => setIn(now())}>
              Set in
            </Button>
            <Button size="sm" variant="outline" onClick={() => setOut(now() + 1)}>
              Set out
            </Button>
            <Button
              size="sm"
              variant="outline"
              disabled={frame <= shot.in_frame || frame >= shot.out_frame || split.isPending}
              onClick={() => split.mutate(undefined)}
            >
              Split here
            </Button>
          </>
        ) : null}
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs text-muted-foreground sm:grid-cols-4">
        <div>
          In–out: {timecode(inFrame, num, den)} – {timecode(outFrame, num, den)}
        </div>
        <div>
          Frames: {inFrame} – {outFrame}
        </div>
        <div>
          Source frames: {shot.source_in_frame} – {shot.source_out_frame}
        </div>
        <div>
          {(num / den).toFixed(2)} fps · {shot.origin === "auto" ? "detected" : "edited"}
        </div>
        <div className="col-span-2 truncate sm:col-span-4">Source: {shot.source_path}</div>
      </dl>
      {editable ? (
        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-3">
            <Field label="In frame">
              {(id) => (
                <Input
                  id={id}
                  type="number"
                  min={0}
                  value={inFrame}
                  onChange={(e) => setIn(Number(e.target.value))}
                />
              )}
            </Field>
            <Field label="Out frame (first frame after the shot)">
              {(id) => (
                <Input
                  id={id}
                  type="number"
                  min={1}
                  value={outFrame}
                  onChange={(e) => setOut(Number(e.target.value))}
                />
              )}
            </Field>
          </div>
          <Field label="Label">
            {(id) => <Input id={id} value={label} onChange={(e) => setLabel(e.target.value)} />}
          </Field>
          <Field label="Notes">
            {(id) => (
              <Textarea id={id} value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
            )}
          </Field>
          <div className="flex gap-2">
            <Button
              disabled={save.isPending || inFrame >= outFrame}
              onClick={() => save.mutate(undefined)}
            >
              Save
            </Button>
            <Button variant="outline" onClick={() => setConfirm(true)}>
              Remove shot
            </Button>
          </div>
        </div>
      ) : shot.reused ? (
        <p className="text-sm text-muted-foreground">
          Reused from another workspace: it can be viewed here, not changed.
        </p>
      ) : null}
      <AlertDialog open={confirm} onOpenChange={setConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Remove this shot?</AlertDialogTitle>
            <AlertDialogDescription>
              It leaves the shot library. The footage itself is not deleted.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction onClick={() => del.mutate(undefined)}>Remove</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
