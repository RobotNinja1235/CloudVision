import { useQuery } from "@tanstack/react-query";

import type { HealthResponse } from "@/types/health";

import { ApiError, apiFetchWithStatus } from "./client";

export const HEALTH_QUERY_KEY = ["health"] as const;

/**
 * Fetch backend health.
 *
 * A 503 is not treated as a transport failure: the backend deliberately
 * reports an unhealthy database with a structured body, and the UI shows the
 * backend-reported state rather than inferring it from connectivity alone.
 */
export async function fetchHealth(): Promise<HealthResponse> {
  const { status, body } = await apiFetchWithStatus<HealthResponse>("/health");

  if (status !== 200 && status !== 503) {
    throw new ApiError(`Unexpected health status ${status}`, status, body);
  }

  return body;
}

export function useHealth() {
  return useQuery({
    queryKey: HEALTH_QUERY_KEY,
    queryFn: fetchHealth,
    // Retry policy comes from the query client so it stays configurable in one
    // place; tests disable it to observe the failure state immediately.
    staleTime: 10_000,
    refetchInterval: 30_000,
  });
}
