import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import { KnowledgeSourcesButton, POPUP_TITLE } from "@/features/ai/KnowledgeSources";
import { GRAFANA_TITLE, POSTGRES_TITLE, type SourceKind } from "@/features/ai/sourcesCatalog";
import { QUERIES_TITLE } from "@/features/ai/ServiceNowQueries";
import type {
  GrafanaOutput,
  GrafanaOverview,
  KnowledgeSources,
  PostgresOverview,
  ServiceNowQueries,
} from "@/types/sessions";

import { grafanaOverview, postgresOverview } from "./sourcesFixtures";
import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * The world the sources window is opened in, for the tests of its categories: what the backend
 * answers to each of the things the window asks for, and the steps that open it from the popup the
 * way a person does. Whatever a test does not set is a plain, working answer.
 */

export const CONFIG = {
  timezone: "Asia/Jerusalem",
  servicenow_base_url: "https://dev285329.service-now.com",
  grafana_dashboard_url: "https://company.grafana.example/d/han62lx",
};

export function knowledgeSources(overrides: Partial<KnowledgeSources> = {}): KnowledgeSources {
  return {
    generated_at: "2026-11-21T09:00:00+00:00",
    whatsapp: { status: "ready", export_contains_through: null, imported_at: null },
    servicenow: { status: "ready", last_successful_sync_at: "2026-11-21T08:00:00+00:00" },
    grafana_dci: {
      status: "ready",
      last_successful_sync_at: "2026-11-21T08:55:02+00:00",
      configured: true,
    },
    postgres: {
      status: "ready",
      database: "cloudvision",
      server_version: "16.4 (Debian 16.4-1.pgdg120+2)",
      size_bytes: 250 * 1024 * 1024,
      tables: 74,
      rows_estimate: 215_412,
    },
    ...overrides,
  };
}

function servicenowQueries(): ServiceNowQueries {
  return {
    generated_at: "2026-11-21T09:00:00+00:00",
    interval_minutes: 60,
    keeps_answers: true,
    next_round_at: "2026-11-21T10:00:00+00:00",
    query_literal_zone: "UTC",
    rules: { quiet_enabled: true },
    tables: [],
  };
}

export interface World {
  sources?: KnowledgeSources;
  grafana?: GrafanaOverview | Error;
  postgres?: PostgresOverview | Error;
  /** The answer kept for a request, by `phase:purpose`; a request not named has none kept. */
  outputs?: Record<string, GrafanaOutput | null>;
}

export function serve(world: World = {}): void {
  vi.mocked(fetch).mockImplementation(async (input): Promise<Response> => {
    const url = String(input);
    if (url.includes("/ui-config")) return jsonResponse(CONFIG);
    if (url.includes("/postgres/overview")) {
      const found = world.postgres ?? postgresOverview();
      return found instanceof Error ? jsonResponse({ detail: "no" }, 500) : jsonResponse(found);
    }
    const kept = /\/grafana\/requests\/(\w+)\/([^/]+)\/output$/.exec(url);
    if (kept) {
      const key = `${kept[1]}:${decodeURIComponent(kept[2] as string)}`;
      const found = world.outputs?.[key];
      return found ? jsonResponse(found) : jsonResponse({ detail: "none kept" }, 404);
    }
    if (url.includes("/grafana/overview")) {
      const found = world.grafana ?? grafanaOverview();
      return found instanceof Error ? jsonResponse({ detail: "no" }, 500) : jsonResponse(found);
    }
    if (url.includes("/servicenow/queries")) return jsonResponse(servicenowQueries());
    return jsonResponse(world.sources ?? knowledgeSources());
  });
}

export function asked(): string[] {
  return vi.mocked(fetch).mock.calls.map((call) => String(call[0]));
}

const TITLES: Record<SourceKind, string> = {
  servicenow: QUERIES_TITLE,
  grafana: GRAFANA_TITLE,
  postgres: POSTGRES_TITLE,
};

/** The popup, opened. */
export async function openPopup(): Promise<HTMLElement> {
  renderWithProviders(<KnowledgeSourcesButton />);
  await userEvent.click(screen.getByRole("button", { name: POPUP_TITLE }));
  return screen.findByRole("dialog", { name: POPUP_TITLE });
}

/** The sources window, opened by the mark of one source in the popup. */
export async function openWindow(source: SourceKind): Promise<HTMLElement> {
  const popup = await openPopup();
  await userEvent.click(await within(popup).findByRole("button", { name: TITLES[source] }));
  return screen.findByRole("dialog", { name: TITLES[source] });
}

/** Another source, by its tab. */
export async function chooseSource(dialog: HTMLElement, name: string): Promise<void> {
  const sources = within(dialog).getByRole("tablist", { name: "מקורות המידע" });
  await userEvent.click(within(sources).getByRole("tab", { name }));
}
