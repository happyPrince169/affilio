"use client";

import type { ContentCategory } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Sparkles } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { askAiProductCategory, assignProductCategory, productQueries } from "@/lib/api/products";
import { taxonomyQueries } from "@/lib/api/taxonomy";

const NONE = "";

/** The product categories a product can be filed under, by path, without the shared root. */
export function productCategoryOptions(all: ContentCategory[]): { id: string; label: string }[] {
  return all
    .filter((c) => c.facet === "product_category" && c.depth > 0 && c.status === "active")
    .map((c) => ({ id: c.id, label: c.path.split(" / ").slice(1).join(" / ") || c.name }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

export function useProductCategoryOptions() {
  const categories = useQuery(taxonomyQueries.categories());
  return productCategoryOptions(categories.data ?? []);
}

/** For the ticked products: file them under a category, or let AI choose. With nothing
 * ticked, AI files every product that has no category. */
export function ProductCategoryActions(props: { ids: string[] }) {
  const queryClient = useQueryClient();
  const options = useProductCategoryOptions();
  const [categoryId, setCategoryId] = useState(NONE);
  const count = props.ids.length;
  const refresh = () => void queryClient.invalidateQueries({ queryKey: productQueries.all() });

  const assign = useMutation({
    mutationFn: () => assignProductCategory(props.ids, categoryId || null),
    onSuccess: (result) => {
      toast.success(`${result.changed} product${result.changed === 1 ? "" : "s"} filed`);
      refresh();
    },
    onError: (error: Error) => toast.error("Could not file", { description: error.message }),
  });
  const ask = useMutation({
    mutationFn: () => askAiProductCategory(count ? props.ids : undefined),
    onSuccess: (result) => {
      if (!result.ai_available) toast.error("AI is not set up on this server");
      else if (result.changed === 0) toast.info("No product is waiting for a category");
      else
        toast.success(`AI is filing ${result.changed} product${result.changed === 1 ? "" : "s"}`, {
          description: "It takes a few seconds each. Reload to see the categories.",
        });
      refresh();
    },
    onError: (error: Error) => toast.error("Could not ask AI", { description: error.message }),
  });
  const busy = assign.isPending || ask.isPending;

  return (
    <div className="flex flex-wrap items-center gap-2">
      <select
        aria-label="Product category"
        className="h-8 max-w-56 rounded-md border bg-background px-2 text-sm"
        value={categoryId}
        onChange={(e) => setCategoryId(e.target.value)}
      >
        <option value={NONE}>No category</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
      <Button
        size="sm"
        variant="outline"
        disabled={busy || count === 0}
        onClick={() => assign.mutate()}
      >
        Set category
      </Button>
      <Button size="sm" variant="outline" disabled={busy} onClick={() => ask.mutate()}>
        {ask.isPending ? <LoaderCircle className="animate-spin" /> : <Sparkles />}
        {count ? `AI: file ${count}` : "AI: file all without a category"}
      </Button>
      {options.length === 0 ? (
        <span className="text-xs text-muted-foreground">
          No product categories yet. Add them in Settings → Categories.
        </span>
      ) : null}
    </div>
  );
}
