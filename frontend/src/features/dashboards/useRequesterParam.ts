import { useCallback } from "react";

import type { Requester } from "@/api/dashboards";

import { DEFAULT_REQUESTER, REQUESTER_KEY, parseRequester, setOrDelete } from "./filterParams";
import { useUrlParams } from "./useUrlParams";

/**
 * The page's type-of-requester selection, and the address is where it lives.
 *
 * Like the team and the Impact, it is read from the address on every render rather than copied
 * into state, so Back, Forward, refresh and a pasted link put the page back where it was. **The
 * customers are the absence of the parameter** - one spelling of the default; "all" is written - and a value that is not one of
 * the three kinds is ignored rather than sent: a mangled link lands on the page, not on an error.
 */
export function useRequesterParam(): {
  requester: Requester;
  setRequester: (kind: Requester) => void;
} {
  const { params, write } = useUrlParams();
  const requester = parseRequester(params);

  const setRequester = useCallback(
    (kind: Requester) =>
      write((draft) => setOrDelete(draft, REQUESTER_KEY, kind === DEFAULT_REQUESTER ? null : kind)),
    [write],
  );

  return { requester, setRequester };
}
