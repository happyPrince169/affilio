import type { Metadata } from "next";

import { AreaTabs } from "@/components/layout/area-tabs";
import { StudioView } from "@/components/studio/studio-view";

export const metadata: Metadata = { title: "Studio" };

export default function StudioPage() {
  return (
    <div className="space-y-4">
      <AreaTabs area="videos" />
      <StudioView />
    </div>
  );
}
