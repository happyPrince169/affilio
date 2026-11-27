import type { Metadata } from "next";
import { Suspense } from "react";

import { TodayView } from "@/components/autopilot/today-board";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Today" };

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 rounded-xl" />}>
      <TodayView />
    </Suspense>
  );
}
