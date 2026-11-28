import type { Metadata } from "next";
import { Suspense } from "react";

import { AreaTabs } from "@/components/layout/area-tabs";

import { PurchasesPage } from "@/components/procurement/purchases-page";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Purchases" };

export default function Page() {
  return (
    <div className="space-y-4">
      <AreaTabs area="products" />
      <Suspense fallback={<Skeleton className="h-96 rounded-xl" />}>
        <PurchasesPage />
      </Suspense>
    </div>
  );
}
