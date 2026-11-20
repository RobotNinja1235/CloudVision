import { useCallback } from "react";

import { CLUSTER_KEY, parseCluster, setOrDelete } from "./filterParams";
import { useUrlParams } from "./useUrlParams";

/**
 * The Requests page's cluster selection, and the address is where it lives.
 *
 * Like the team, the Impact and the requester, it is read from the address on every render rather
 * than copied into state, so Back, Forward, refresh and a pasted link put the page back where it was,
 * and changing it writes the address (`?cluster=<name>`). **"Every cluster" is the absence of the
 * parameter** - one spelling of the default. A name is kept as it was written: it is data the page
 * offered, not a closed list, so one nobody carries narrows to an empty list instead of being quietly
 * replaced by "every cluster".
 */
export function useClusterParam(): {
  cluster: string | null;
  setCluster: (cluster: string | null) => void;
} {
  const { params, write } = useUrlParams();
  const cluster = parseCluster(params);

  const setCluster = useCallback(
    (next: string | null) => write((draft) => setOrDelete(draft, CLUSTER_KEY, next)),
    [write],
  );

  return { cluster, setCluster };
}
