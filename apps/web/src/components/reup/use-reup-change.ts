"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { reupQueries } from "@/lib/api/reup";

/** A Reup change: refreshes every Reup list, says what happened, reports errors. */
export function useReupChange<T, R>(
  run: (value: T) => Promise<R>,
  done: (result: R) => string | undefined,
  after?: (result: R) => void,
) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: (result) => {
      void client.invalidateQueries({ queryKey: reupQueries.all() });
      const text = done(result);
      if (text) toast.success(text);
      after?.(result);
    },
    onError: (error) => toast.error(error.message),
  });
}
