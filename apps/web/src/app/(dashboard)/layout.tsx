import type { ReactNode } from "react";

import { RequireAuth } from "@/components/auth/auth-provider";
import { AppShell } from "@/components/layout/app-shell";
import { UsageConfirmHost } from "@/components/reup/usage-confirm";

export default function DashboardLayout({ children }: { children: ReactNode }) {
  return (
    <RequireAuth>
      <AppShell>{children}</AppShell>
      <UsageConfirmHost />
    </RequireAuth>
  );
}
