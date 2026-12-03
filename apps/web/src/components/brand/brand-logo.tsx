import { cn } from "cn";

import { FishMark } from "@/components/brand/fish-mark";
import { siteConfig } from "@/config/site";

interface BrandLogoProps {
  className?: string;
  showWordmark?: boolean;
}

export function BrandLogo({ className, showWordmark = true }: BrandLogoProps) {
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <FishMark className="size-8 shrink-0 rounded-lg shadow-sm ring-1 ring-foreground/10" />
      {showWordmark ? (
        <span className="flex flex-col leading-none">
          <span className="text-sm font-semibold tracking-[0.18em]">{siteConfig.name}</span>
          <span className="mt-0.5 text-[10px] font-medium tracking-wide text-muted-foreground uppercase">
            Affiliate Content OS
          </span>
        </span>
      ) : null}
    </div>
  );
}
