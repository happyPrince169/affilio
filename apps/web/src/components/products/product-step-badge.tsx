import type { ProductStep, ProductStepName } from "@affilio/shared-types";

import { Badge } from "@/components/ui/badge";

/** The next step of a product in the workflow (R2.1), as the person should read it. */
export const STEP_LABEL: Record<ProductStepName, string> = {
  needs_video: "Needs video",
  waiting_sample: "Waiting for sample",
  video_not_approved: "Video not approved",
  ready: "Ready to post",
  published: "Posted",
};

const STEP_VARIANT: Record<ProductStepName, "default" | "secondary" | "outline"> = {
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

/** The affiliate link is optional (R1.8): without it the post has no link comment. */
export function ProductStepBadge({ step }: { step: ProductStep | undefined }) {
  if (!step) return <span className="text-xs text-muted-foreground">–</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      <Badge variant={STEP_VARIANT[step.step]}>{stepText(step)}</Badge>
      {!step.has_link ? (
        <span className="text-xs text-muted-foreground" title="Posts go out without a link comment">
          no link
        </span>
      ) : null}
    </span>
  );
}
