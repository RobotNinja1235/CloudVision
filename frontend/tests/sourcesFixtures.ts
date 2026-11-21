import type {
  GrafanaCapture,
  GrafanaOutput,
  GrafanaOverview,
  GrafanaSummary,
  PostgresOverview,
  PostgresTable,
} from "@/types/sessions";

/**
 * What the sources window is drawn from, for the tests of its categories: the database's overview and
 * Grafana's. Values are small and round, so a test can say exactly what it expects to see.
 */

const MB = 1024 * 1024;

export function pgTable(overrides: Partial<PostgresTable> = {}): PostgresTable {
  const base: PostgresTable = {
    name: "incident",
    family: "servicenow_mirror",
    rows: 17_000,
    approximate: false,
    heap_bytes: 40 * MB,
    toast_bytes: 10 * MB,
    index_bytes: 10 * MB,
    total_bytes: 60 * MB,
    columns: 62,
    indexes: 7,
    dead_rows: 120,
    last_vacuum: "2026-11-20T03:00:00+00:00",
    last_analyze: "2026-11-20T03:05:00+00:00",
    comment: null,
  };
  const merged = { ...base, ...overrides };
  // The parts add up to the whole unless a test says otherwise.
  return {
    ...merged,
    total_bytes:
      overrides.total_bytes ?? merged.heap_bytes + merged.toast_bytes + merged.index_bytes,
  };
}

export function postgresOverview(overrides: Partial<PostgresOverview> = {}): PostgresOverview {
  return {
    generated_at: "2026-11-21T09:00:00+00:00",
    database: "cloudvision",
    schema_name: "public",
    server_version: "16.4",
    started_at: "2026-11-10T08:00:00+00:00",
    size_bytes: 250 * MB,
    connections: 7,
    max_connections: 100,
    extensions: [
      { name: "vector", version: "0.7.4" },
      { name: "pg_trgm", version: "1.6" },
    ],
    migration: "0061_grafana_last_requests",
    total_tables: 4,
    total_rows: 215_412,
    tables_bytes: 200 * MB,
    index_bytes: 60 * MB,
    tables: [
      pgTable(),
      pgTable({
        name: "search_chunks",
        family: "search_ai",
        rows: 198_411,
        approximate: true,
        heap_bytes: 60 * MB,
        toast_bytes: 20 * MB,
        index_bytes: 40 * MB,
        columns: 14,
        indexes: 3,
        dead_rows: null,
        last_vacuum: null,
        last_analyze: null,
        comment: "Pieces of text the search looks through",
      }),
      pgTable({
        name: "alembic_version",
        family: "system",
        rows: 1,
        heap_bytes: 8 * 1024,
        toast_bytes: 0,
        index_bytes: 16 * 1024,
        columns: 1,
        indexes: 1,
        dead_rows: 0,
      }),
      pgTable({
        name: "whatsapp_messages",
        family: "whatsapp",
        rows: 0,
        heap_bytes: 0,
        toast_bytes: 0,
        index_bytes: 8 * 1024,
        columns: 12,
        indexes: 2,
        dead_rows: 0,
      }),
    ],
    ...overrides,
  };
}

// --- Grafana --------------------------------------------------------------------------------------

export const DASHBOARD_SUMMARY: Extract<GrafanaSummary, { kind: "dashboard" }> = {
  kind: "dashboard",
  uid: "han62lx",
  title: "DCI links",
  version: 14,
  tags: ["dci"],
  folder: "Network",
  url: "/d/han62lx/dci-links",
  updated: "2026-11-18T10:00:00Z",
  refresh: "5m",
  time_from: "now-6h",
  time_to: "now",
  panel_count: 2,
  panels: [
    {
      id: 1,
      type: "table",
      title: "Links",
      datasource: "Infinity",
      queries: 1,
      hidden_queries: 0,
      parent: null,
      children: 0,
      query_details: [
        {
          ref_id: "A",
          datasource: "Infinity",
          text: "SELECT site, peer FROM links",
          hidden: false,
        },
      ],
    },
    {
      id: 2,
      type: "stat",
      title: "Sites",
      datasource: null,
      queries: 0,
      hidden_queries: 0,
      parent: null,
      children: 0,
      query_details: [],
    },
  ],
  variables: [
    {
      name: "dc",
      type: "query",
      label: "Site",
      query: "label_values(site)",
      options: 12,
      current: "All",
    },
  ],
};

export const QUERY_SUMMARY: Extract<GrafanaSummary, { kind: "query" }> = {
  kind: "query",
  asked: ["A"],
  frames_total: 1,
  rows_total: 3,
  results: [
    {
      ref_id: "A",
      status: 200,
      error: null,
      frames_total: 1,
      legacy: false,
      frames: [
        {
          name: "links",
          ref_id: "A",
          rows: 3,
          fields: [
            { name: "site", type: "string", labels: [] },
            { name: "peer", type: "string", labels: [] },
            { name: "bandwidth", type: "number", labels: [] },
          ],
          sample: [
            { site: "TLV", peer: "HFA", bandwidth: 100 },
            { site: "TLV", peer: "BSH", bandwidth: 40 },
          ],
        },
      ],
    },
  ],
};

export function capture(overrides: Partial<GrafanaCapture> = {}): GrafanaCapture {
  return {
    phase: "sync",
    purpose: "dashboard",
    method: "GET",
    path: "/api/dashboards/uid/han62lx",
    requested_at: "2026-11-21T08:55:00+00:00",
    elapsed_ms: 310,
    attempts: 1,
    status_code: 200,
    error_kind: null,
    error_message: null,
    response_bytes: 18_400,
    content_type: "application/json",
    request_json: null,
    has_output: true,
    output_bytes: 18_400,
    output_truncated: false,
    summary: DASHBOARD_SUMMARY,
    ...overrides,
  };
}

export function grafanaOverview(overrides: Partial<GrafanaOverview> = {}): GrafanaOverview {
  return {
    generated_at: "2026-11-21T09:00:00+00:00",
    config: {
      state: "configured",
      missing: [],
      invalid: null,
      host: "company.grafana.example",
      url: "https://company.grafana.example",
      dashboard_uid: "han62lx",
      dashboard_url: "https://company.grafana.example/d/han62lx",
      panel_ids: [1],
      site_variable: "dc",
      fields: { site: "site", peer: "peer", line: "link", type: "type", status: "status" },
      sync_interval_minutes: 5,
      inspection_interval_hours: 24,
      keeps_answers: true,
      answer_bytes: 262_144,
    },
    sync: {
      last_run: {
        status: "succeeded",
        started_at: "2026-11-21T08:55:00+00:00",
        finished_at: "2026-11-21T08:55:02+00:00",
        records_seen: 3,
        error_kind: null,
        error: null,
        trigger: "scheduler",
      },
      last_success_at: "2026-11-21T08:55:02+00:00",
    },
    inventory: { sites: 2, links: 3, last_observation_at: "2026-11-21T08:55:02+00:00" },
    inspection: {
      last_at: "2026-11-21T03:00:00+00:00",
      next_at: "2026-11-22T03:00:00+00:00",
      panels_asked: 2,
      panels_not_asked: 0,
    },
    captures: [
      capture(),
      capture({
        purpose: "panel:1",
        method: "POST",
        path: "/api/ds/query",
        request_json: '{"queries":[{"refId":"A"}]}',
        response_bytes: 2_100,
        output_bytes: 2_100,
        summary: QUERY_SUMMARY,
      }),
      capture({
        phase: "inspection",
        purpose: "health",
        path: "/api/health",
        response_bytes: 90,
        output_bytes: 90,
        summary: { kind: "health", version: "11.3.0", database: "ok", commit: "abc123" },
      }),
    ],
    configured_panels: [{ id: 1, found: true, title: "Links" }],
    contract: [
      { role: "site", field: "site", required: true, found: true, seen_in: ["panel:1"] },
      { role: "peer", field: "peer", required: true, found: true, seen_in: ["panel:1"] },
      { role: "line", field: "link", required: true, found: false, seen_in: [] },
    ],
    fields_seen: [
      { name: "site", type: "string", seen_in: ["panel:1"] },
      { name: "peer", type: "string", seen_in: ["panel:1"] },
      { name: "bandwidth", type: "number", seen_in: ["panel:1"] },
    ],
    ...overrides,
  };
}

export function output(overrides: Partial<GrafanaOutput> = {}): GrafanaOutput {
  return {
    phase: "sync",
    purpose: "dashboard",
    requested_at: "2026-11-21T08:55:00+00:00",
    output: '{"dashboard":{"uid":"han62lx","title":"DCI links"}}',
    output_bytes: 52,
    response_bytes: 52,
    truncated: false,
    ...overrides,
  };
}
