"use client";

import type { ProductRemoval } from "@affilio/shared-types";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { autopilotQueries, removeProducts } from "@/lib/api/autopilot";
import { productQueries } from "@/lib/api/products";

const WHY: Record<ProductRemoval["kept"][number]["reason"], string> = {
  on_posts: "its link is on a post",
  purchased: "it was bought or asked for",
  in_production: "a production job names it",
};

/** "3 deleted" / "2 deleted, 1 kept: Áo polo (its link is on a post)". */
export function removalSummary(result: ProductRemoval): string {
  const deleted = `${result.deleted.length} deleted`;
  if (!result.kept.length) return deleted;
  const first = result.kept[0];
  const more = result.kept.length > 1 ? ` and ${result.kept.length - 1} more` : "";
  return `${deleted}, ${result.kept.length} kept: ${first?.name} (${first ? WHY[first.reason] : ""})${more}`;
}

/** The delete button for the ticked products. It always asks first, and says what is kept. */
export function DeleteProducts(props: { ids: string[]; onDone: (kept: string[]) => void }) {
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const count = props.ids.length;
  const remove = useMutation({
    mutationFn: () => removeProducts(props.ids),
    onSuccess: (result) => {
      const text = removalSummary(result);
      if (result.kept.length) toast.warning(text, { duration: 10_000 });
      else toast.success(text);
      props.onDone(result.kept.map((k) => k.product_id));
      void queryClient.invalidateQueries({ queryKey: productQueries.all() });
      void queryClient.invalidateQueries({ queryKey: autopilotQueries.productSteps().queryKey });
    },
    onError: (error: Error) => toast.error("Could not delete", { description: error.message }),
  });
  return (
    <>
      <Button
        size="sm"
        variant="destructive"
        disabled={count === 0 || remove.isPending}
        onClick={() => setAsking(true)}
      >
        <Trash2 /> Delete {count || ""}
      </Button>
      <AlertDialog open={asking} onOpenChange={setAsking}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Delete {count} product{count === 1 ? "" : "s"} for good?
            </AlertDialogTitle>
            <AlertDialogDescription>
              They are removed from AFFILIO with their links to videos; the videos stay. This cannot
              be undone. A product that is on a post, was bought, or is in a production job is kept
              and you are told which.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep them</AlertDialogCancel>
            <AlertDialogAction onClick={() => remove.mutate()}>Delete</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
