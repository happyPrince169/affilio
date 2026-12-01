"use client";

import type { StudioWorkspace } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import { FootagePanel } from "@/components/studio/footage-panel";
import { ManagePanel } from "@/components/studio/manage-panel";
import { Choice, Field, useStudioChange } from "@/components/studio/shared";
import { ShootsPanel } from "@/components/studio/shoots-panel";
import { ShotLibrary } from "@/components/studio/shot-library";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { studioApi, studioQueries } from "@/lib/api/studio";

export function StudioView() {
  const { can } = useAuth();
  const status = useQuery(studioQueries.status());
  const workspaces = useQuery(studioQueries.workspaces());
  const [chosen, setChosen] = useState("");
  const [adding, setAdding] = useState(false);

  if (workspaces.isPending) return <Skeleton className="h-64 rounded-xl" aria-busy />;
  if (workspaces.isError)
    return (
      <Alert variant="destructive">
        <TriangleAlert />
        <AlertTitle>Could not load Studio</AlertTitle>
        <AlertDescription>{workspaces.error.message}</AlertDescription>
      </Alert>
    );
  const list = workspaces.data;
  const workspace = list.find((w) => w.id === chosen) ?? list[0];
  return (
    <div className="space-y-4">
      {status.data && !status.data.configured ? (
        <Alert>
          <TriangleAlert />
          <AlertTitle>Studio is not set up on this server</AlertTitle>
          <AlertDescription>
            Footage cannot be added until the operator sets MEDIA_STUDIO_PATH.
          </AlertDescription>
        </Alert>
      ) : null}
      <div className="flex flex-wrap items-end gap-3">
        {workspace ? (
          <Choice
            label="Workspace"
            value={workspace.id}
            onChange={setChosen}
            options={list.map((w) => ({
              value: w.id,
              label: w.type === "client" ? `${w.name} (client)` : w.name,
            }))}
          />
        ) : null}
        {can("approve") ? (
          <Button variant="outline" onClick={() => setAdding((v) => !v)}>
            {adding ? "Close" : "New workspace"}
          </Button>
        ) : null}
      </div>
      {adding ? (
        <NewWorkspace
          onCreated={(w) => {
            setChosen(w.id);
            setAdding(false);
          }}
        />
      ) : null}
      {workspace ? (
        <Tabs defaultValue="shots" key={workspace.id}>
          <TabsList className="h-auto max-w-full flex-wrap justify-start">
            <TabsTrigger value="shots">Shots</TabsTrigger>
            <TabsTrigger value="footage">Footage</TabsTrigger>
            <TabsTrigger value="shoots">Shoots and slates</TabsTrigger>
            <TabsTrigger value="manage">Rights, brand, baseline</TabsTrigger>
          </TabsList>
          <TabsContent value="shots">
            <ShotLibrary workspaceId={workspace.id} />
          </TabsContent>
          <TabsContent value="footage">
            <FootagePanel workspace={workspace} />
          </TabsContent>
          <TabsContent value="shoots">
            <ShootsPanel workspaceId={workspace.id} />
          </TabsContent>
          <TabsContent value="manage">
            <ManagePanel workspace={workspace} workspaces={list} />
          </TabsContent>
        </Tabs>
      ) : (
        <p className="text-sm text-muted-foreground">
          No workspace yet. An admin creates the first one.
        </p>
      )}
    </div>
  );
}

function NewWorkspace({ onCreated }: { onCreated: (workspace: StudioWorkspace) => void }) {
  const [name, setName] = useState("");
  const [type, setType] = useState("internal");
  const [prefix, setPrefix] = useState("");
  const create = useStudioChange(
    () => studioApi.createWorkspace({ name, type, source_prefix: prefix || null }),
    "Workspace created",
    onCreated,
  );
  return (
    <Card>
      <CardHeader>
        <CardTitle>New workspace</CardTitle>
      </CardHeader>
      <CardContent className="grid gap-3 sm:grid-cols-4 sm:items-end">
        <Field label="Name">
          {(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} />}
        </Field>
        <Choice
          label="Type"
          value={type}
          onChange={setType}
          options={[
            { value: "internal", label: "Internal" },
            { value: "client", label: "Client" },
          ]}
        />
        <Field
          label={type === "client" ? "Footage folder (required)" : "Footage folder (optional)"}
        >
          {(id) => (
            <Input
              id={id}
              value={prefix}
              placeholder="clients/acme"
              onChange={(e) => setPrefix(e.target.value)}
            />
          )}
        </Field>
        <Button
          disabled={!name.trim() || (type === "client" && !prefix.trim()) || create.isPending}
          onClick={() => create.mutate(undefined)}
        >
          Create
        </Button>
        <p className="text-xs text-muted-foreground sm:col-span-4">
          Everything in the footage folder belongs to the workspace. Client footage is hidden from
          the video library and from staff who were not given access. The folder and the type cannot
          be changed later.
        </p>
      </CardContent>
    </Card>
  );
}
