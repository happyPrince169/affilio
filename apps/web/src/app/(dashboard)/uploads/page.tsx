import type { Metadata } from "next";

import { AreaTabs } from "@/components/layout/area-tabs";

import { UploadVideos } from "@/components/uploads/upload-videos";

export const metadata: Metadata = { title: "Upload videos" };

export default function UploadsPage() {
  return (
    <div className="space-y-4">
      <AreaTabs area="videos" />
      <UploadVideos />
    </div>
  );
}
