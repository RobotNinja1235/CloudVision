import { useCallback } from "react";

import { TEAM_KEY, parseTeam, setOrDelete } from "@/features/dashboards/filterParams";
import { useUrlParams } from "@/features/dashboards/useUrlParams";

/**
 * The page's team, and the address is where it lives.
 *
 * Tickets, Requests and Faults narrow to one assignment group the way the
 * Change dashboard does, and for the same reason the group sits in the URL: Back,
 * Forward, refresh and a pasted link all put the page back where it was, because
 * the page derives its team from the address on every render instead of keeping
 * a copy that can disagree with it.
 *
 * "Every team" is the **absence** of the parameter, not `team=all`. A sentinel
 * would be a second spelling of the default, and the two would eventually
 * disagree about what a bare address means.
 *
 * The range is not here. It stays in the shared provider the shell mounts, so a
 * range picked on one dashboard follows the reader to the next; a team is a
 * property of the page being read, and each dashboard has its own.
 */

export interface TeamParam {
  /** The selected group's identity, or null for every team. */
  team: string | null;
  setTeam: (team: string | null) => void;
}

export function useTeamParam(): TeamParam {
  const { params, write } = useUrlParams();
  // An identity longer than the API accepts is not a team. It is treated as no
  // selection rather than sent, so a mangled link lands on the page and not on
  // a wall of validation errors.
  const team = parseTeam(params);

  const setTeam = useCallback(
    (next: string | null) => write((draft) => setOrDelete(draft, TEAM_KEY, next)),
    [write],
  );

  return { team, setTeam };
}
