import { QueryClient } from "@tanstack/react-query";

/**
 * Conservative defaults: a small bounded retry count, no infinite retry loop,
 * and no refetching purely because the window regained focus.
 */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: 1,
        refetchOnWindowFocus: false,
        staleTime: 10_000,
      },
    },
  });
}
