"use client";

import type { ReupImportItem, SourceClass, UploadSession } from "@affilio/shared-types";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { fresh, type Transfer, useTransfers } from "@/components/reup/use-transfers";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { uploadChunk } from "@/lib/api/uploads";
import { isVideoFile } from "@/lib/uploads/queue";
import type { RunnerApi } from "@/lib/uploads/runner";

export {
  nextToStart,
  PARALLEL,
  type Progress,
  progressOf,
  WAITING,
} from "@/components/reup/use-transfers";

export interface LocalItem extends Transfer {
  workspaceId: string;
  sourceClass: SourceClass;
  batchId: string;
  /** Where the video came from, when known (a Douyin link). */
  item?: ReupImportItem;
}

// The runner speaks the editor upload protocol; an import answers with the fields it uses.
const api = (item: LocalItem): RunnerApi => ({
  createUpload: () =>
    reupApi.createImport({
      workspace_id: item.workspaceId,
      filename: item.file.name,
      size: item.file.size,
      batch_id: item.batchId,
      item: item.item ?? { source_class: item.sourceClass },
    }) as unknown as Promise<UploadSession>,
  fetchUpload: (id) => reupApi.fetchImport(id) as unknown as Promise<UploadSession>,
  uploadChunk,
  completeUpload: (id) => reupApi.completeImport(id) as unknown as Promise<UploadSession>,
});

export function useSourceImport() {
  const client = useQueryClient();
  const { items, setItems, retry } = useTransfers<LocalItem>(api, () => {
    void client.invalidateQueries({ queryKey: reupQueries.all() });
  });

  const add = useCallback(
    (
      files: File[],
      workspaceId: string,
      sourceClass: SourceClass,
      extensions: string[],
      item?: ReupImportItem,
    ) => {
      const videos = files.filter((f) => f.size > 0 && isVideoFile(f.name, extensions));
      const batchId = crypto.randomUUID();
      setItems((all) => [
        // A new import replaces the list of the previous one; unfinished files stay.
        ...all.filter((i) => i.state !== "sent"),
        ...videos.map((file) => ({ ...fresh(file), workspaceId, sourceClass, batchId, item })),
      ]);
      return { added: videos.length, skipped: files.length - videos.length };
    },
    [setItems],
  );

  return { items, add, retry };
}
