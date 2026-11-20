import type { DashboardPage } from "@/api/dashboards";

/**
 * How the address names the record that is open: one parameter per kind of record, whose value is
 * the record's own identity.
 *
 *     /statistics/problems?range=last-month&problem=c10d71510deb000d0000000000000006
 *
 * Every record's details - a ticket's, a request's, a problem's, an activity's - are a place of
 * their own: opening one is an entry in the history, the address is the record's, a link to it
 * opens the same record over the same page, Back closes it and Forward opens it again. The name of
 * the parameter says what kind of record it is, so the address stays true whichever page is behind
 * the dialog (the search in the header opens a problem over the Tickets page, if that is where the
 * reader was). `activity` is the name the coordination page has always used.
 *
 * The identity is the record's `sys_id` - the one thing about a record that never changes; its
 * number can be reissued and its title edited. Only one record is open at a time.
 */

export const RECORD_KINDS = ["incident", "request", "problem", "activity"] as const;
export type RecordKind = (typeof RECORD_KINDS)[number];

/** The kind of record each dashboard page opens in full. */
export const KIND_OF_PAGE: Record<DashboardPage, RecordKind> = {
  incidents: "incident",
  requests: "request",
  problems: "problem",
};

/** The dashboard page behind a kind that has one (an activity has its own dialog). */
export function pageOfKind(kind: RecordKind): DashboardPage | null {
  switch (kind) {
    case "incident":
      return "incidents";
    case "request":
      return "requests";
    case "problem":
      return "problems";
    default:
      return null;
  }
}

/** What an identity may look like in an address: one token, nothing that could end the parameter. */
const IDENTITY = /^[^\s/?#&=%]{1,64}$/;

export interface OpenRecordRef {
  kind: RecordKind;
  sysId: string;
}

/**
 * The record the parameters say is open, or none. A value that cannot be an identity says nothing;
 * when several kinds are named (a hand-made address), the first in the order above is the one.
 */
export function parseRecordParams(params: URLSearchParams): OpenRecordRef | null {
  for (const kind of RECORD_KINDS) {
    const value = params.get(kind)?.trim() ?? "";
    if (IDENTITY.test(value)) return { kind, sysId: value };
  }
  return null;
}

/**
 * The kinds the page at `pathname` shows the record of itself. A page puts its own dialog in its
 * own place; the shell shows every other kind (a problem found with the header's search while the
 * reader is on the Tickets page), so every record's address opens on every page.
 */
const OWNED: readonly { path: string; kinds: readonly RecordKind[] }[] = [
  { path: "/statistics/incidents", kinds: ["incident"] },
  { path: "/statistics/requests", kinds: ["request"] },
  { path: "/statistics/problems", kinds: ["problem"] },
  { path: "/statistics/changes", kinds: ["activity"] },
  { path: "/coordination", kinds: ["activity"] },
];

export function kindsOwnedBy(pathname: string): readonly RecordKind[] {
  const found = OWNED.find(
    (item) => pathname === item.path || pathname.startsWith(`${item.path}/`),
  );
  return found?.kinds ?? [];
}

/** The kinds the shell shows on this page: the ones the page does not show itself. */
export function kindsLeftToShell(pathname: string): readonly RecordKind[] {
  const owned = kindsOwnedBy(pathname);
  return RECORD_KINDS.filter((kind) => !owned.includes(kind));
}
