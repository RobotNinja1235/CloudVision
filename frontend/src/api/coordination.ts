import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import type {
  ActivitiesResponse,
  ActivityDetail,
  CoordinationActivity,
  FieldValue,
  RelatedSection,
} from "@/types/coordination";

import { apiFetch } from "./client";

/**
 * Activity coordination queries.
 *
 * **Keyed by exactly what they answer.** The board by its window of dates and
 * zone, a record by its identity, a section by record and key. A response that
 * arrives after the reader has moved on lands in the cache entry it belongs to
 * and never repaints the view that replaced it - which is how a slow "next
 * week" cannot overwrite a month the reader has since opened, and record A's
 * rollback steps cannot appear under record B's title.
 *
 * Responses are shape-checked before they are cached, as the other pages do:
 * a malformed body fails its own panel instead of throwing during render.
 */

export const COORDINATION_QUERY_ROOT = "coordination";

export class CoordinationResponseError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "CoordinationResponseError";
  }
}

function fail(what: string): never {
  throw new CoordinationResponseError(`Malformed coordination response: ${what}`);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function str(value: unknown, what: string): string {
  if (typeof value !== "string") fail(what);
  return value;
}

function nullableStr(value: unknown, what: string): string | null {
  if (value === null || value === undefined) return null;
  return str(value, what);
}

function nullableNum(value: unknown, what: string): number | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== "number" || !Number.isFinite(value)) fail(what);
  return value;
}

function instant(value: unknown, what: string): string {
  const text = str(value, what);
  if (Number.isNaN(Date.parse(text))) fail(what);
  return text;
}

function activity(value: unknown): CoordinationActivity {
  if (!isRecord(value)) fail("activity");
  const start = instant(value.planned_start, "activity.planned_start");
  const end = instant(value.planned_end, "activity.planned_end");
  // The server only returns drawable intervals; one that is not is a broken
  // contract, and drawing it would paint a bar the source never described.
  if (Date.parse(end) <= Date.parse(start)) fail("activity interval");
  return {
    sys_id: str(value.sys_id, "activity.sys_id"),
    number: nullableStr(value.number, "activity.number"),
    title: nullableStr(value.title, "activity.title"),
    team: nullableStr(value.team, "activity.team"),
    service: nullableStr(value.service, "activity.service"),
    planned_start: start,
    planned_end: end,
    u_state: nullableNum(value.u_state, "activity.u_state"),
    state_label: nullableStr(value.state_label, "activity.state_label"),
    u_type: nullableNum(value.u_type, "activity.u_type"),
    type_label: nullableStr(value.type_label, "activity.type_label"),
    change_type: nullableStr(value.change_type, "activity.change_type"),
    updated_at: nullableStr(value.updated_at, "activity.updated_at"),
  };
}

export function parseActivities(raw: unknown): ActivitiesResponse {
  if (!isRecord(raw) || !isRecord(raw.window)) fail("body");
  if (!Array.isArray(raw.items) || !Array.isArray(raw.schedule_issues)) fail("lists");
  if (raw.coverage !== "complete" && raw.coverage !== "partial") fail("coverage");
  const seen = new Set<string>();
  const items = raw.items.map(activity).filter((item) => {
    // One logical activity is one card, even if a source page repeated it.
    if (seen.has(item.sys_id)) return false;
    seen.add(item.sys_id);
    return true;
  });
  const total = nullableNum(raw.total, "total");
  const issueCount = nullableNum(raw.schedule_issue_count, "schedule_issue_count");
  if (total === null || issueCount === null) fail("counts");
  return {
    window: {
      start_date: str(raw.window.start_date, "window.start_date"),
      end_date_exclusive: str(raw.window.end_date_exclusive, "window.end_date_exclusive"),
      timezone: str(raw.window.timezone, "window.timezone"),
      start: instant(raw.window.start, "window.start"),
      end: instant(raw.window.end, "window.end"),
    },
    items,
    total,
    coverage: raw.coverage,
    excluded_states: Array.isArray(raw.excluded_states)
      ? raw.excluded_states.filter((v): v is number => typeof v === "number")
      : [],
    schedule_issues: raw.schedule_issues.map((issue) => {
      if (!isRecord(issue)) fail("schedule_issue");
      if (issue.problem !== "missing" && issue.problem !== "invalid")
        fail("schedule_issue.problem");
      return {
        sys_id: str(issue.sys_id, "issue.sys_id"),
        number: nullableStr(issue.number, "issue.number"),
        title: nullableStr(issue.title, "issue.title"),
        team: nullableStr(issue.team, "issue.team"),
        problem: issue.problem,
        planned_start: nullableStr(issue.planned_start, "issue.planned_start"),
        planned_end: nullableStr(issue.planned_end, "issue.planned_end"),
      };
    }),
    schedule_issue_count: issueCount,
    as_of: nullableStr(raw.as_of, "as_of"),
  };
}

function field(value: unknown, what: string): FieldValue {
  if (!isRecord(value)) fail(what);
  return {
    name: str(value.name, `${what}.name`),
    label: str(value.label, `${what}.label`),
    kind: str(value.kind, `${what}.kind`),
    value: nullableStr(value.value, `${what}.value`),
    display: nullableStr(value.display, `${what}.display`),
  };
}

function nullableField(value: unknown, what: string): FieldValue | null {
  return value === null || value === undefined ? null : field(value, what);
}

const FORM_STATES = ["loaded", "not_configured", "forbidden", "not_found", "error"] as const;
const SECTION_STATES = [
  "loaded",
  "unavailable",
  "unmapped",
  "forbidden",
  "not_configured",
  "error",
] as const;

export function parseDetail(raw: unknown): ActivityDetail {
  if (!isRecord(raw) || !isRecord(raw.summary) || !isRecord(raw.form)) fail("detail");
  const summary = raw.summary;
  const form = raw.form;
  if (!(FORM_STATES as readonly unknown[]).includes(form.state)) fail("form.state");
  if (!Array.isArray(form.sections) || !Array.isArray(form.narrative)) fail("form lists");
  if (!Array.isArray(raw.related_sections)) fail("related_sections");
  return {
    summary: {
      sys_id: str(summary.sys_id, "summary.sys_id"),
      number: nullableStr(summary.number, "summary.number"),
      title: nullableStr(summary.title, "summary.title"),
      team: nullableStr(summary.team, "summary.team"),
      service: nullableStr(summary.service, "summary.service"),
      planned_start: nullableStr(summary.planned_start, "summary.planned_start"),
      planned_end: nullableStr(summary.planned_end, "summary.planned_end"),
      u_state: nullableNum(summary.u_state, "summary.u_state"),
      state_label: nullableStr(summary.state_label, "summary.state_label"),
      u_type: nullableNum(summary.u_type, "summary.u_type"),
      type_label: nullableStr(summary.type_label, "summary.type_label"),
      planned_duration_seconds: nullableNum(summary.planned_duration_seconds, "summary.duration"),
      actual_start: nullableStr(summary.actual_start, "summary.actual_start"),
      actual_end: nullableStr(summary.actual_end, "summary.actual_end"),
      change_type: nullableStr(summary.change_type, "summary.change_type"),
    },
    form: {
      state: form.state as ActivityDetail["form"]["state"],
      sections: form.sections.map((section, i) => {
        if (!isRecord(section) || !Array.isArray(section.fields)) fail(`form.sections[${i}]`);
        return {
          caption: str(section.caption, `form.sections[${i}].caption`),
          fields: section.fields.map((f, j) => field(f, `form.sections[${i}].fields[${j}]`)),
        };
      }),
      narrative: form.narrative.map((f, i) => field(f, `form.narrative[${i}]`)),
      risk: nullableField(form.risk, "form.risk"),
      impact: nullableField(form.impact, "form.impact"),
      assigned_to: nullableField(form.assigned_to, "form.assigned_to"),
      actual_start: nullableField(form.actual_start, "form.actual_start"),
      actual_end: nullableField(form.actual_end, "form.actual_end"),
      excluded: Array.isArray(form.excluded)
        ? form.excluded.map((entry) => {
            if (!isRecord(entry)) fail("form.excluded");
            return {
              name: str(entry.name, "excluded.name"),
              reason: str(entry.reason, "excluded.reason"),
            };
          })
        : [],
      schedule_changed: form.schedule_changed === true,
      fetched_at: nullableStr(form.fetched_at, "form.fetched_at"),
    },
    related_sections: raw.related_sections.map((section) => {
      if (!isRecord(section)) fail("related_section");
      const layout = section.layout;
      if (layout !== "full" && layout !== "narrow" && layout !== "wide")
        fail("related_section.layout");
      return {
        key: str(section.key, "section.key"),
        table: str(section.table, "section.table"),
        label: str(section.label, "section.label"),
        technical_label: str(section.technical_label, "section.technical_label"),
        layout,
      };
    }),
  };
}

export function parseRelated(raw: unknown): RelatedSection {
  if (!isRecord(raw)) fail("related");
  if (!(SECTION_STATES as readonly unknown[]).includes(raw.state)) fail("related.state");
  if (!Array.isArray(raw.columns) || !Array.isArray(raw.rows)) fail("related lists");
  return {
    key: str(raw.key, "related.key"),
    table: str(raw.table, "related.table"),
    state: raw.state as RelatedSection["state"],
    reason: nullableStr(raw.reason, "related.reason"),
    parent_field: nullableStr(raw.parent_field, "related.parent_field"),
    relationship_source: nullableStr(raw.relationship_source, "related.relationship_source"),
    columns: raw.columns.map((column) => {
      if (!isRecord(column)) fail("related.column");
      return {
        name: str(column.name, "column.name"),
        label: str(column.label, "column.label"),
        kind: str(column.kind, "column.kind"),
      };
    }),
    rows: raw.rows.map((row) => {
      if (!isRecord(row) || !Array.isArray(row.cells)) fail("related.row");
      return {
        sys_id: str(row.sys_id, "row.sys_id"),
        cells: row.cells.map((cell, i) => field(cell, `row.cells[${i}]`)),
      };
    }),
    total: nullableNum(raw.total, "related.total"),
    offset: nullableNum(raw.offset, "related.offset") ?? 0,
    limit: nullableNum(raw.limit, "related.limit") ?? 0,
  };
}

export interface WindowRequest {
  startDate: string;
  endDateExclusive: string;
  timezone: string;
}

export function useCoordinationActivities(request: WindowRequest | null) {
  return useQuery({
    queryKey: [
      COORDINATION_QUERY_ROOT,
      "activities",
      request?.startDate,
      request?.endDateExclusive,
      request?.timezone,
    ],
    enabled: request !== null,
    queryFn: async ({ signal }) => {
      const params = new URLSearchParams({
        start_date: request!.startDate,
        end_date_exclusive: request!.endDateExclusive,
        timezone: request!.timezone,
      });
      return parseActivities(
        await apiFetch(`/activity-coordination/activities?${params}`, { signal }),
      );
    },
  });
}

export function useActivityDetail(sysId: string | null) {
  return useQuery({
    queryKey: [COORDINATION_QUERY_ROOT, "detail", sysId],
    enabled: sysId !== null,
    queryFn: async ({ signal }) =>
      parseDetail(
        await apiFetch(`/activity-coordination/activities/${encodeURIComponent(sysId!)}`, {
          signal,
        }),
      ),
  });
}

export const RELATED_PAGE_SIZE = 50;

export function useRelatedSection(sysId: string, key: string) {
  return useInfiniteQuery({
    queryKey: [COORDINATION_QUERY_ROOT, "related", sysId, key],
    initialPageParam: 0,
    queryFn: async ({ pageParam, signal }) => {
      const params = new URLSearchParams({
        offset: String(pageParam),
        limit: String(RELATED_PAGE_SIZE),
      });
      return parseRelated(
        await apiFetch(
          `/activity-coordination/activities/${encodeURIComponent(sysId)}/related/${encodeURIComponent(key)}?${params}`,
          { signal },
        ),
      );
    },
    getNextPageParam: (last) => {
      if (last.state !== "loaded" || last.total === null) return undefined;
      const next = last.offset + last.rows.length;
      return next < last.total && last.rows.length > 0 ? next : undefined;
    },
  });
}
