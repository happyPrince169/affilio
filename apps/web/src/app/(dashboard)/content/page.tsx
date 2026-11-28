import type { Metadata } from "next";
import { Suspense } from "react";

import { AreaTabs } from "@/components/layout/area-tabs";

import { ContentLibrary } from "@/components/media/content-library";
import { MediaGridSkeleton } from "@/components/media/media-grid";

export const metadata: Metadata = { title: "Videos" };

export default function ContentLibraryPage() {
  // useSearchParams() inside ContentLibrary requires a Suspense boundary for prerendering.
  return (
    <div className="space-y-4">
      <AreaTabs area="videos" />
      <Suspense fallback={<MediaGridSkeleton />}>
        <ContentLibrary />
      </Suspense>
    </div>
  );
}
