"use client";

import type { SourceClass } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { TriangleAlert, Upload } from "lucide-react";
import { type DragEvent, useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { DouyinImport } from "@/components/reup/douyin-import";
import { ImportPanel } from "@/components/reup/import-panel";
import { CLASS_OPTIONS } from "@/components/reup/labels";
import { Localizations } from "@/components/reup/localizations";
import { Overview } from "@/components/reup/overview";
import { ProjectList } from "@/components/reup/project-list";
import { ProjectView } from "@/components/reup/project-view";
import { SourceLibrary } from "@/components/reup/source-library";
import { useSourceImport } from "@/components/reup/use-source-import";
import { Choice } from "@/components/studio/shared";
import { filesFromDataTransfer } from "@/components/uploads/upload-dropzone";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { reupQueries } from "@/lib/api/reup";
import { studioQueries } from "@/lib/api/studio";
import { cn } from "@/lib/utils";

const REMEMBER = "affilio.reup.workspace";
type Tab = "overview" | "library" | "vietnamese" | "projects";

export function ReupView() {
  const { can } = useAuth();
  const workspaces = useQuery(studioQueries.workspaces());
  const [chosen, setChosen] = useState("");
  const [sourceClass, setSourceClass] = useState<SourceClass>("unknown");
  const [dragging, setDragging] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const importer = useSourceImport();
  const [tab, setTab] = useState<Tab>("library");
  const [project, setProject] = useState<string | null>(null);
  const [unclassifiedFirst, setUnclassifiedFirst] = useState(false);
  const [douyin, setDouyin] = useState<string | null>(null);
  useEffect(() => {
    // The Chrome extension opens /reup?douyin=<video link>; the link is used once.
    const link = new URLSearchParams(window.location.search).get("douyin");
    if (!link) return;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- read once after hydration
    setDouyin(link.slice(0, 2_000));
    window.history.replaceState(null, "", window.location.pathname);
  }, []);
  const openProject = (id: string) => {
    setProject(id);
    setTab("projects");
  };

  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- read once after hydration
      setChosen(window.localStorage.getItem(REMEMBER) ?? "");
    } catch {
      // storage is a convenience
    }
  }, []);

  const list = workspaces.data ?? [];
  const workspace = list.find((w) => w.id === chosen) ?? list[0];
  const summary = useQuery({
    ...reupQueries.summary(workspace?.id ?? ""),
    enabled: Boolean(workspace),
  });

  if (workspaces.isPending) return <Skeleton className="h-64 rounded-xl" aria-busy />;
  if (workspaces.isError)
    return (
      <Alert variant="destructive">
        <TriangleAlert />
        <AlertTitle>Could not load Reup</AlertTitle>
        <AlertDescription>{workspaces.error.message}</AlertDescription>
      </Alert>
    );
  if (!workspace)
    return (
      <p className="text-sm text-muted-foreground">
        No workspace yet. An admin creates the first one in Studio.
      </p>
    );

  const canImport = can("edit") && Boolean(summary.data?.can_import);
  const choose = (id: string) => {
    setChosen(id);
    setProject(null);
    try {
      window.localStorage.setItem(REMEMBER, id);
    } catch {
      // storage is a convenience
    }
  };
  const take = (files: File[]) => {
    if (!files.length || !canImport) return;
    const { added, skipped } = importer.add(
      files,
      workspace.id,
      sourceClass,
      summary.data?.allowed_extensions ?? [],
    );
    if (added) toast.success(`Importing ${added} video${added === 1 ? "" : "s"}`);
    if (added) setTab("library");
    if (skipped) toast.error(`${skipped} file${skipped === 1 ? " is" : "s are"} not a video`);
  };
  const onDrop = async (event: DragEvent) => {
    event.preventDefault();
    setDragging(false);
    take(await filesFromDataTransfer(event.dataTransfer));
  };

  return (
    <div
      className={cn(
        "space-y-4 rounded-xl",
        dragging && canImport && "outline-2 outline-offset-8 outline-primary outline-dashed",
      )}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragging(false);
      }}
      onDrop={(e) => void onDrop(e)}
    >
      <div className="flex flex-wrap items-end gap-3">
        {list.length > 1 ? (
          <Choice
            label="Workspace"
            value={workspace.id}
            onChange={choose}
            options={list.map((w) => ({ value: w.id, label: w.name }))}
          />
        ) : null}
        {can("edit") ? (
          <>
            <Choice
              label="New videos are"
              value={sourceClass}
              onChange={(v) => setSourceClass(v as SourceClass)}
              options={CLASS_OPTIONS}
            />
            <Button disabled={!canImport} onClick={() => input.current?.click()}>
              <Upload /> Import videos
            </Button>
            <Button variant="outline" disabled={!canImport} onClick={() => setDouyin("")}>
              From Douyin
            </Button>
            <input
              ref={input}
              type="file"
              multiple
              accept={(summary.data?.allowed_extensions ?? []).join(",")}
              className="sr-only"
              aria-label="Choose videos to import"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                e.target.value = "";
                take(files);
              }}
            />
            {canImport ? (
              <span className="pb-2 text-sm text-muted-foreground">
                or drop videos or a folder anywhere here
              </span>
            ) : null}
          </>
        ) : null}
      </div>
      {summary.data && !summary.data.can_import ? (
        <Alert>
          <TriangleAlert />
          <AlertTitle>Importing is not set up on this server</AlertTitle>
          <AlertDescription>An administrator has to configure the sources folder.</AlertDescription>
        </Alert>
      ) : null}
      <ImportPanel
        workspaceId={workspace.id}
        summary={summary.data}
        items={importer.items.filter((i) => i.workspaceId === workspace.id)}
        onRetryLocal={importer.retry}
      />
      <Dialog open={douyin !== null} onOpenChange={(open) => (open ? null : setDouyin(null))}>
        <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-lg">
          {douyin !== null ? (
            canImport ? (
              <DouyinImport
                key={`${workspace.id}-${douyin}`}
                workspaceId={workspace.id}
                initialText={douyin}
                allowedExtensions={summary.data?.allowed_extensions ?? []}
                onFile={(file, item) => {
                  const { added } = importer.add(
                    [file],
                    workspace.id,
                    "third_party",
                    summary.data?.allowed_extensions ?? [],
                    item,
                  );
                  if (added) toast.success(`Importing ${file.name}`);
                  else toast.error(`${file.name} is not a video file`);
                  return added > 0;
                }}
              />
            ) : (
              <p className="text-sm">
                {can("edit")
                  ? "Importing is not set up on this server."
                  : "Only editors can import videos."}
              </p>
            )
          ) : null}
        </DialogContent>
      </Dialog>
      <Tabs value={tab} onValueChange={(v) => setTab(v as Tab)}>
        <TabsList>
          <TabsTrigger value="library">Library</TabsTrigger>
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="vietnamese">Vietnamese</TabsTrigger>
          <TabsTrigger value="projects">Projects</TabsTrigger>
        </TabsList>
        <TabsContent value="vietnamese" className="pt-2">
          <Localizations key={workspace.id} workspaceId={workspace.id} />
        </TabsContent>
        <TabsContent value="overview" className="pt-2">
          <Overview
            workspaceId={workspace.id}
            onLibrary={(unclassified) => {
              setUnclassifiedFirst(unclassified);
              setTab("library");
            }}
            onProject={openProject}
          />
        </TabsContent>
        <TabsContent value="library" className="pt-2">
          <SourceLibrary
            key={`${workspace.id}-${unclassifiedFirst}`}
            workspaceId={workspace.id}
            summary={summary.data}
            unclassifiedFirst={unclassifiedFirst}
            onProject={openProject}
          />
        </TabsContent>
        <TabsContent value="projects" className="pt-2">
          {project ? (
            <ProjectView key={project} projectId={project} onBack={() => setProject(null)} />
          ) : (
            <ProjectList key={workspace.id} workspaceId={workspace.id} onOpen={openProject} />
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
