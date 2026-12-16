"use client";

import type { ProductSummary } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Film } from "lucide-react";
import Link from "next/link";

import { ProductStepBadge } from "@/components/products/product-step-badge";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { autopilotQueries } from "@/lib/api/autopilot";
import { formatMoney, formatPercent, formatRelative } from "@/lib/format";

export function ProductTable({
  products,
  selection,
}: {
  products: ProductSummary[];
  /** When set, each row can be ticked (for deleting several at once). */
  selection?: { selected: Set<string>; onToggle: (id: string) => void };
}) {
  const steps = useQuery(autopilotQueries.productSteps());
  const stepOf = new Map((steps.data?.items ?? []).map((s) => [s.product_id, s]));
  return (
    <div className="overflow-x-auto rounded-xl border bg-card">
      <Table>
        <TableHeader>
          <TableRow>
            {selection ? <TableHead className="w-8" /> : null}
            <TableHead>Product</TableHead>
            <TableHead>Category</TableHead>
            <TableHead>Next step</TableHead>
            <TableHead className="text-right">Price</TableHead>
            <TableHead className="text-right">Est. commission</TableHead>
            <TableHead className="text-right">Videos</TableHead>
            <TableHead>Updated</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {products.map((product) => (
            <TableRow key={product.id}>
              {selection ? (
                <TableCell className="w-8">
                  <input
                    type="checkbox"
                    className="size-4"
                    aria-label={`Select ${product.name}`}
                    checked={selection.selected.has(product.id)}
                    onChange={() => selection.onToggle(product.id)}
                  />
                </TableCell>
              ) : null}
              <TableCell className="max-w-72">
                <div className="flex items-center gap-3">
                  {product.images[0] ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={product.images[0]}
                      alt=""
                      className="size-10 shrink-0 rounded-md border object-cover"
                      loading="lazy"
                    />
                  ) : (
                    <span className="flex size-10 shrink-0 items-center justify-center rounded-md border bg-muted text-xs text-muted-foreground">
                      —
                    </span>
                  )}
                  <div className="min-w-0">
                    <Link
                      href={`/products/${product.id}`}
                      className="block truncate font-medium hover:text-brand hover:underline"
                    >
                      {product.name}
                    </Link>
                    <div className="flex items-center gap-2 overflow-hidden text-xs whitespace-nowrap text-muted-foreground">
                      <span className="capitalize">{product.platform}</span>
                      {product.platform_product_id ? (
                        <span className="font-mono">· {product.platform_product_id}</span>
                      ) : null}
                      {product.product_url ? (
                        <a
                          href={product.product_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1 hover:text-foreground"
                        >
                          <ExternalLink className="size-3" /> link
                        </a>
                      ) : null}
                    </div>
                  </div>
                </div>
              </TableCell>
              <TableCell className="text-xs whitespace-nowrap">
                {product.category_ai_state === "pending" ? (
                  <span className="text-muted-foreground">AI is choosing…</span>
                ) : product.category_name ? (
                  <>
                    {product.category_name}
                    {product.category_origin === "ai" ? (
                      <span className="text-muted-foreground"> · AI</span>
                    ) : null}
                  </>
                ) : (
                  <span className="text-muted-foreground">
                    {product.category_ai_state === "failed"
                      ? "AI could not choose"
                      : product.category_origin === "ai"
                        ? "no fit (AI)"
                        : product.category_origin === "operator"
                          ? "none"
                          : "not filed yet"}
                  </span>
                )}
              </TableCell>
              <TableCell>
                <ProductStepBadge step={stepOf.get(product.id)} />
              </TableCell>
              <TableCell className="text-right font-mono text-xs">
                {formatMoney(product.observed_price, product.currency)}
              </TableCell>
              <TableCell className="text-right font-mono text-xs">
                {product.estimated_commission_rate || product.estimated_commission_amount ? (
                  <>
                    {formatPercent(product.estimated_commission_rate)}
                    {product.estimated_commission_amount ? (
                      <span className="text-muted-foreground">
                        {" "}
                        · {formatMoney(product.estimated_commission_amount, product.currency)}
                      </span>
                    ) : null}
                  </>
                ) : (
                  <span className="text-muted-foreground">unknown</span>
                )}
              </TableCell>
              <TableCell className="text-right">
                <span className="inline-flex items-center gap-1 font-mono text-xs">
                  <Film className="size-3 text-muted-foreground" /> {product.media_count}
                </span>
              </TableCell>
              <TableCell className="text-xs whitespace-nowrap text-muted-foreground">
                {formatRelative(product.updated_at)}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export function ProductTableSkeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div
      className="space-y-2 rounded-xl border bg-card p-4"
      aria-busy
      aria-label="Loading products"
    >
      {Array.from({ length: rows }).map((_, index) => (
        <Skeleton key={index} className="h-10 w-full" />
      ))}
    </div>
  );
}
