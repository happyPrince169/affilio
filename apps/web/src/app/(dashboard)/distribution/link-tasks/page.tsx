import type { Metadata } from "next";
import { Suspense } from "react";

import { LinkTasks } from "@/components/distribution/link-tasks";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Link tasks" };

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 rounded-xl" />}>
      <LinkTasks />
    </Suspense>
  );
}
