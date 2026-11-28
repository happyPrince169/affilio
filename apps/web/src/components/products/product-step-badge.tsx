import type { ProductStep, ProductStepName } from "@affilio/shared-types";

import { Badge } from "@/components/ui/badge";

/** The next step of a product in the workflow (R2.1), as the person should read it. */
export const STEP_LABEL: Record<ProductStepName, string> = {
  needs_link: "Needs affiliate link",
  needs_video: "Needs video",
  waiting_sample: "Waiting for sample",
  video_not_approved: "Video not approved",
  ready: "Ready to post",
  published: "Posted",
};

const STEP_VARIANT: Record<ProductStepName, "default" | "secondary" | "outline" | "destructive"> = {
  needs_link: "destructive",
  needs_video: "secondary",
  waiting_sample: "outline",
  video_not_approved: "secondary",
  ready: "default",
  published: "outline",
};

export function stepText(step: ProductStep): string {
  if (step.step === "published")
    return `${STEP_LABEL.published} · ${step.published_posts} post${step.published_posts === 1 ? "" : "s"}`;
  return STEP_LABEL[step.step];
}

export function ProductStepBadge({ step }: { step: ProductStep | undefined }) {
  if (!step) return <span className="text-xs text-muted-foreground">–</span>;
  return <Badge variant={STEP_VARIANT[step.step]}>{stepText(step)}</Badge>;
}
