import { useEffect } from "react";

import { useTimeRange } from "@/features/time-range/timeRangeState";

import { canonicalParams, type FilterSpec } from "./filterParams";
import { useUrlParams } from "./useUrlParams";

/**
 * Put the page's address right, once.
 *
 * A link can name a range that is not one, a team twice, an Impact that is not a level, or no
 * range at all - the navigation links to bare paths, and the reader's range is what such a page
 * shows. Whatever the page is showing is already the state the address *means* (the filters read
 * it with a policy for every bad value), so this changes no request: it only makes the address say
 * what the page shows, so a link copied from it is the same page.
 *
 * It is a `replace`: a correction is not a place to go back to. It touches only the parameters the
 * page owns - the range, the team, and the Impact, requester and cluster where the page has them - and
 * leaves every other parameter, and the path, as they are. Once it has written, the address is its
 * own canonical form and nothing more is written.
 */
export function useDashboardUrl(spec: FilterSpec = {}): void {
  const { params, write } = useUrlParams();
  const shared = useTimeRange();
  const fallback = { preset: shared.preset, custom: shared.custom };
  const canonical = canonicalParams(params, spec, fallback).toString();
  const current = params.toString();

  useEffect(() => {
    if (canonical === current) return;
    write(
      (draft) => {
        for (const key of [...new Set(draft.keys())]) draft.delete(key);
        for (const [key, value] of new URLSearchParams(canonical)) draft.append(key, value);
      },
      { replace: true },
    );
  }, [canonical, current, write]);
}
