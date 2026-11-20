import { vi } from "vitest";

import { jsonResponse } from "./testUtils";

/**
 * What the three dashboards' tests share: response builders in the shape the API sends, and a
 * `fetch` stub that answers by path and records every URL it was asked for.
 *
 * The builders produce *valid* payloads and nothing else; a test for a malformed one writes it by
 * hand, because the point of that test is the one field that is wrong.
 */

export const RANGE = {
  start: "2026-09-13T00:00:00+03:00",
  end: "2026-10-13T00:00:00+03:00",
  timezone: "Asia/Jerusalem",
};

export const UI_CONFIG = {
  timezone: "Asia/Jerusalem",
  servicenow_base_url: "https://example.service-now.com",
};

export type Team = {
  team_id: string | null;
  team_name: string | null;
  mapping_status: "mapped" | "unmapped" | "ambiguous" | "none";
};

export const team = (name: string, id = name.toLowerCase().padEnd(32, "0").slice(0, 32)): Team => ({
  team_id: id,
  team_name: name,
  mapping_status: "mapped",
});

export const TEAM_OPTIONS = {
  teams: [team("Help Desk"), team("Network"), team("Data")],
};

export function board(
  stages: [string, string, number][],
  extra: { unclassified?: number; unsupported?: number; impacts?: string[] } = {},
) {
  const total = stages.reduce((sum, [, , count]) => sum + count, 0);
  return {
    applied_range: RANGE,
    impacts: extra.impacts ?? [],
    stages: stages.map(([key, label, count]) => ({
      key,
      label,
      count,
      share: total === 0 ? null : count / total,
    })),
    total,
    unclassified_count: extra.unclassified ?? 0,
    unsupported_count: extra.unsupported ?? 0,
  };
}

export const TICKET_BOARD = board([
  ["new", "חדש", 3],
  ["awaiting_caller", "ממתין לפונה", 5],
  ["in_progress", "בטיפול", 8],
  ["closed", "נסגר", 4],
]);

export const REQUEST_BOARD = board([
  ["open", "נפתחה", 4],
  ["awaiting_caller", "ממתין לפונה", 6],
  ["in_progress", "בטיפול", 7],
  ["closed", "נסגרה", 3],
]);

export const PROBLEM_BOARD = board([
  ["investigating", "בתחקור", 7],
  ["resolved", "נפתר", 13],
]);

export function duration(
  overrides: Partial<{
    teams: unknown[];
    records: unknown[];
    measured_count: number;
    population_count: number;
    basis: unknown;
  }> = {},
) {
  return {
    applied_range: RANGE,
    impacts: [],
    teams: [{ ...team("Help Desk"), average_seconds: 110 * 60, count: 4 }],
    records: [
      {
        ...team("Network"),
        sys_id: "r1",
        number: "INC0010186",
        short_description: "שגיאות גישה לשירות API Gateway",
        impact: "high",
        impact_label: "High",
        opened_at: "2026-10-04T10:13:39Z",
        ended_at: "2026-10-04T16:13:39Z",
        duration_seconds: 4 * 3600 + 32 * 60,
      },
      {
        ...team("Data"),
        sys_id: "r2",
        number: "INC0010189",
        short_description: null,
        impact: null,
        impact_label: null,
        opened_at: "2026-10-08T08:04:40Z",
        ended_at: null,
        duration_seconds: 30 * 60,
      },
    ],
    measured_count: 2,
    population_count: 4,
    ...overrides,
  };
}

export function statusRecords(
  overrides: Partial<{
    status_key: string;
    status_label: string;
    total: number;
    offset: number;
    limit: number;
    date_kind: string;
    records: unknown[];
    requester: string | null;
    status: string | null;
    reason: string | null;
  }> = {},
) {
  return {
    applied_range: RANGE,
    impacts: [],
    requester: null,
    status_key: "in_progress",
    status_label: "בטיפול",
    total: 1,
    offset: 0,
    limit: 10,
    date_kind: "opened",
    records: [
      {
        ...team("Network"),
        sys_id: "s1",
        number: "INC0010186",
        short_description: "שגיאות גישה לשירות API Gateway",
        impact: "high",
        impact_label: "High",
        date: "2026-10-04T10:13:39Z",
      },
    ],
    status: null,
    reason: null,
    ...overrides,
  };
}

/** `count` records numbered from `from`, for a list that needs more than one page. */
export function manyRecords(count: number, from = 1) {
  return Array.from({ length: count }, (_, index) => ({
    ...team("Network"),
    sys_id: `m${from + index}`,
    number: `INC${String(from + index).padStart(7, "0")}`,
    short_description: `רשומה ${from + index}`,
    impact: "normal",
    impact_label: "Normal",
    date: "2026-10-04T10:13:39Z",
  }));
}

export function falseUrgent(
  overrides: Partial<{
    status: string;
    reason: string | null;
    teams: unknown[];
    total: number;
    population_count: number;
    checked_count: number;
    definition_count: number;
    similar_definitions: { sys_id: string; name: string | null }[];
    sla_sys_id: string | null;
    environment_unknown_count: number;
    unknown_counted: boolean;
    production_excluded_count: number;
  }> = {},
) {
  return {
    applied_range: RANGE,
    impacts: [],
    status: "available",
    reason: null,
    sla_name: "Priority Critical - Iron Swords",
    sla_sys_id: null,
    similar_definitions: [],
    definition_count: 1,
    teams: [
      { ...team("Help Desk"), count: 5 },
      { ...team("Network"), count: 2 },
    ],
    total: 7,
    population_count: 20,
    checked_count: 20,
    environment_unknown_count: 0,
    unknown_counted: false,
    production_excluded_count: 0,
    ...overrides,
  };
}

export function resource(
  kind: string,
  unit: string,
  overrides: Partial<{
    projects: unknown[];
    requests: unknown[];
    measured_count: number;
    population_count: number;
    total_quantity: number | null;
  }> = {},
) {
  return {
    applied_range: RANGE,
    impacts: [],
    resource: kind,
    unit,
    // The cards are about the closed requests only: every request the server sends is closed.
    status_key: "closed",
    total_quantity: 25,
    projects: [
      { project_id: "p1", project: "Data Lake", total: 20, request_count: 2 },
      { project_id: null, project: null, total: 5, request_count: 1 },
    ],
    requests: [
      {
        ...team("Help Desk"),
        sys_id: "q1",
        number: "RITM0010081",
        short_description: "הגדלת Object Storage לפרויקט Data Lake",
        project_id: "p1",
        project: "Data Lake",
        quantity: 10,
        opened_at: "2026-06-12T09:30:00Z",
        status_key: "closed",
        status_label: "נסגרה",
        status_value: "3",
      },
      {
        ...team("Network"),
        sys_id: "q2",
        number: "RITM0010082",
        short_description: "בקשה",
        project_id: null,
        project: null,
        quantity: 5,
        opened_at: null,
        status_key: "closed",
        status_label: "נסגרה",
        status_value: "3",
      },
    ],
    measured_count: 2,
    population_count: 6,
    ...overrides,
  };
}

export const NATURE = {
  applied_range: RANGE,
  natures: [
    { key: "configuration", label: "שגיאת תצורה", count: 3 },
    { key: "infrastructure", label: "כשל תשתית", count: 2 },
  ],
  teams: [
    {
      ...team("Network"),
      total: 3,
      natures: [
        { key: "configuration", label: "שגיאת תצורה", count: 2 },
        { key: "infrastructure", label: "כשל תשתית", count: 1 },
      ],
    },
    {
      ...team("Data"),
      total: 2,
      natures: [
        { key: "configuration", label: "שגיאת תצורה", count: 1 },
        { key: "infrastructure", label: "כשל תשתית", count: 1 },
      ],
    },
  ],
  classified_count: 5,
  unclassified_count: 2,
};

/**
 * A `fetch` stub that answers by the end of the path. Every URL asked for is recorded, so a test
 * can say which request carried which filter.
 */
export function stubApi(routes: Record<string, unknown | (() => Response)>) {
  const asked: string[] = [];
  vi.stubGlobal("fetch", vi.fn());
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    asked.push(url);
    const path = new URL(url).pathname;
    for (const [suffix, body] of Object.entries(routes)) {
      if (path.endsWith(suffix)) {
        return typeof body === "function" ? (body as () => Response)() : jsonResponse(body);
      }
    }
    return jsonResponse({});
  });
  return {
    asked,
    to: (suffix: string) => asked.filter((url) => new URL(url).pathname.endsWith(suffix)),
  };
}

export const params = (url: string) => new URL(url).searchParams;
