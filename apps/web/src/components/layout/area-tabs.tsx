"use client";

import { cn } from "cn";
import Link from "next/link";
import { usePathname } from "next/navigation";

/** Screens that belong to one menu item (R2.1), e.g. Products · Purchases. */
export const AREAS = {
  products: [
    { label: "Products", href: "/products" },
    { label: "Purchases", href: "/purchases" },
  ],
  videos: [
    { label: "Videos", href: "/content" },
    { label: "Upload videos", href: "/uploads" },
    { label: "Studio", href: "/studio" },
    { label: "Reup", href: "/reup" },
  ],
} as const;

export function AreaTabs({ area }: { area: keyof typeof AREAS }) {
  const pathname = usePathname();
  return (
    <nav aria-label="Section" className="inline-flex rounded-lg bg-muted p-1 text-sm">
      {AREAS[area].map((tab) => {
        const active = pathname === tab.href || pathname.startsWith(`${tab.href}/`);
        return (
          <Link
            key={tab.href}
            href={tab.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "rounded-md px-3 py-1.5 font-medium transition-colors outline-none focus-visible:ring-2",
              active
                ? "bg-background text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}
