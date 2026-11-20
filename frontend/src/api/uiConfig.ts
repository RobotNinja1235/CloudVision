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
  /**
   * The ServiceNow instance's public base URL, or null when none is
   * configured.
   *
   * The host and nothing else. CloudVision's ServiceNow credentials live in
   * backend settings and are not allow-listed here; what the browser gets is
   * an address a person could type themselves, so the dashboard can link them
   * to a filtered list in their own session.
   */
  servicenow_base_url: string | null;
  /**
   * The DCI dashboard's address in Grafana, or null when none is configured.
   *
   * A link for a person to open, and nothing the application requests: the
   * browser never calls Grafana. Scheme, host, port and path only - the backend
   * strips everything else, and `usableBaseUrl` refuses anything that is not
   * http(s) on this side as well.
   */
  grafana_dashboard_url: string | null;
  /**
   * Where the header's "Sights" link goes, or null when none is configured (the link is then not
   * drawn). It lives in the backend's settings (`SIGHTS_URL`), not in this source: the owner changes
   * it without a rebuild, and the page's source carries no address of another site.
   */
  sights_url: string | null;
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

/** An absolute http(s) origin, or null. Anything else is discarded. */
export function usableBaseUrl(candidate: unknown): string | null {
  if (typeof candidate !== "string" || candidate === "") return null;
  try {
    const parsed = new URL(candidate);
    return parsed.protocol === "https:" || parsed.protocol === "http:" ? candidate : null;
  } catch {
    return null;
  }
}

export async function fetchUiConfig(): Promise<UiConfig> {
  // Validated at the parsing boundary, so nothing downstream has to wonder
  // whether the zone it was handed is real.
  const raw = await apiFetch<Partial<UiConfig> | undefined>("/ui-config");
  return {
    timezone: usableTimezone(raw?.timezone),
    // Only an absolute http(s) URL is kept. The value ends up in an `href`
    // the user clicks, and a relative or `javascript:` string there would be
    // navigation this application did not intend - cheap to check, and the
    // check is the only thing between the API and the address bar.
    servicenow_base_url: usableBaseUrl(raw?.servicenow_base_url),
    grafana_dashboard_url: usableBaseUrl(raw?.grafana_dashboard_url),
    sights_url: usableBaseUrl(raw?.sights_url),
  };
}

export function useUiConfig() {
  return useQuery({
    queryKey: UI_CONFIG_QUERY_KEY,
    queryFn: fetchUiConfig,
    // Deployment configuration does not change while a tab is open.
    staleTime: Infinity,
  });
}

/**
 * The zone every instant is shown in: the application's, never the reader's workstation's.
 *
 * It reads what the shell has already loaded and asks for nothing itself, so a component that only
 * needs the zone to write an instant (a message's source, a request's time) adds no request. Until
 * the configuration is there it is the application's own default.
 */
export function useAppTimeZone(): string {
  const { data } = useQuery({
    queryKey: UI_CONFIG_QUERY_KEY,
    queryFn: fetchUiConfig,
    staleTime: Infinity,
    enabled: false,
  });
  return data?.timezone ?? FALLBACK_TIMEZONE;
}
