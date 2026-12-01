import type { Metadata } from "next";

import { AreaTabs } from "@/components/layout/area-tabs";
import { ReupView } from "@/components/reup/reup-view";

export const metadata: Metadata = { title: "Reup" };

export default function ReupPage() {
  return (
    <div className="space-y-4">
      <AreaTabs area="videos" />
      <ReupView />
    </div>
  );
}
