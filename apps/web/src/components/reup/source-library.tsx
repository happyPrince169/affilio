"use client";

import type { ReupSource, ReupSummary, SourceClass } from "@affilio/shared-types";
import { STUDIO_PROCESSING_STATUSES } from "@affilio/shared-types";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { Film } from "lucide-react";
import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import {
  ANSWERS,
  CLASS_LABELS,
  CLASS_OPTIONS,
  LOCALIZATION_BADGE_TONES,
  LOCALIZATION_BADGES,
  LOCALIZATION_STATES,
} from "@/components/reup/labels";
import { SourceDialog } from "@/components/reup/source-dialog";
import { useReupChange } from "@/components/reup/use-reup-change";
import { Choice, Field, STATUS_LABELS } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { absoluteApiUrl } from "@/lib/api/media";
import {
  type LocalizationChoice,
  LocalizationOptions,
} from "@/components/reup/localization-options";
import { localizationApi, reupApi, reupQueries } from "@/lib/api/reup";
import { formatDuration } from "@/lib/format";

const ALL = "All";
const NO_CATEGORY = "none";
const NO_PAGE = "none";

export function SourceLibrary(props: {
  workspaceId: string;
  summary: ReupSummary | undefined;
  unclassifiedFirst?: boolean;
  onProject?: (id: string) => void;
}) {
  const { can } = useAuth();
  const { workspaceId } = props;
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [sourceClass, setClass] = useState(props.unclassifiedFirst ? "unclassified" : "");
  const [platform, setPlatform] = useState("");
  const [status, setStatus] = useState("");
  const [category, setCategory] = useState("");
  const [target, setTarget] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [page, setPage] = useState(1);
  const [picked, setPicked] = useState<string[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    const handle = setTimeout(() => {
      setQ(search.trim());
      setPage(1);
    }, 300);
    return () => clearTimeout(handle);
  }, [search]);

  const platforms = useQuery(reupQueries.platforms(workspaceId));
  const categories = useQuery(reupQueries.categories());
  const pageOptions = useQuery(reupQueries.pages());
  const sources = useQuery({
    ...reupQueries.sources({
      workspace_id: workspaceId,
      q,
      platform,
      source_class: sourceClass === "unclassified" ? "" : sourceClass,
      unclassified: sourceClass === "unclassified",
      status,
      category_id: category === NO_CATEGORY ? "" : category,
      uncategorized: category === NO_CATEGORY,
      target_account_id: target === NO_PAGE ? "" : target,
      untargeted: target === NO_PAGE,
      date_from: from,
      date_to: to,
      page,
    }),
    placeholderData: keepPreviousData,
  });
  const classify = useReupChange(
    (v: { ids: string[]; value: SourceClass }) => reupApi.classify(v.ids, v.value),
    (r) => `${r.changed} classified`,
    () => setPicked([]),
  );
  // R1E: the Page a video will be posted on, once. For many at once, or left to AI.
  const sendTo = useReupChange(
    (v: { ids: string[]; page: string | null }) => reupApi.target(v.ids, v.page),
    (r) => `${r.changed} video${r.changed === 1 ? "" : "s"} changed`,
    () => setPicked([]),
  );
  const sendByAi = useReupChange(
    (ids: string[]) => reupApi.targetByAi(ids),
    (r) =>
      r.changed
        ? `AI is choosing a Page for ${r.changed} video${r.changed === 1 ? "" : "s"}`
        : "Every selected video already has a Page",
    () => setPicked([]),
  );
  const projects = useQuery({
    ...reupQueries.projects(workspaceId),
    enabled: can("edit") && picked.length > 0,
  });
  const newProject = useReupChange(
    (ids: string[]) => reupApi.createProject(workspaceId, ids),
    (r) => `${r.name} created`,
    (r) => {
      setPicked([]);
      props.onProject?.(r.id);
    },
  );
  // For videos already in the library: the automation switch only covers new imports.
  const [choosing, setChoosing] = useState(false); // how the Vietnamese version is made
  const localize = useReupChange(
    (v: { ids: string[]; how: LocalizationChoice }) => localizationApi.request(v.ids, v.how),
    (rows) => `${rows.length} video${rows.length === 1 ? "" : "s"} queued. See the Vietnamese tab.`,
    () => {
      setPicked([]);
      setChoosing(false);
    },
  );
  const addTo = useReupChange(
    (v: { id: string; ids: string[] }) => reupApi.changeSources(v.id, { add: v.ids }),
    (r) => `Added to ${r.name}`,
    () => setPicked([]),
  );
  const classifyAll = useReupChange(
    (value: SourceClass) => reupApi.classifyAll(workspaceId, value),
    (r) => `${r.changed} classified`,
  );
  const set = (apply: (v: string) => void) => (value: string) => {
    apply(value);
    setPage(1);
    setPicked([]);
  };
  const items = sources.data?.items ?? [];
  const pages = sources.data
    ? Math.max(1, Math.ceil(sources.data.total / sources.data.page_size))
    : 1;
  const filtered = Boolean(
    q || sourceClass || platform || status || category || target || from || to,
  );
  const opened = items.find((i) => i.id === open);
  const waiting = props.summary?.unclassified ?? 0;

  return (
    <section aria-label="Source library" className="space-y-4">
      {can("edit") && waiting ? (
        <div className="flex flex-wrap items-end gap-3 rounded-xl border p-3 text-sm">
          <span className="pb-2">
            {waiting} video{waiting === 1 ? " is" : "s are"} not classified yet.
          </span>
          <Choice
            label={`Mark all ${waiting} as`}
            empty="Choose"
            value=""
            disabled={classifyAll.isPending}
            onChange={(v) => v && classifyAll.mutate(v as SourceClass)}
            options={ANSWERS}
          />
        </div>
      ) : null}
      <div className="grid grid-cols-2 items-end gap-3 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-7">
        <Field label="Search">
          {(id) => (
            <Input
              id={id}
              type="search"
              value={search}
              placeholder="Title, creator, link"
              onChange={(e) => setSearch(e.target.value)}
            />
          )}
        </Field>
        <Choice
          label="From"
          empty={ALL}
          value={sourceClass}
          onChange={set(setClass)}
          options={[{ value: "unclassified", label: "Not classified" }, ...CLASS_OPTIONS]}
        />
        <Choice
          label="Category"
          empty={ALL}
          value={category}
          onChange={set(setCategory)}
          options={[
            { value: NO_CATEGORY, label: "No category" },
            ...(categories.data?.categories ?? []).map((c) => ({ value: c.id, label: c.name })),
          ]}
        />
        <Choice
          label="Page"
          empty={ALL}
          value={target}
          onChange={set(setTarget)}
          options={[
            { value: NO_PAGE, label: "No Page yet" },
            ...(pageOptions.data?.pages ?? []).map((p) => ({ value: p.id, label: p.name })),
          ]}
        />
        <Choice
          label="Platform"
          empty={ALL}
          value={platform}
          onChange={set(setPlatform)}
          options={(platforms.data ?? []).map((p) => ({ value: p, label: p }))}
        />
        <Choice
          label="Status"
          empty={ALL}
          value={status}
          onChange={set(setStatus)}
          options={STUDIO_PROCESSING_STATUSES.map((x) => ({ value: x, label: STATUS_LABELS[x] }))}
        />
        <Field label="Imported from">
          {(id) => (
            <Input
              id={id}
              type="date"
              value={from}
              onChange={(e) => set(setFrom)(e.target.value)}
            />
          )}
        </Field>
        <Field label="Imported to">
          {(id) => (
            <Input id={id} type="date" value={to} onChange={(e) => set(setTo)(e.target.value)} />
          )}
        </Field>
      </div>
      {sources.isPending ? (
        <Skeleton className="h-64 rounded-xl" aria-busy />
      ) : sources.isError ? (
        <p className="text-sm text-destructive">{sources.error.message}</p>
      ) : items.length === 0 ? (
        <p className="py-8 text-center text-sm text-muted-foreground">
          {filtered ? "No videos match." : "No source videos yet. Import the first ones."}
        </p>
      ) : (
        <>
          <div className="flex flex-wrap items-end gap-3 text-sm">
            <span className="pb-2 text-muted-foreground">{sources.data.total} videos</span>
            {can("edit") ? (
              <>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => setPicked(picked.length ? [] : items.map((i) => i.id))}
                >
                  {picked.length ? "Clear selection" : "Select page"}
                </Button>
                {picked.length ? (
                  <>
                    <Choice
                      label={`Mark ${picked.length} selected as`}
                      empty="Choose"
                      value=""
                      disabled={classify.isPending}
                      onChange={(v) =>
                        v && classify.mutate({ ids: picked, value: v as SourceClass })
                      }
                      options={CLASS_OPTIONS}
                    />
                    <Choice
                      label={`Post ${picked.length} selected on`}
                      empty="Choose"
                      value=""
                      disabled={sendTo.isPending}
                      onChange={(v) =>
                        v && sendTo.mutate({ ids: picked, page: v === NO_PAGE ? null : v })
                      }
                      options={[
                        ...(pageOptions.data?.pages ?? []).map((p) => ({
                          value: p.id,
                          label: p.name,
                        })),
                        { value: NO_PAGE, label: "No Page (AFFILIO chooses)" },
                      ]}
                    />
                    {pageOptions.data?.ai_available ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={sendByAi.isPending}
                        onClick={() => sendByAi.mutate(picked)}
                      >
                        Let AI choose the Page
                      </Button>
                    ) : null}
                    <Button
                      size="sm"
                      disabled={newProject.isPending}
                      onClick={() => newProject.mutate(picked)}
                    >
                      New project
                    </Button>
                    {can("approve") ? (
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={localize.isPending}
                        onClick={() => setChoosing(true)}
                      >
                        Make Vietnamese version
                      </Button>
                    ) : null}
                    {(projects.data ?? []).length ? (
                      <Choice
                        label="Add to project"
                        empty="Choose"
                        value=""
                        disabled={addTo.isPending}
                        onChange={(v) => v && addTo.mutate({ id: v, ids: picked })}
                        options={(projects.data ?? []).map((x) => ({ value: x.id, label: x.name }))}
                      />
                    ) : null}
                  </>
                ) : null}
              </>
            ) : null}
          </div>
          <ul className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5 xl:grid-cols-6">
            {items.map((item) => (
              <li key={item.id}>
                <SourceCard
                  item={item}
                  selectable={can("edit")}
                  selected={picked.includes(item.id)}
                  onSelect={(on) =>
                    setPicked(on ? [...picked, item.id] : picked.filter((x) => x !== item.id))
                  }
                  onOpen={() => setOpen(item.id)}
                />
              </li>
            ))}
          </ul>
          {pages > 1 ? (
            <div className="flex items-center gap-2 text-sm">
              <Button
                size="sm"
                variant="outline"
                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </Button>
              Page {page} of {pages}
              <Button
                size="sm"
                variant="outline"
                disabled={page >= pages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </div>
          ) : null}
        </>
      )}
      <Dialog open={opened !== undefined} onOpenChange={(v) => (v ? null : setOpen(null))}>
        <DialogContent className="max-h-[92dvh] grid-cols-[minmax(0,1fr)] overflow-x-hidden overflow-y-auto sm:max-w-2xl">
          {opened ? <SourceDialog key={opened.id} source={opened} /> : null}
        </DialogContent>
      </Dialog>
      {choosing ? (
        <LocalizationOptions
          open
          title={`Make ${picked.length === 1 ? "a Vietnamese version" : `${picked.length} Vietnamese versions`}`}
          description="Choose the sound and the speed. A video that already has a Vietnamese version keeps it: use Rework in the Vietnamese tab to make it again."
          confirm="Make"
          busy={localize.isPending}
          onClose={() => setChoosing(false)}
          onConfirm={(how) => localize.mutate({ ids: picked, how })}
        />
      ) : null}
    </section>
  );
}

export function SourceCard(props: {
  item: ReupSource;
  selectable: boolean;
  selected: boolean;
  onSelect: (on: boolean) => void;
  onOpen: () => void;
}) {
  const { item } = props;
  const image = absoluteApiUrl(item.thumbnail_url);
  return (
    <div className="relative overflow-hidden rounded-xl border bg-card">
      <button
        type="button"
        onClick={props.onOpen}
        className="block w-full text-left outline-none focus-visible:ring-2"
      >
        <div className="flex aspect-[4/5] items-center justify-center bg-muted">
          {image ? (
            // eslint-disable-next-line @next/next/no-img-element -- served by the API
            <img
              src={image}
              alt=""
              loading="lazy"
              className="size-full object-cover"
              crossOrigin="use-credentials"
            />
          ) : (
            <Film className="size-8 text-muted-foreground" aria-hidden />
          )}
        </div>
        <div className="space-y-1 p-2 text-xs">
          <p className="truncate font-medium">{item.title}</p>
          <p className="text-muted-foreground">
            {item.duration_seconds ? formatDuration(item.duration_seconds) : ""} {item.creator_name}
          </p>
          <div className="flex flex-wrap gap-1">
            <Badge variant={item.source_class === "unknown" ? "outline" : "secondary"}>
              {CLASS_LABELS[item.source_class]}
            </Badge>
            {item.localization_state ? (
              <Badge
                variant="outline"
                className={LOCALIZATION_BADGE_TONES[item.localization_state]}
                title={`Vietnamese version: ${LOCALIZATION_STATES[item.localization_state].label}`}
              >
                {LOCALIZATION_BADGES[item.localization_state]}
              </Badge>
            ) : null}
            {item.category ? (
              <Badge variant="outline">
                {item.category.name}
                {item.category_origin === "ai" ? " · AI" : ""}
              </Badge>
            ) : item.category_ai_state === "pending" ? (
              <Badge variant="outline">AI choosing…</Badge>
            ) : null}
            {item.target ? (
              <Badge variant="secondary">
                → {item.target.name}
                {item.target_origin === "ai" ? " · AI" : ""}
              </Badge>
            ) : item.target_ai_state === "pending" ? (
              <Badge variant="outline">AI choosing a Page…</Badge>
            ) : null}
            {item.problem ? <Badge variant="destructive">No preview</Badge> : null}
          </div>
        </div>
      </button>
      {props.selectable ? (
        <Checkbox
          className="absolute top-2 left-2 size-5 bg-background"
          aria-label={`Select ${item.title}`}
          checked={props.selected}
          onCheckedChange={(v) => props.onSelect(v === true)}
        />
      ) : null}
    </div>
  );
}
