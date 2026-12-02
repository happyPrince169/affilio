"use client";

import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReactQueryDevtools } from "@tanstack/react-query-devtools";
import { ThemeProvider } from "next-themes";
import { useState, type ReactNode } from "react";

import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { ApiError } from "@/lib/api/client";
import { askUsageConfirmation, usageFinalOf } from "@/lib/usage-prompt";

export function makeQueryClient() {
  return new QueryClient({
    // Any action refused for an unconfirmed Reup video asks once, then runs again.
    mutationCache: new MutationCache({
      onError: (error, variables, _result, mutation) => {
        const finalId = usageFinalOf(error);
        if (finalId)
          askUsageConfirmation({
            finalId,
            retry: () => mutation.execute(variables).catch(() => undefined),
          });
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        refetchOnWindowFocus: false,
        // 4xx responses are definitive (404, 401, 422): surface them immediately.
        retry: (failureCount, error) =>
          !(error instanceof ApiError && error.status < 500) && failureCount < 2,
      },
    },
  });
}

export function AppProviders({ children }: { children: ReactNode }) {
  // Create the client once per browser session; avoids sharing state across requests on the server.
  const [queryClient] = useState(makeQueryClient);

  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <QueryClientProvider client={queryClient}>
        <TooltipProvider delayDuration={200}>{children}</TooltipProvider>
        <Toaster richColors closeButton />
        <ReactQueryDevtools initialIsOpen={false} buttonPosition="bottom-right" />
      </QueryClientProvider>
    </ThemeProvider>
  );
}
