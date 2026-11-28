import Link from "next/link";
import { Suspense } from "react";

import { BrandLogo } from "@/components/brand/brand-logo";
import { SidebarNav } from "@/components/layout/sidebar-nav";
import { siteConfig } from "@/config/site";

export function AppSidebar() {
  return (
    <aside className="fixed inset-y-0 left-0 z-30 hidden w-64 flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground lg:flex">
      <div className="flex h-16 items-center border-b px-5">
        <Link href="/" className="rounded-md outline-none focus-visible:ring-2">
          <BrandLogo />
        </Link>
      </div>

      <div className="flex-1 overflow-y-auto px-3 py-4">
        <Suspense fallback={null}>
          <SidebarNav />
        </Suspense>
      </div>

      <div className="border-t border-sidebar-border px-5 py-3 font-mono text-[11px] text-muted-foreground">
        v{siteConfig.version}
      </div>
    </aside>
  );
}
