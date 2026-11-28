import type { Metadata } from "next";
import { Suspense } from "react";

import { AreaTabs } from "@/components/layout/area-tabs";

import { ProductCatalog } from "@/components/products/product-catalog";
import { ProductTableSkeleton } from "@/components/products/product-table";

export const metadata: Metadata = { title: "Products" };

export default function ProductsPage() {
  return (
    <div className="space-y-4">
      <AreaTabs area="products" />
      <Suspense fallback={<ProductTableSkeleton />}>
        <ProductCatalog />
      </Suspense>
    </div>
  );
}
