import { useQuery } from "@tanstack/react-query";

import { resolveTeamLabel } from "@/features/teams/identity";
import type { MappingStatus } from "@/types/analytics";

import { apiFetch } from "./client";

/**
 * The teams a dashboard's selector offers.
 *
 * Tickets, Requests and Faults each filter by one ServiceNow assignment group,
 * and each asks its own endpoint which groups its own mirror holds - a page
 * offers the teams of its own population, not the company's. The answer is not
 * scoped to the selected range: choosing a team has to stay possible when the
 * range is narrow, because widening it to look for that team is the point.
 *
 * The **identity** is the option's value and the **name** is only its label. A
 * group nobody can name is still offered, under its identity, because dropping
 * it would make the work it owns impossible to isolate.
 */

export type TeamOptionsSource = "incidents" | "requests" | "problems";

export interface TeamOption {
  /** The ServiceNow `sys_id`, which is what the page sends back as `team`. */
  team_id: string;
  team_name: string | null;
  mapping_status: MappingStatus;
}

export class MalformedTeamOptionsError extends Error {
  constructor(what: string) {
    super(`תגובת שרת לא תקינה: ${what}`);
    this.name = "MalformedTeamOptionsError";
  }
}

function fail(what: string): never {
  throw new MalformedTeamOptionsError(what);
}

const STATES: readonly string[] = ["mapped", "unmapped", "ambiguous"];

/**
 * Checks the contract's invariants, not only its field types.
 *
 * A named option must be a `mapped` one and an unnamed option must not be: a
 * name beside "ambiguous" would be the page choosing between two claimants, and
 * a `mapped` group with no name would render as an unlabelled choice. An
 * identity may appear once - two options with one value are two rows that select
 * the same thing - and "unassigned" is never an option, because it has no
 * identity to filter by.
 */
export function validateTeamOptions(value: unknown): TeamOption[] {
  if (
    typeof value !== "object" ||
    value === null ||
    !Array.isArray((value as { teams?: unknown }).teams)
  ) {
    fail("רשימת הצוותים חסרה");
  }
  const seen = new Set<string>();
  const teams = (value as { teams: unknown[] }).teams.map((item) => {
    if (typeof item !== "object" || item === null) {
      fail("אפשרות צוות שגויה");
    }
    const option = item as Record<string, unknown>;
    if (typeof option.team_id !== "string" || option.team_id.length === 0) {
      fail("לאפשרות צוות אין מזהה");
    }
    if (option.team_name !== null && typeof option.team_name !== "string") {
      fail("שם הצוות שגוי");
    }
    if (typeof option.mapping_status !== "string" || !STATES.includes(option.mapping_status)) {
      fail("מצב מיפוי הצוות שגוי");
    }
    if ((option.team_name !== null) !== (option.mapping_status === "mapped")) {
      fail("שם הצוות אינו מתיישב עם מצב המיפוי");
    }
    if (seen.has(option.team_id)) {
      fail("צוות מופיע פעמיים ברשימה");
    }
    seen.add(option.team_id);
    return option as unknown as TeamOption;
  });
  return teams;
}

/** What one option is called: the shared rule, so a team reads the same on its bar. */
export function teamOptionLabel(option: TeamOption): string {
  return resolveTeamLabel(option);
}

export function useTeamOptions(source: TeamOptionsSource) {
  return useQuery({
    queryKey: ["team-options", source] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }): Promise<TeamOption[]> =>
      validateTeamOptions(await apiFetch<unknown>(`/analytics/${source}/teams`, { signal })),
    // The list changes when a sync brings in a new group, not while someone is
    // reading a dashboard.
    staleTime: 5 * 60 * 1000,
  });
}
