"use client";

import type { ReupFinalCreate } from "@affilio/shared-types";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { fresh, type Transfer, useTransfers } from "@/components/reup/use-transfers";
import { reupApi, reupQueries } from "@/lib/api/reup";
import { completeUpload, fetchUpload, uploadChunk } from "@/lib/api/uploads";
import type { RunnerApi } from "@/lib/uploads/runner";

export type FinalChoices = Omit<ReupFinalCreate, "filename" | "size">;

export interface FinalItem extends Transfer {
  projectId: string;
  choices: FinalChoices;
}

// Started from the project (its sources come along); then an ordinary editor upload.
const api = (item: FinalItem): RunnerApi => ({
  createUpload: () =>
    reupApi.startFinal(item.projectId, {
      ...item.choices,
      filename: item.file.name,
      size: item.file.size,
    }),
  fetchUpload,
  uploadChunk,
  completeUpload,
});

export function useFinalUpload() {
  const client = useQueryClient();
  const { items, setItems, retry } = useTransfers<FinalItem>(api, () => {
    void client.invalidateQueries({ queryKey: reupQueries.all() });
  });
  const add = useCallback(
    (files: File[], projectId: string, choices: FinalChoices) =>
      setItems((all) => [
        ...all.filter((i) => i.state !== "sent"),
        ...files.map((file) => ({ ...fresh(file), projectId, choices })),
      ]),
    [setItems],
  );
  return { items, add, retry };
}
