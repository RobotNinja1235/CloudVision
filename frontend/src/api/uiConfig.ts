import { useQuery } from "@tanstack/react-query";

import { isValidTimeZone } from "@/features/time-range/zonedTime";

import { apiFetch } from "./client";

/**
 * Non-secret configuration the shell needs at startup.
 *
 * One field, because one field is what the frontend uses. An endpoint that
 * returns more than its consumer reads is a contract nobody is checking, and
 * the extra value drifts out of date without anything noticing.
 */
export interface UiConfig {
  timezone: string;
}

export const UI_CONFIG_QUERY_KEY = ["ui-config"] as const;

/**
 * The zone used until the backend answers, and if it never does.
 *
 * Deliberately the configured product default rather than the browser's zone.
 * Falling back to `Intl.DateTimeFormat().resolvedOptions().timeZone` would make
 * a dashboard silently answer for whichever day the viewer's laptop is on -
 * the exact failure the application timezone exists to prevent, and invisible,
 * because every date would still look plausible.
 */
export const FALLBACK_TIMEZONE = "Asia/Jerusalem";

/**
 * A timezone this platform can actually use, or the product fallback.
 *
 * The backend validates `APP_TIMEZONE` at settings construction, so a bad
 * value should never get this far. This is defence against contract drift, and
 * it is cheap: an unrecognised zone handed to `Intl` throws a `RangeError`,
 * and doing that during render takes the whole shell down over a configuration
 * typo. Falling back keeps the product usable and keeps the choice explicit -
 * it never becomes the browser's zone.
 */
export function usableTimezone(candidate: unknown): string {
  return typeof candidate === "string" && isValidTimeZone(candidate)
    ? candidate
    : FALLBACK_TIMEZONE;
}

export async function fetchUiConfig(): Promise<UiConfig> {
  // Validated at the parsing boundary, so nothing downstream has to wonder
  // whether the zone it was handed is real.
  const raw = await apiFetch<Partial<UiConfig> | undefined>("/ui-config");
  return { timezone: usableTimezone(raw?.timezone) };
}

export function useUiConfig() {
  return useQuery({
    queryKey: UI_CONFIG_QUERY_KEY,
    queryFn: fetchUiConfig,
    // Deployment configuration does not change while a tab is open.
    staleTime: Infinity,
  });
}
