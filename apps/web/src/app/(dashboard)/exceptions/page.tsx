import type { Metadata } from "next";
import { Suspense } from "react";

import { ExceptionsView } from "@/components/autopilot/exceptions-view";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Exceptions" };

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 rounded-xl" />}>
      <ExceptionsView />
    </Suspense>
  );
}
