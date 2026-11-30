"use client";

import type { MediaAssetDetail } from "@affilio/shared-types";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LoaderCircle, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth/auth-provider";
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
import { deleteVideo, fetchDeletionCheck, mediaQueries } from "@/lib/api/media";

/** Delete a video uploaded through AFFILIO. Always asks first; the server re-checks. */
export function DeleteVideoButton({ asset }: { asset: MediaAssetDetail }) {
  const { can } = useAuth();
  const router = useRouter();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const check = useQuery({
    queryKey: [...mediaQueries.all(), "deletion", asset.id],
    queryFn: () => fetchDeletionCheck(asset.id),
    enabled: open,
    staleTime: 0,
  });
  const remove = useMutation({
    mutationFn: () => deleteVideo(asset.id),
    onSuccess: () => {
      toast.success(`"${asset.title}" deleted`);
      void queryClient.invalidateQueries({ queryKey: mediaQueries.all() });
      router.push("/content");
    },
    onError: (error) => toast.error("Could not delete", { description: error.message }),
  });

  if (!can("approve") || asset.ingest_source !== "upload") return null;
  const allowed = check.data?.allowed === true;
  return (
    <>
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <Trash2 /> Delete
      </Button>
      <AlertDialog open={open} onOpenChange={setOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete &quot;{asset.title}&quot;?</AlertDialogTitle>
            <AlertDialogDescription>
              {check.isPending
                ? "Checking whether this video can be deleted…"
                : check.isError
                  ? check.error.message
                  : allowed
                    ? "The video, its file in AFFILIO's uploads folder and its thumbnail are removed for good. This cannot be undone."
                    : `This video cannot be deleted: ${check.data?.reason ?? "unknown reason"}`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            {allowed ? (
              <AlertDialogAction
                onClick={(event) => {
                  event.preventDefault();
                  remove.mutate();
                }}
                disabled={remove.isPending}
                className="bg-destructive text-white hover:bg-destructive/90"
              >
                {remove.isPending ? <LoaderCircle className="animate-spin" /> : <Trash2 />} Delete
                for good
              </AlertDialogAction>
            ) : null}
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
