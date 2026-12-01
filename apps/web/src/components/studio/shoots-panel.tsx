"use client";

import type { StudioShoot } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useAuth } from "@/components/auth/auth-provider";
import {
  type PickedProduct,
  ProductLinksPicker,
} from "@/components/autopilot/product-links-picker";
import { Choice, Field, useStudioChange } from "@/components/studio/shared";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { absoluteApiUrl } from "@/lib/api/media";
import { slateUrl, studioApi, studioQueries } from "@/lib/api/studio";

export function ShootsPanel({ workspaceId }: { workspaceId: string }) {
  const { can } = useAuth();
  const projects = useQuery(studioQueries.projects(workspaceId));
  const shoots = useQuery(studioQueries.shoots(workspaceId));
  const [name, setName] = useState("");
  const [mode, setMode] = useState("montage");
  const [project, setProject] = useState("");
  const [shoot, setShoot] = useState("");
  const [day, setDay] = useState("");
  const [slate, setSlate] = useState<{ title: string; url: string } | null>(null);
  const addProject = useStudioChange(
    () => studioApi.createProject({ workspace_id: workspaceId, name, production_mode: mode }),
    "Project created",
    (p) => {
      setProject(p.id);
      setName("");
    },
  );
  const addShoot = useStudioChange(
    () => studioApi.createShoot({ project_id: project, name: shoot, shoot_date: day || null }),
    "Shoot created",
    () => setShoot(""),
  );
  const names = new Map((projects.data ?? []).map((p) => [p.id, p]));
  return (
    <div className="space-y-4">
      {can("edit") ? (
        <Card>
          <CardContent className="grid gap-4 sm:grid-cols-2">
            <div className="grid grid-cols-2 items-end gap-3">
              <Field label="New project">
                {(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} />}
              </Field>
              <Choice
                label="Mode"
                value={mode}
                onChange={setMode}
                options={["montage", "dialogue", "mixed"].map((v) => ({ value: v, label: v }))}
              />
              <Button
                disabled={!name.trim() || addProject.isPending}
                onClick={() => addProject.mutate(undefined)}
              >
                Create project
              </Button>
            </div>
            <div className="grid grid-cols-2 items-end gap-3">
              <Choice
                label="Project"
                empty="Choose"
                value={project}
                onChange={setProject}
                options={(projects.data ?? []).map((p) => ({ value: p.id, label: p.name }))}
              />
              <Field label="New shoot">
                {(id) => <Input id={id} value={shoot} onChange={(e) => setShoot(e.target.value)} />}
              </Field>
              <Field label="Date (optional)">
                {(id) => (
                  <Input id={id} type="date" value={day} onChange={(e) => setDay(e.target.value)} />
                )}
              </Field>
              <Button
                disabled={!project || !shoot.trim() || addShoot.isPending}
                onClick={() => addShoot.mutate(undefined)}
              >
                Create shoot
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}
      {(shoots.data ?? []).map((s) => (
        <ShootCard
          key={s.id}
          shoot={s}
          project={names.get(s.project_id)?.name ?? ""}
          editable={can("edit")}
          onSlate={(title, url) => setSlate({ title, url })}
        />
      ))}
      {shoots.data?.length === 0 ? (
        <p className="text-sm text-muted-foreground">No shoots yet.</p>
      ) : null}
      <Dialog open={slate !== null} onOpenChange={(v) => (v ? null : setSlate(null))}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{slate?.title}</DialogTitle>
          </DialogHeader>
          {slate ? (
            <>
              {/* eslint-disable-next-line @next/next/no-img-element -- generated SVG */}
              <img
                src={slate.url}
                alt="QR slate"
                className="mx-auto w-full max-w-sm bg-white p-4"
              />
              <p className="text-sm text-muted-foreground">
                Show this to the camera for two seconds at the start of every take. Large and sharp
                is enough; it must not be cut off.
              </p>
            </>
          ) : null}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ShootCard(props: {
  shoot: StudioShoot;
  project: string;
  editable: boolean;
  onSlate: (title: string, url: string) => void;
}) {
  const { shoot } = props;
  const [name, setName] = useState("");
  const [skus, setSkus] = useState("");
  const [products, setProducts] = useState<PickedProduct[]>([]);
  const add = useStudioChange(
    () =>
      studioApi.createLook({
        shoot_id: shoot.id,
        name,
        items: [
          ...products.map((p) => ({ product_id: p.id })),
          ...skus
            .split(",")
            .map((x) => x.trim())
            .filter(Boolean)
            .map((sku_label) => ({ sku_label })),
        ],
      }),
    "Look created",
    () => {
      setName("");
      setSkus("");
      setProducts([]);
    },
  );
  const slate = (lookId?: string) => absoluteApiUrl(slateUrl(shoot.id, lookId)) ?? "";
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          {shoot.name}
          <span className="text-sm font-normal text-muted-foreground">
            {props.project} {shoot.shoot_date ?? ""}
          </span>
          <Button
            size="sm"
            variant="outline"
            className="ml-auto"
            onClick={() => props.onSlate(shoot.name, slate())}
          >
            Slate without look
          </Button>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        {shoot.looks.map((look) => (
          <div key={look.id} className="flex flex-wrap items-center gap-2 text-sm">
            <span className="font-medium">{look.name}</span>
            {look.items.map((item, i) => (
              <Badge key={i} variant="secondary">
                {[item.product_name, item.sku_label].filter(Boolean).join(" · ")}
              </Badge>
            ))}
            <Button
              size="sm"
              variant="outline"
              className="ml-auto"
              onClick={() => props.onSlate(`${shoot.name} · ${look.name}`, slate(look.id))}
            >
              Slate
            </Button>
          </div>
        ))}
        {props.editable ? (
          <div className="grid gap-3 border-t pt-3 sm:grid-cols-2">
            <Field label="New look (optional)">
              {(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} />}
            </Field>
            <Field label="SKUs, separated by commas">
              {(id) => <Input id={id} value={skus} onChange={(e) => setSkus(e.target.value)} />}
            </Field>
            <ProductLinksPicker value={products} onChange={setProducts} />
            <Button
              className="self-end"
              disabled={!name.trim() || add.isPending}
              onClick={() => add.mutate(undefined)}
            >
              Create look
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
