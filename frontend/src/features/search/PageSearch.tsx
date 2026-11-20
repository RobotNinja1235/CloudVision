import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useSearchParams } from "react-router-dom";

import { ApiError } from "@/api/client";
import {
  useSearchFields,
  useSearchRecords,
  type SearchCondition,
  type SearchPage,
  type SearchSort,
} from "@/api/dashboards";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import {
  RecordsDialog,
  type RecordColumn,
  type RecordsSort,
} from "@/features/dashboards/RecordsDialog";
import { kindsLeftToShell } from "@/features/dashboards/recordParams";
import {
  buildStatisticsRecordUrl,
  type StatisticsSource,
} from "@/features/statistics/serviceNowTables";

import {
  PageSearchContext,
  usePageSearchControl,
  type PageSearchControl,
} from "./pageSearchContext";
import { SearchFilterBar } from "./SearchFilterBar";
import {
  FILTER_PARAM,
  LIST_PARAM,
  parseConditions,
  stringifyConditions,
} from "./searchFilterStore";
import { SEARCH_ICONS } from "./searchIcons";
import { nextSort } from "./searchFilters";

/**
 * The search bar every page wears, in the header beside the sources button.
 *
 * Clicking it opens a list of every record of ServiceNow that CloudVision holds - no range, no
 * filter - in the same dialog the numbers on the pages open, with a box above the table: the words
 * typed narrow the list (every word must be found in the record: its number, title, team, service,
 * status or SLA). Four tabs under the dialog's header, each with its name, switch between the four
 * lists, in the order of the Cloud Statistics menu: activities, tickets, requests, problems.
 *
 * For whoever knows what they are after there is more than words: a filter built like the condition
 * builder of a ServiceNow list - rows of *field, condition, value*, all of them or any one - over
 * every field the list has (`SearchFilterBar`), and a press on a column heading orders the list by
 * it: ascending, descending, off. What each list offers is described by the server, so the screen
 * offers only what it can do. A row opens the record in full, with a way back to the list. It reads
 * PostgreSQL only.
 *
 * The bar says which list it opens: on the Activities, Tickets, Requests and Problems pages it names
 * that page's records and opens that list; on every other page it says "records" and opens the
 * first list. The title of those four pages opens the same list: a click on the word
 * "טיקטים" in the header is a click on "חיפוש טיקטים בServiceNow". The Activity Coordination page keeps the search of its own as well, which looks
 * inside every field of every activity.
 */

/** How long typing must pause before the list follows it. */
export const SEARCH_DELAY_MS = 300;

/** What the bar says on a page that has no list of its own. */
export const GENERIC_SEARCH_LABEL = "חיפוש רשומות בServiceNow";

export interface SearchTarget {
  /** The route of the page this list belongs to, and its sub-routes. */
  path: string;
  page: SearchPage;
  /** The dialog's title: the whole list, in words. */
  title: string;
  noun: string;
  /** What the bar says on this page. */
  label: string;
  /** The ServiceNow list a record's number links to; activities link by their own route. */
  source?: StatisticsSource;
  columns: readonly RecordColumn[];
  nameHeader: string;
  /** The page has an Impact (called SLA on tickets and requests). */
  impact: boolean;
}

/**
 * The four lists, in the order of the Cloud Statistics menu (a test holds the two together). Every
 * column a record of the page has in its tables, and never the description: the number, the title,
 * the status, the team, the service, the project, the cluster (requests), the SLA and the date. A
 * request's title is the catalogue item's - the same on every row of a budget list - so it has no
 * title column, as in the page's own lists.
 */
export const SEARCH_TARGETS: readonly SearchTarget[] = [
  {
    path: "/statistics/changes",
    page: "changes",
    title: "כל הפעילויות",
    noun: "פעילויות",
    label: "חיפוש פעילויות בServiceNow",
    columns: [
      "number",
      "name",
      "activity_status",
      "team",
      "service",
      "planned_start",
      "planned_end",
    ],
    nameHeader: "שם הפעילות",
    impact: false,
  },
  {
    path: "/statistics/incidents",
    page: "incidents",
    title: "כל הטיקטים",
    noun: "טיקטים",
    label: "חיפוש טיקטים בServiceNow",
    source: "tickets",
    columns: ["number", "name", "status", "team", "service", "project", "impact", "date"],
    nameHeader: "שם טיקט",
    impact: true,
  },
  {
    path: "/statistics/requests",
    page: "requests",
    title: "כל הבקשות",
    noun: "בקשות",
    label: "חיפוש בקשות בServiceNow",
    source: "requests",
    columns: ["number", "status", "project", "service", "cluster", "impact", "date"],
    nameHeader: "שם",
    impact: true,
  },
  {
    path: "/statistics/problems",
    page: "problems",
    title: "כל התקלות",
    noun: "תקלות",
    label: "חיפוש תקלות בServiceNow",
    source: "problems",
    columns: ["number", "name", "status", "team", "date"],
    nameHeader: "שם",
    impact: false,
  },
];

/** The list the route at ``pathname`` has, or none (every other page). */
export function searchTargetOf(pathname: string): SearchTarget | null {
  return (
    SEARCH_TARGETS.find(
      (target) => pathname === target.path || pathname.startsWith(`${target.path}/`),
    ) ?? null
  );
}

/** A value that follows ``value`` once it has stayed the same for ``delay`` milliseconds. */
function useSettled<T>(value: T, delay: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

function SearchIcon() {
  return (
    <svg
      className="page-search__icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      aria-hidden="true"
      focusable="false"
    >
      <circle cx="11" cy="11" r="6.5" />
      <path d="M16 16l4.5 4.5" />
    </svg>
  );
}

/**
 * The four lists as tabs under the header: each by its name, with its mark, the open one filled. A
 * row of words says which list is which at a glance - the four marks alone had to be learned.
 */
function SearchTabs({
  active,
  onChange,
}: {
  active: SearchPage;
  onChange: (page: SearchPage) => void;
}) {
  return (
    <div className="ops-records__tabbar" role="tablist" aria-label="סוג הרשומות">
      {SEARCH_TARGETS.map((target) => (
        <button
          key={target.page}
          type="button"
          role="tab"
          aria-selected={target.page === active}
          className="ops-records__tabbar-tab"
          onClick={() => onChange(target.page)}
        >
          {SEARCH_ICONS[target.page]}
          <span>{target.noun}</span>
        </button>
      ))}
    </div>
  );
}

/** Which field of the list each column of the dialog orders by. */
const SORT_FIELD: Partial<Record<RecordColumn, string>> = {
  number: "number",
  name: "name",
  status: "status",
  activity_status: "status",
  team: "team",
  service: "service",
  project: "project",
  cluster: "cluster",
  impact: "impact",
  date: "opened",
  planned_start: "planned_start",
  planned_end: "planned_end",
};

/** The reason the server gave for a filter it cannot do (a 422), or nothing for any other failure. */
function filterReason(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 422) return null;
  const body = error.body as { detail?: unknown } | undefined;
  return typeof body?.detail === "string" && body.detail
    ? body.detail
    : "הסינון אינו נתמך ברשימה הזאת.";
}

/** The list itself, mounted only while open: nothing is asked of the server until the bar is used. */
function SearchDialog({
  initial,
  initialConditions,
  onFilter,
  onClose,
}: {
  initial: SearchPage;
  /** The filter the address carried when the dialog opened (a link to a filtered view). */
  initialConditions?: SearchCondition[];
  /** What is applied now, on which list - so the address can say it. */
  onFilter?: (page: SearchPage, conditions: SearchCondition[]) => void;
  onClose: () => void;
}) {
  const [page, setPage] = useState<SearchPage>(initial);
  const [text, setText] = useState("");
  const [offset, setOffset] = useState(0);
  const [conditions, setConditions] = useState<SearchCondition[]>(initialConditions ?? []);
  const report = useRef(onFilter);
  report.current = onFilter;
  useEffect(() => {
    report.current?.(page, conditions);
  }, [page, conditions]);
  const [sort, setSort] = useState<SearchSort | null>(null);
  const words = useSettled(text.trim(), SEARCH_DELAY_MS);
  const spec = useMemo(() => ({ conditions, sort }), [conditions, sort]);
  const query = useSearchRecords(page, words, offset, spec);
  const described = useSearchFields(page);
  const fields = described.data?.fields;
  const { data: config } = useUiConfig();
  const baseUrl = config?.servicenow_base_url ?? null;
  const timezone = config?.timezone ?? FALLBACK_TIMEZONE;
  const target = SEARCH_TARGETS.find((item) => item.page === page) ?? SEARCH_TARGETS[0]!;
  const isActivity = page === "changes";

  const headings = useMemo<RecordsSort>(
    () => ({
      // A heading orders the list only when the server says its field can be ordered by.
      fieldOf: (column) => {
        const key = SORT_FIELD[column];
        return key && fields?.find((field) => field.key === key)?.sortable ? key : null;
      },
      active: sort,
      onSort: (field) => {
        setSort((current) => nextSort(current, field));
        setOffset(0);
      },
    }),
    [fields, sort],
  );

  return (
    <RecordsDialog
      title={target.title}
      query={query}
      offset={offset}
      onOffset={setOffset}
      onClose={onClose}
      recordUrl={(sysId) =>
        isActivity || !target.source
          ? buildServiceNowRecordUrl(baseUrl, sysId)
          : buildStatisticsRecordUrl(baseUrl, target.source, sysId)
      }
      timezone={timezone}
      noun={target.noun}
      showImpact={target.impact}
      impactHeader="SLA"
      columns={target.columns}
      nameHeader={target.nameHeader}
      detailPage={isActivity ? undefined : page}
      activity={isActivity ? { timeZone: timezone, baseUrl } : undefined}
      fixedSize
      sort={headings}
      errorText={filterReason(query.error)}
      tabBar={
        <SearchTabs
          active={page}
          onChange={(next) => {
            // Another list has other fields: what was built for this one means nothing there.
            setPage(next);
            setOffset(0);
            setConditions([]);
            setSort(null);
          }}
        />
      }
      search={{
        value: text,
        placeholder: `חיפוש ב${target.noun}: מספר, שם, צוות, שירות, סטטוס…`,
        onChange: (value) => {
          setText(value);
          setOffset(0);
        },
      }}
      toolbar={
        <SearchFilterBar
          key={page}
          storageKey={page}
          fields={fields}
          failed={described.isError}
          applied={conditions}
          onApply={(next) => {
            setConditions(next);
            setOffset(0);
          }}
        />
      }
    />
  );
}

const labelOf = (page: SearchPage): string =>
  SEARCH_TARGETS.find((target) => target.page === page)?.label ?? GENERIC_SEARCH_LABEL;

/**
 * The record the address names, when the page behind does not draw it itself: a link to a problem
 * opens it over the Tickets page, or over the AI page, as well as over its own. A page draws the
 * kinds it is for (see `kindsOwnedBy`); the shell draws the rest, so every record's address opens.
 */
function ShellRecord() {
  const { pathname } = useLocation();
  return <OpenRecordDialog kinds={kindsLeftToShell(pathname)} />;
}

/**
 * The one search dialog of the shell: open on a list, or closed. The bar in the header and the title
 * of a page open it (see `PageSearchContext`). Leaving the page closes it.
 */
export function PageSearchProvider({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  const [params, setParams] = useSearchParams();
  // An address that carries a filter opens the list it was built on, with the filter applied.
  const linked = useRef(linkedFilter(params));
  const [open, setOpen] = useState<SearchPage | null>(linked.current?.page ?? null);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    setOpen(null);
  }, [pathname]);
  const control = useMemo<PageSearchControl>(
    () => ({
      open: (page) => {
        linked.current = null;
        setOpen(page);
      },
      label: labelOf,
    }),
    [],
  );
  // The address says what is applied: the list and the conditions, or neither. Replaced, not pushed -
  // every press of "apply" must not add a step to the history.
  const say = useCallback(
    (page: SearchPage, conditions: SearchCondition[]) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          const same =
            conditions.length > 0
              ? next.get(LIST_PARAM) === page &&
                next.get(FILTER_PARAM) === stringifyConditions(conditions)
              : !next.has(LIST_PARAM) && !next.has(FILTER_PARAM);
          if (same) return current;
          if (conditions.length > 0) {
            next.set(LIST_PARAM, page);
            next.set(FILTER_PARAM, stringifyConditions(conditions));
          } else {
            next.delete(LIST_PARAM);
            next.delete(FILTER_PARAM);
          }
          return next;
        },
        { replace: true },
      );
    },
    [setParams],
  );
  const close = useCallback(() => {
    linked.current = null;
    setOpen(null);
    setParams(
      (current) => {
        if (!current.has(LIST_PARAM) && !current.has(FILTER_PARAM)) return current;
        const next = new URLSearchParams(current);
        next.delete(LIST_PARAM);
        next.delete(FILTER_PARAM);
        return next;
      },
      { replace: true },
    );
  }, [setParams]);
  return (
    <PageSearchContext.Provider value={control}>
      {children}
      <ShellRecord />
      {open ? (
        <SearchDialog
          key={open}
          initial={open}
          initialConditions={linked.current?.page === open ? linked.current.conditions : undefined}
          onFilter={say}
          onClose={close}
        />
      ) : null}
    </PageSearchContext.Provider>
  );
}

/** The list and the conditions an address names, when it names them whole and soundly. */
function linkedFilter(
  params: URLSearchParams,
): { page: SearchPage; conditions: SearchCondition[] } | null {
  const page = SEARCH_TARGETS.find((target) => target.page === params.get(LIST_PARAM))?.page;
  const conditions = parseConditions(params.get(FILTER_PARAM));
  return page && conditions ? { page, conditions } : null;
}

/** The bar in the header: it names the list of the page it is on, and opens it. */
export function PageSearch() {
  const { pathname } = useLocation();
  const control = usePageSearchControl();
  const target = searchTargetOf(pathname);
  const label = target?.label ?? GENERIC_SEARCH_LABEL;
  return (
    <button
      type="button"
      className="page-search"
      aria-haspopup="dialog"
      aria-label={label}
      onClick={() => control?.open(target?.page ?? SEARCH_TARGETS[0]!.page)}
    >
      <SearchIcon />
      <span className="page-search__label">{label}</span>
    </button>
  );
}
