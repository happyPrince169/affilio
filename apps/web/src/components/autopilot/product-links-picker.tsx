"use client";

import type { ProductSummary } from "@affilio/shared-types";
import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { useEffect, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { productQueries } from "@/lib/api/products";

export const MAX_POST_PRODUCTS = 5;

export interface PickedProduct {
  id: string;
  name: string;
}

/** Products (and so affiliate links, one comment each) attached to a post on Today. */
export function ProductLinksPicker({
  value,
  onChange,
  disabled,
}: {
  value: PickedProduct[];
  onChange: (next: PickedProduct[]) => void;
  disabled?: boolean;
}) {
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  useEffect(() => {
    const handle = setTimeout(() => setQ(search.trim()), 300);
    return () => clearTimeout(handle);
  }, [search]);
  const results = useQuery({
    ...productQueries.list({ q, page: 1 }),
    enabled: q.length >= 2,
  });
  const taken = new Set(value.map((p) => p.id));
  const full = value.length >= MAX_POST_PRODUCTS;
  const options = (results.data?.items ?? []).filter((p) => !taken.has(p.id)).slice(0, 6);

  const add = (product: ProductSummary) => {
    if (full || !product.affiliate_url) return;
    onChange([...value, { id: product.id, name: product.name }]);
    setSearch("");
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1.5">
        {value.length === 0 ? (
          <span className="text-xs text-muted-foreground">No link: posted without a comment.</span>
        ) : (
          value.map((p, i) => (
            <Badge key={p.id} variant="secondary" className="gap-1">
              {i + 1}. {p.name}
              <button
                type="button"
                className="rounded-sm hover:text-destructive"
                onClick={() => onChange(value.filter((v) => v.id !== p.id))}
                disabled={disabled}
                aria-label={`Remove ${p.name}`}
              >
                <X className="size-3" />
              </button>
            </Badge>
          ))
        )}
      </div>
      {!full ? (
        <div className="relative">
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Add a product (type 2+ letters)…"
            disabled={disabled}
            aria-label="Search products to add"
          />
          {q.length >= 2 && options.length ? (
            <ul className="absolute z-10 mt-1 w-full overflow-hidden rounded-lg border bg-popover shadow-md">
              {options.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-accent disabled:opacity-50"
                    onClick={() => add(p)}
                    disabled={!p.affiliate_url}
                    title={p.affiliate_url ? p.affiliate_url : "No affiliate link"}
                  >
                    <Plus className="size-3.5 shrink-0" />
                    <span className="truncate">{p.name}</span>
                    {!p.affiliate_url ? (
                      <span className="ml-auto text-xs text-muted-foreground">no link</span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">At most {MAX_POST_PRODUCTS} links per post.</p>
      )}
    </div>
  );
}
