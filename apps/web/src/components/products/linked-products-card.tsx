"use client";

import type { ProductSummary } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Package, Star, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
import { ProductStatusBadge } from "@/components/products/product-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { linkProductMedia, productQueries, unlinkProductMedia } from "@/lib/api/products";

/** What autopilot will make of this video's product links (R1). */
export function autopilotProductHint(count: number, hasLink: boolean): string {
  if (count === 0) return "No product: autopilot posts this video without a link.";
  if (count > 1) return "Autopilot skips videos linked to more than one product; keep one.";
  if (!hasLink) return "This product has no affiliate link: the video is posted without one.";
  return "Autopilot posts this video with its product's affiliate link in the first comment.";
}

function ProductPicker({ assetId, exclude }: { assetId: string; exclude: Set<string> }) {
  const queryClient = useQueryClient();
  const [q, setQ] = useState("");
  const search = useQuery({
    ...productQueries.list({ q: q.trim() || undefined, page_size: 8 }),
    enabled: q.trim().length >= 2,
  });
  const link = useMutation({
    mutationFn: (product: ProductSummary) =>
      linkProductMedia(product.id, { media_asset_id: assetId }),
    onSuccess: () => {
      toast.success("Product set for this video");
      setQ("");
      void queryClient.invalidateQueries({ queryKey: productQueries.all() });
    },
    onError: (error) => toast.error("Could not link the product", { description: error.message }),
  });
  const results = (search.data?.items ?? []).filter((p) => !exclude.has(p.id));
  return (
    <div className="space-y-2">
      <Input
        placeholder="Search products by name (2+ letters)…"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        aria-label="Search products"
      />
      {q.trim().length >= 2 ? (
        search.isPending ? (
          <Skeleton className="h-8 w-full" />
        ) : results.length === 0 ? (
          <p className="text-xs text-muted-foreground">No matching product.</p>
        ) : (
          <ul className="divide-y rounded-md border">
            {results.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-3 px-3 py-2">
                <span className="min-w-0 truncate text-sm">{p.name}</span>
                <Button
                  size="sm"
                  variant="outline"
                  disabled={link.isPending}
                  onClick={() => link.mutate(p)}
                >
                  {link.isPending ? <LoaderCircle className="animate-spin" /> : null} This one
                </Button>
              </li>
            ))}
          </ul>
        )
      ) : null}
    </div>
  );
}

/** The product a video shows (R1): autopilot posts that product's affiliate link with it. */
export function LinkedProductsCard({ assetId }: { assetId: string }) {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const linked = useQuery(productQueries.forAsset(assetId));
  const unlink = useMutation({
    mutationFn: (productId: string) => unlinkProductMedia(productId, assetId),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: productQueries.all() }),
    onError: (error) => toast.error("Could not remove", { description: error.message }),
  });
  const items = linked.data ?? [];
  const only = items.length === 1 ? items[0] : undefined;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Package className="size-4 text-brand" /> Product in this video
        </CardTitle>
        <CardDescription>
          Optional. The product this video shows; its affiliate link goes in the first comment, so
          pick the exact product.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {linked.isPending ? (
          <Skeleton className="h-10 w-full" />
        ) : linked.isError ? (
          <p className="text-sm text-destructive">{linked.error.message}</p>
        ) : (
          <>
            {items.length ? (
              <ul className="divide-y">
                {items.map((item) => (
                  <li key={item.link_id} className="flex items-center justify-between gap-3 py-2">
                    <Link
                      href={`/products/${item.product.id}`}
                      className="truncate text-sm font-medium hover:text-brand hover:underline"
                    >
                      {item.product.name}
                    </Link>
                    <div className="flex shrink-0 items-center gap-2">
                      {item.is_primary ? (
                        <Badge variant="outline" className="gap-1 border-brand/50 text-brand">
                          <Star className="size-3" /> Primary
                        </Badge>
                      ) : null}
                      <ProductStatusBadge status={item.product.status} />
                      {can("edit") ? (
                        <Button
                          size="icon"
                          variant="ghost"
                          className="size-7"
                          aria-label={`Remove ${item.product.name}`}
                          disabled={unlink.isPending}
                          onClick={() => unlink.mutate(item.product.id)}
                        >
                          <X />
                        </Button>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            ) : null}
            <p
              className={
                only?.product.affiliate_url
                  ? "text-xs text-muted-foreground"
                  : "text-xs text-amber-600"
              }
            >
              {autopilotProductHint(items.length, Boolean(only?.product.affiliate_url))}
            </p>
            {can("edit") && items.length === 0 ? (
              <ProductPicker assetId={assetId} exclude={new Set(items.map((i) => i.product.id))} />
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}
