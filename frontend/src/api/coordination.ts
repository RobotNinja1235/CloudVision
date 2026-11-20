import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  ActivitiesResponse,
  ActivityRecord,
  ActivitySummary,
  Approval,
  AttachmentFile,
  AttachmentState,
  FileContentState,
  FileUpdateState,
  CoordinationActivity,
  FieldValue,
  FilesWindow,
  FilesWindowState,
  FormState,
  NatureSource,
  RecordAttachments,
  RecordForm,
  RecordFreshness,
  RecordNature,
  RecordSection,
  RecordSimilar,
  RecordsResponse,
  RelatedColumn,
  RelatedRow,
  RelatedSection,
  SearchResponse,
  SectionLayout,
  SectionState,
  SimilarActivity,
  SimilarState,
} from "@/types/coordination";

import { apiFetch, buildUrl } from "./client";

/**
 * Activity coordination queries.
 *
 * **Keyed by exactly what they answer.** The board by its window of dates and
 * zone, a record by its identity, more rows of a section by record and key. A
 * response that arrives after the reader has moved on lands in the cache entry it
 * belongs to and never repaints the view that replaced it - which is how a slow
 * "next week" cannot overwrite a month the reader has since opened, and record A's
 * rollback steps cannot appear under record B's title.
 *
 * **A record is one answer.** The form fields, the files and the first rows of the
 * six related tables arrive together, for one activity or for twenty at a time
 * (the page loads a whole board's records in the background, so that a click finds
 * them already here). Both routes fill the same cache entry, so a record the
 * background load fetched is the record the modal opens with.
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

/**
 * An approval, or none. Absent is tolerated and means none: a server that does
 * not send the field has approved nothing, and the page must not refuse to draw
 * the board over it. A present one has to be whole - a half-described approval
 * would be drawn as a stamp the meeting never gave.
 */
function approval(value: unknown, what: string): Approval | null {
  if (value === null || value === undefined) return null;
  if (!isRecord(value)) fail(what);
  return { approved_at: instant(value.approved_at, `${what}.approved_at`) };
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
    approval: approval(value.approval, "activity.approval"),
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

export function parseSearch(raw: unknown): SearchResponse {
  if (!isRecord(raw) || !Array.isArray(raw.items) || !Array.isArray(raw.terms)) fail("search body");
  const total = nullableNum(raw.total, "search.total");
  if (total === null || typeof raw.truncated !== "boolean") fail("search counts");
  return {
    query: str(raw.query, "search.query"),
    terms: raw.terms.map((term) => str(term, "search.term")),
    total,
    truncated: raw.truncated,
    items: raw.items.map((hit) => {
      if (!isRecord(hit) || !Array.isArray(hit.matches)) fail("search hit");
      return {
        sys_id: str(hit.sys_id, "hit.sys_id"),
        number: nullableStr(hit.number, "hit.number"),
        title: nullableStr(hit.title, "hit.title"),
        team: nullableStr(hit.team, "hit.team"),
        planned_start: nullableStr(hit.planned_start, "hit.planned_start"),
        planned_end: nullableStr(hit.planned_end, "hit.planned_end"),
        state_label: nullableStr(hit.state_label, "hit.state_label"),
        type_label: nullableStr(hit.type_label, "hit.type_label"),
        matches: hit.matches.map((match) => {
          if (!isRecord(match)) fail("search match");
          return {
            field: str(match.field, "match.field"),
            label: str(match.label, "match.label"),
            snippet: str(match.snippet, "match.snippet"),
          };
        }),
      };
    }),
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

function nullableInstant(value: unknown, what: string): string | null {
  if (value === null || value === undefined) return null;
  return instant(value, what);
}

function oneOf<T extends string>(allowed: readonly T[], value: unknown, what: string): T {
  if (typeof value !== "string" || !(allowed as readonly string[]).includes(value)) fail(what);
  return value as T;
}

const FORM_STATES = [
  "loaded",
  "not_configured",
  "forbidden",
  "not_found",
  "error",
] as const satisfies readonly FormState[];
const ATTACHMENT_STATES = [
  "loaded",
  "not_configured",
  "forbidden",
  "error",
  "not_synced",
] as const satisfies readonly AttachmentState[];
const SECTION_STATES = [
  "loaded",
  "unavailable",
  "unmapped",
  "forbidden",
  "not_configured",
  "error",
  "not_synced",
  "changed",
] as const satisfies readonly SectionState[];
const FILE_CONTENT_STATES = [
  "available",
  "outdated",
  "pending",
  "failed",
  "too_large",
] as const satisfies readonly FileContentState[];
const FILE_UPDATE_STATES = [
  "pending",
  "failed",
  "too_large",
] as const satisfies readonly FileUpdateState[];
const FRESHNESS_STATES = ["fresh", "stale", "unknown"] as const;
const LAYOUTS = ["full", "attached"] as const satisfies readonly SectionLayout[];
const NATURE_SOURCES = ["ai", "default", "unknown"] as const satisfies readonly NatureSource[];
const SIMILAR_STATES = ["found", "none", "unknown"] as const satisfies readonly SimilarState[];
const SIMILAR_REASONS = ["no_service", "no_planned_start"] as const;

function summary(value: Record<string, unknown>): ActivitySummary {
  return {
    sys_id: str(value.sys_id, "summary.sys_id"),
    number: nullableStr(value.number, "summary.number"),
    title: nullableStr(value.title, "summary.title"),
    team: nullableStr(value.team, "summary.team"),
    service: nullableStr(value.service, "summary.service"),
    planned_start: nullableStr(value.planned_start, "summary.planned_start"),
    planned_end: nullableStr(value.planned_end, "summary.planned_end"),
    u_state: nullableNum(value.u_state, "summary.u_state"),
    state_label: nullableStr(value.state_label, "summary.state_label"),
    u_type: nullableNum(value.u_type, "summary.u_type"),
    type_label: nullableStr(value.type_label, "summary.type_label"),
    planned_duration_seconds: nullableNum(value.planned_duration_seconds, "summary.duration"),
    actual_start: nullableStr(value.actual_start, "summary.actual_start"),
    actual_end: nullableStr(value.actual_end, "summary.actual_end"),
    change_type: nullableStr(value.change_type, "summary.change_type"),
    // Absent from an older server: the activity then has no exceptions to show.
    actual_duration_seconds: nullableNum(
      value.actual_duration_seconds ?? null,
      "summary.actual_duration",
    ),
    delay_seconds: nullableNum(value.delay_seconds ?? null, "summary.delay"),
    percents_exceeded: nullableNum(value.percents_exceeded ?? null, "summary.percents_exceeded"),
    // Absent from an older server: the moment is then simply not known.
    state_since:
      value.state_since === undefined
        ? null
        : nullableStr(value.state_since, "summary.state_since"),
  };
}

function column(value: unknown): RelatedColumn {
  if (!isRecord(value)) fail("related.column");
  return {
    name: str(value.name, "column.name"),
    label: str(value.label, "column.label"),
    kind: str(value.kind, "column.kind"),
  };
}

function row(value: unknown): RelatedRow {
  if (!isRecord(value) || !Array.isArray(value.cells)) fail("related.row");
  return {
    sys_id: str(value.sys_id, "row.sys_id"),
    cells: value.cells.map((cell, i) => field(cell, `row.cells[${i}]`)),
  };
}

function recordForm(value: Record<string, unknown>): RecordForm {
  if (!Array.isArray(value.fields)) fail("form.fields");
  return {
    state: oneOf(FORM_STATES, value.state, "form.state"),
    fields: value.fields.map((entry, i) => field(entry, `form.fields[${i}]`)),
    schedule_changed: value.schedule_changed === true,
    fetched_at: nullableInstant(value.fetched_at, "form.fetched_at"),
  };
}

function attachmentFile(value: unknown, what: string): AttachmentFile {
  if (!isRecord(value)) fail(what);
  if (typeof value.is_image !== "boolean") fail(`${what}.is_image`);
  return {
    sys_id: str(value.sys_id, `${what}.sys_id`),
    file_name: str(value.file_name, `${what}.file_name`),
    content_type: nullableStr(value.content_type, `${what}.content_type`),
    size_bytes: nullableNum(value.size_bytes, `${what}.size_bytes`),
    created_at: nullableInstant(value.created_at, `${what}.created_at`),
    created_by: nullableStr(value.created_by, `${what}.created_by`),
    is_image: value.is_image,
    content_state: oneOf(FILE_CONTENT_STATES, value.content_state, `${what}.content_state`),
    update_state:
      value.update_state === null || value.update_state === undefined
        ? null
        : oneOf(FILE_UPDATE_STATES, value.update_state, `${what}.update_state`),
    version: nullableStr(value.version ?? null, `${what}.version`),
    source_updated_at: nullableInstant(
      value.source_updated_at ?? null,
      `${what}.source_updated_at`,
    ),
    stored_updated_at: nullableInstant(
      value.stored_updated_at ?? null,
      `${what}.stored_updated_at`,
    ),
    stored_published_at: nullableInstant(
      value.stored_published_at ?? null,
      `${what}.stored_published_at`,
    ),
  };
}

function recordAttachments(value: Record<string, unknown>): RecordAttachments {
  if (!Array.isArray(value.groups)) fail("attachments.groups");
  return {
    state: oneOf(ATTACHMENT_STATES, value.state, "attachments.state"),
    groups: value.groups.map((group, i) => {
      if (!isRecord(group) || !Array.isArray(group.files)) fail(`attachments.groups[${i}]`);
      return {
        field: nullableStr(group.field, `attachments.groups[${i}].field`),
        label: str(group.label, `attachments.groups[${i}].label`),
        files: group.files.map((file, j) =>
          attachmentFile(file, `attachments.groups[${i}].files[${j}]`),
        ),
      };
    }),
  };
}

function recordSection(value: unknown, what: string): RecordSection {
  if (!isRecord(value)) fail(what);
  if (!Array.isArray(value.columns) || !Array.isArray(value.rows)) fail(`${what} lists`);
  if (typeof value.has_more !== "boolean") fail(`${what}.has_more`);
  return {
    key: str(value.key, `${what}.key`),
    table: str(value.table, `${what}.table`),
    label: str(value.label, `${what}.label`),
    technical_label: str(value.technical_label, `${what}.technical_label`),
    layout: oneOf(LAYOUTS, value.layout, `${what}.layout`),
    state: oneOf(SECTION_STATES, value.state, `${what}.state`),
    reason: nullableStr(value.reason, `${what}.reason`),
    columns: value.columns.map(column),
    rows: value.rows.map(row),
    total: nullableNum(value.total, `${what}.total`),
    has_more: value.has_more,
  };
}

function freshness(value: unknown): RecordFreshness | null {
  if (value === null || value === undefined) return null;
  if (!isRecord(value) || value.source !== "db") fail("freshness");
  return {
    source: "db",
    state: oneOf(FRESHNESS_STATES, value.state, "freshness.state"),
    published_at: nullableInstant(value.published_at, "freshness.published_at"),
    mirror_checked_at: nullableInstant(value.mirror_checked_at, "freshness.mirror_checked_at"),
    children_checked_at: nullableInstant(
      value.children_checked_at,
      "freshness.children_checked_at",
    ),
    reconciled_at: nullableInstant(value.reconciled_at, "freshness.reconciled_at"),
    stale_after_minutes:
      nullableNum(value.stale_after_minutes, "freshness.stale_after_minutes") ?? 0,
    last_error: nullableStr(value.last_error, "freshness.last_error"),
    failed_streams: Array.isArray(value.failed_streams)
      ? value.failed_streams.filter((name): name is string => typeof name === "string")
      : [],
    waiting: value.waiting === true,
    refresh_failed: value.refresh_failed === true,
    removal_pending: value.removal_pending === true,
  };
}

function nature(value: unknown): RecordNature {
  if (!isRecord(value)) fail("nature");
  const confidence = nullableNum(value.confidence, "nature.confidence");
  if (confidence !== null && (confidence < 0 || confidence > 1)) fail("nature.confidence range");
  return {
    value: str(value.value, "nature.value"),
    source: oneOf(NATURE_SOURCES, value.source, "nature.source"),
    confidence,
    classified_at: nullableInstant(value.classified_at, "nature.classified_at"),
    model: nullableStr(value.model, "nature.model"),
  };
}

function similarActivity(value: unknown, what: string): SimilarActivity {
  if (!isRecord(value)) fail(what);
  return {
    sys_id: str(value.sys_id, `${what}.sys_id`),
    number: nullableStr(value.number, `${what}.number`),
    title: nullableStr(value.title, `${what}.title`),
    team: nullableStr(value.team, `${what}.team`),
    planned_start: nullableInstant(value.planned_start, `${what}.planned_start`),
    planned_end: nullableInstant(value.planned_end, `${what}.planned_end`),
    u_state: nullableNum(value.u_state, `${what}.u_state`),
    state_label: nullableStr(value.state_label, `${what}.state_label`),
  };
}

function similar(value: unknown): RecordSimilar {
  if (!isRecord(value) || !Array.isArray(value.items)) fail("similar");
  const state = oneOf(SIMILAR_STATES, value.state, "similar.state");
  const total = nullableNum(value.total, "similar.total");
  if (total === null || total < 0) fail("similar.total");
  return {
    state,
    reason:
      value.reason === null || value.reason === undefined
        ? null
        : oneOf(SIMILAR_REASONS, value.reason, "similar.reason"),
    window_start: nullableInstant(value.window_start, "similar.window_start"),
    window_end: nullableInstant(value.window_end, "similar.window_end"),
    total,
    items: value.items.map((item, i) => similarActivity(item, `similar.items[${i}]`)),
  };
}

/**
 * One activity's record. Every piece has its own state, so one that could not be
 * read is a state the page draws - and the others are still whole.
 */
export function parseRecord(raw: unknown): ActivityRecord {
  if (
    !isRecord(raw) ||
    !isRecord(raw.summary) ||
    !isRecord(raw.form) ||
    !isRecord(raw.attachments) ||
    !Array.isArray(raw.sections)
  ) {
    fail("record");
  }
  return {
    summary: summary(raw.summary),
    approval: approval(raw.approval, "approval"),
    nature: nature(raw.nature),
    similar: similar(raw.similar),
    form: recordForm(raw.form),
    attachments: recordAttachments(raw.attachments),
    sections: raw.sections.map((section, i) => recordSection(section, `sections[${i}]`)),
    freshness: freshness(raw.freshness),
  };
}

export function parseRecords(raw: unknown): RecordsResponse {
  if (!isRecord(raw) || !Array.isArray(raw.records)) fail("records");
  return {
    records: raw.records.map(parseRecord),
    unknown: Array.isArray(raw.unknown)
      ? raw.unknown.filter((v): v is string => typeof v === "string")
      : [],
  };
}

/** The answer to approving or withdrawing: the approval now in force, or none. */
export function parseApproval(raw: unknown): Approval | null {
  if (!isRecord(raw) || !("approval" in raw)) fail("approval response");
  return approval(raw.approval, "approval");
}

export function parseRelated(raw: unknown): RelatedSection {
  if (!isRecord(raw)) fail("related");
  if (!Array.isArray(raw.columns) || !Array.isArray(raw.rows)) fail("related lists");
  return {
    key: str(raw.key, "related.key"),
    table: str(raw.table, "related.table"),
    state: oneOf(SECTION_STATES, raw.state, "related.state"),
    reason: nullableStr(raw.reason, "related.reason"),
    parent_field: nullableStr(raw.parent_field, "related.parent_field"),
    relationship_source: nullableStr(raw.relationship_source, "related.relationship_source"),
    columns: raw.columns.map(column),
    rows: raw.rows.map(row),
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

const FILES_WINDOW_STATES: readonly FilesWindowState[] = ["ok", "failed", "never", "disabled"];

export function parseFilesWindow(raw: unknown): FilesWindow {
  if (!isRecord(raw)) fail("files window body");
  return {
    state: oneOf(FILES_WINDOW_STATES, raw.state, "filesWindow.state"),
    start_date: str(raw.start_date, "filesWindow.start_date"),
    end_date_exclusive: str(raw.end_date_exclusive, "filesWindow.end_date_exclusive"),
    timezone: str(raw.timezone, "filesWindow.timezone"),
    refreshed_at: nullableStr(raw.refreshed_at, "filesWindow.refreshed_at"),
    attempted_at: nullableStr(raw.attempted_at, "filesWindow.attempted_at"),
    activities: nullableNum(raw.activities, "filesWindow.activities"),
    files: nullableNum(raw.files, "filesWindow.files"),
  };
}

/** How often the page asks again when the files were last refreshed: a read of PostgreSQL. */
export const FILES_WINDOW_POLL_MS = 60_000;

/**
 * The dates whose files are kept up to date, and when they last were. A read of PostgreSQL: asking
 * it never reaches ServiceNow and never starts a refresh - the synchronisation lists the files
 * every cycle. When a refresh has completed since the last answer, the records on the page are
 * read again, so what it found - a new file, a replaced one, one that was deleted - is what the
 * meeting sees.
 */
export function useFilesWindow() {
  const client = useQueryClient();
  return useQuery({
    queryKey: [COORDINATION_QUERY_ROOT, "files-window"],
    refetchInterval: FILES_WINDOW_POLL_MS,
    queryFn: async ({ signal }) => {
      const before = client.getQueryData<FilesWindow>([COORDINATION_QUERY_ROOT, "files-window"]);
      const next = parseFilesWindow(
        await apiFetch("/activity-coordination/files/window", { signal }),
      );
      if (before && next.refreshed_at !== before.refreshed_at) {
        void client.invalidateQueries({ queryKey: [COORDINATION_QUERY_ROOT, "record"] });
      }
      return next;
    },
  });
}

/** The shortest query the server searches. */
export const MIN_SEARCH_LENGTH = 2;

/**
 * Every activity - whatever its date - that contains every word of `query`, in any of
 * its fields. One more read of PostgreSQL: a search never reaches ServiceNow.
 *
 * Keyed by the words, whitespace collapsed, so the same search typed with different
 * spacing is one answer; a slow answer for an earlier query lands in its own entry and
 * never under the words that replaced it.
 */
export function useCoordinationSearch(query: string) {
  const words = query.split(/\s+/).filter(Boolean).join(" ");
  return useQuery({
    queryKey: [COORDINATION_QUERY_ROOT, "search", words],
    enabled: words.length >= MIN_SEARCH_LENGTH,
    staleTime: 30_000,
    queryFn: async ({ signal }) =>
      parseSearch(
        await apiFetch(`/activity-coordination/search?${new URLSearchParams({ q: words })}`, {
          signal,
        }),
      ),
  });
}

/**
 * How long a record counts as fresh. A record the background load fetched a minute
 * ago is the record the modal opens with, instantly; an older one is shown at once
 * all the same and refreshed behind it, so the click is never a wait and the meeting
 * is never a long way behind ServiceNow.
 */
export const RECORD_FRESH_MS = 2 * 60_000;

/** How long a record nobody is looking at stays cached - long enough for a meeting. */
export const RECORD_KEPT_MS = 30 * 60_000;

/** How many records one request may carry. The server refuses more. */
export const RECORDS_PER_REQUEST = 20;

export function recordKey(sysId: string) {
  return [COORDINATION_QUERY_ROOT, "record", sysId] as const;
}

async function fetchRecord(sysId: string, signal?: AbortSignal): Promise<ActivityRecord> {
  return parseRecord(
    await apiFetch(`/activity-coordination/activities/${encodeURIComponent(sysId)}`, { signal }),
  );
}

/**
 * Up to {@link RECORDS_PER_REQUEST} records for the price of about one: every
 * ServiceNow request behind the call asks for all of them at once.
 */
export async function fetchRecords(
  sysIds: readonly string[],
  signal?: AbortSignal,
): Promise<RecordsResponse> {
  const params = new URLSearchParams({ ids: sysIds.join(",") });
  return parseRecords(await apiFetch(`/activity-coordination/records?${params}`, { signal }));
}

export function useActivityRecord(sysId: string | null) {
  return useQuery({
    queryKey: recordKey(sysId ?? ""),
    enabled: sysId !== null,
    staleTime: RECORD_FRESH_MS,
    gcTime: RECORD_KEPT_MS,
    queryFn: ({ signal }) => fetchRecord(sysId!, signal),
  });
}

export const RELATED_PAGE_SIZE = 50;

/**
 * The rows of a section that come after the ones its record already carried.
 *
 * Nothing is asked until somebody presses "load more" (`enabled: false`): the first
 * rows are in the record, so a section that fits in them costs no request at all.
 * The first page asked for starts where the record's rows end.
 */
export function useRelatedMore(sysId: string, key: string, firstOffset: number) {
  return useInfiniteQuery({
    queryKey: [COORDINATION_QUERY_ROOT, "related", sysId, key],
    initialPageParam: firstOffset,
    enabled: false,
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

/**
 * Where a Change's file is read from: this server, from the bytes stored in PostgreSQL -
 * never from ServiceNow, which the browser has no credentials for and which opening a file
 * never contacts. `inline` asks for a picture to be shown in place; the server shows
 * nothing but a picture that way, whatever is asked.
 *
 * `version` is the record's token for the stored bytes. It changes whenever they do, so a
 * file that was replaced has a new address and the browser's cache cannot keep the old
 * one on screen. The server ignores it: it is what makes the *address* new, nothing more.
 */
export function attachmentUrl(
  attachmentId: string,
  options: { inline?: boolean; version?: string | null } = {},
): string {
  const path = `/activity-coordination/attachments/${encodeURIComponent(attachmentId)}/file`;
  const query = new URLSearchParams();
  if (options.inline) query.set("inline", "true");
  if (options.version) query.set("v", options.version);
  const text = query.toString();
  return buildUrl(text ? `${path}?${text}` : path);
}

/**
 * Approve an activity, or take its approval back.
 *
 * The request names the activity and nothing else: the plan an approval is given
 * for is read from the mirror by the server, never sent. Both go to
 * CloudVision's own record - nothing is written to ServiceNow, and nothing is
 * *read* from it either on the way back.
 *
 * What the open record shows is set from the server's own answer: the response
 * says which approval is now in force (or none), already judged against the
 * plan, so it is the truth and not a guess at it. Refetching the record instead
 * would re-read its live ServiceNow form for a change that has nothing to do
 * with it. The board is refetched - one query against CloudVision's own tables -
 * so its stamps, its count and every other card agree with the server too.
 */
export function useApprovalMutations(sysId: string) {
  const queryClient = useQueryClient();
  const path = `/activity-coordination/activities/${encodeURIComponent(sysId)}/approval`;
  const settle = (approval: Approval | null) => {
    queryClient.setQueryData<ActivityRecord>(recordKey(sysId), (old) =>
      old ? { ...old, approval } : old,
    );
    return queryClient.invalidateQueries({ queryKey: [COORDINATION_QUERY_ROOT, "activities"] });
  };

  const approve = useMutation({
    mutationFn: async () => parseApproval(await apiFetch(path, { method: "POST" })),
    onSuccess: settle,
  });
  const revoke = useMutation({
    mutationFn: async () => parseApproval(await apiFetch(path, { method: "DELETE" })),
    onSuccess: settle,
  });
  return { approve, revoke };
}
