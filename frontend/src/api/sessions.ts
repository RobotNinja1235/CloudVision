import { useMemo } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  GrafanaOutput,
  GrafanaOverview,
  GrafanaPhase,
  KnowledgeSources,
  PostgresOverview,
  ServiceNowOutput,
  ServiceNowQueries,
  SessionDetail,
  SessionListResponse,
  WhatsAppImportResult,
  WhatsAppValidationResult,
} from "@/types/sessions";

import { apiFetch } from "./client";

export const SESSION_LIST_QUERY_KEY = "ai-sessions";
export const SESSION_DETAIL_QUERY_KEY = "ai-session";
export const KNOWLEDGE_SOURCES_QUERY_KEY = "knowledge-sources";
export const SERVICENOW_QUERIES_QUERY_KEY = "servicenow-queries";

/** How many conversations one page of history holds. */
export const SESSION_PAGE_SIZE = 30;

export async function fetchSessions(query: string, offset = 0): Promise<SessionListResponse> {
  const trimmed = query.trim();
  const params = new URLSearchParams({ limit: String(SESSION_PAGE_SIZE) });
  if (offset > 0) {
    params.set("offset", String(offset));
  }
  if (trimmed.length > 0) {
    params.set("q", trimmed);
  }
  return apiFetch<SessionListResponse>(`/ai/sessions?${params.toString()}`);
}

/**
 * The history list.
 *
 * `query` is part of the key, so TanStack Query does the work a hand-rolled
 * search would need cancellation for: a response for an abandoned query can
 * never overwrite the current one, because it is cached under a different key
 * and is not what this hook is reading. `placeholderData` keeps the previous
 * page on screen while the next loads, so typing does not blank the sidebar
 * between keystrokes.
 */
export function useSessions(query: string) {
  const result = useInfiniteQuery({
    queryKey: [SESSION_LIST_QUERY_KEY, query.trim()],
    queryFn: ({ pageParam }) => fetchSessions(query, pageParam),
    initialPageParam: 0,
    // The next page starts after the conversations already held, so a conversation added at the
    // top between two pages shifts nothing the reader has not seen: duplicates are dropped below.
    getNextPageParam: (last) => (last.has_more ? last.offset + last.sessions.length : undefined),
    placeholderData: (previous) => previous,
    staleTime: 10_000,
  });
  const pages = result.data?.pages;
  // Every conversation loaded so far, as one list - the history is the whole of it, not one page.
  const data = useMemo(() => {
    if (!pages || pages.length === 0) return undefined;
    const seen = new Set<number>();
    const sessions = pages
      .flatMap((page) => page.sessions ?? [])
      .filter((session) => (seen.has(session.id) ? false : (seen.add(session.id), true)));
    const last = pages[pages.length - 1] as SessionListResponse;
    return { sessions, total: last.total ?? sessions.length, has_more: last.has_more ?? false };
  }, [pages]);
  return {
    data,
    isError: result.isError,
    isPending: result.isPending,
    hasNextPage: result.hasNextPage,
    isFetchingNextPage: result.isFetchingNextPage,
    fetchNextPage: result.fetchNextPage,
  };
}

export async function fetchSession(sessionId: number): Promise<SessionDetail> {
  return apiFetch<SessionDetail>(`/ai/sessions/${sessionId}`);
}

/**
 * One conversation, restored.
 *
 * Disabled until there is an id, so opening the page fresh performs no request.
 * `staleTime: 0` because a conversation grows: after a follow-up is answered,
 * the cached copy is one turn behind, and the page invalidates it rather than
 * serving a transcript missing the answer the user just read.
 */
export function useSession(sessionId: number | null) {
  return useQuery({
    queryKey: [SESSION_DETAIL_QUERY_KEY, sessionId],
    queryFn: () => fetchSession(sessionId as number),
    enabled: sessionId !== null,
    staleTime: 0,
  });
}

export async function renameSession(sessionId: number, title: string): Promise<void> {
  await apiFetch(`/ai/sessions/${sessionId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title }),
  });
}

export async function deleteSession(sessionId: number): Promise<void> {
  await apiFetch(`/ai/sessions/${sessionId}`, { method: "DELETE" });
}

export function useRenameSession() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, title }: { id: number; title: string }) => renameSession(id, title),
    onSuccess: (_result, variables) => {
      void client.invalidateQueries({ queryKey: [SESSION_LIST_QUERY_KEY] });
      void client.invalidateQueries({ queryKey: [SESSION_DETAIL_QUERY_KEY, variables.id] });
    },
  });
}

export function useDeleteSession() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => deleteSession(id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: [SESSION_LIST_QUERY_KEY] });
    },
  });
}

/**
 * How current each knowledge source is.
 *
 * The backend contacts nothing to answer this - it reads its own import and
 * synchronisation records - so it is cheap, and it stays available at exactly
 * the moment a source is down and somebody opens this to find out why.
 */
export function useKnowledgeSources(enabled: boolean) {
  return useQuery({
    queryKey: [KNOWLEDGE_SOURCES_QUERY_KEY],
    queryFn: () => apiFetch<KnowledgeSources>("/knowledge/sources"),
    enabled,
    staleTime: 60_000,
  });
}

/**
 * The last request sent to ServiceNow for each table of the pull, address and all.
 *
 * Read from the database like the sources above - nothing is sent to ServiceNow to answer it - and
 * only while the window that shows it is open. A short staleness, because the point of the window is
 * to look again: a request leaves every hour and the owner is waiting to see what it returned.
 */
export function useServiceNowQueries(enabled: boolean) {
  return useQuery({
    queryKey: [SERVICENOW_QUERIES_QUERY_KEY],
    queryFn: () => apiFetch<ServiceNowQueries>("/servicenow/queries"),
    enabled,
    staleTime: 15_000,
  });
}

/**
 * What the instance answered to one table's last request.
 *
 * Asked for when a person opens the output, one table at a time - the list never carries an answer
 * (a table can hold up to 200 KB of it). The moment of the request is in the key: a newer request is
 * a different answer, so pressing "refresh" on the list shows the new one rather than a cached old.
 */
export function useServiceNowOutput(
  table: string,
  requestedAt: string | null,
  enabled: boolean,
  phase: "hourly" | "general" = "hourly",
) {
  return useQuery({
    queryKey: [SERVICENOW_QUERIES_QUERY_KEY, "output", phase, table, requestedAt],
    queryFn: () =>
      apiFetch<ServiceNowOutput>(
        `/servicenow/queries/${encodeURIComponent(table)}/output${
          phase === "general" ? "?phase=general" : ""
        }`,
      ),
    enabled,
    staleTime: 15_000,
  });
}

/**
 * The "Postgres DB" category of the sources window: the server, and every table with its rows and
 * its size. Read from the database (nothing leaves), and only while the category is open: counting
 * every table is not free.
 */
export function usePostgresOverview(enabled: boolean) {
  return useQuery({
    queryKey: [SERVICENOW_QUERIES_QUERY_KEY, "postgres-overview"],
    queryFn: () => apiFetch<PostgresOverview>("/postgres/overview"),
    enabled,
    staleTime: 15_000,
  });
}

/**
 * The "Grafana" category: what the deployment is told about Grafana, what the DCI sync last did,
 * and every request that left for Grafana with a summary of what came back. Read from the
 * database; opening it sends nothing to Grafana.
 */
export function useGrafanaOverview(enabled: boolean) {
  return useQuery({
    queryKey: [SERVICENOW_QUERIES_QUERY_KEY, "grafana-overview"],
    queryFn: () => apiFetch<GrafanaOverview>("/grafana/overview"),
    enabled,
    staleTime: 15_000,
  });
}

/**
 * What Grafana answered to one request, as much of it as was kept - asked for when a person opens
 * it, one request at a time: the list carries summaries, never an answer (it can be a quarter of a
 * megabyte). The moment of the request is in the key, so a newer request is a different answer.
 */
export function useGrafanaOutput(
  phase: GrafanaPhase,
  purpose: string,
  requestedAt: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: [SERVICENOW_QUERIES_QUERY_KEY, "grafana-output", phase, purpose, requestedAt],
    queryFn: () =>
      apiFetch<GrafanaOutput>(`/grafana/requests/${phase}/${encodeURIComponent(purpose)}/output`),
    enabled,
    staleTime: 15_000,
  });
}

/**
 * Step one: offer a candidate export and be told what importing it would do.
 *
 * **Changes nothing.** The bytes are staged beside the live export, parsed and
 * counted; the canonical file is untouched and no row is written. What comes
 * back is what a confirmation *would* do.
 *
 * The `File` is sent as the request body itself rather than wrapped in a
 * `FormData`. A `File` is a `Blob`, so the browser streams it and sets the
 * length; multipart would add an encoding on this side and a parser on the
 * other to carry bytes that need neither.
 *
 * No filename is sent, and the server would not read one: the destination is
 * the canonical export, computed from configuration.
 */
export async function validateWhatsAppExport(file: File): Promise<WhatsAppValidationResult> {
  return apiFetch<WhatsAppValidationResult>("/knowledge/whatsapp/validate", {
    method: "POST",
    headers: { "Content-Type": "text/plain; charset=utf-8" },
    body: file,
  });
}

/**
 * Step two: the operator has seen the candidate and said yes.
 *
 * The token is the digest the validation returned. It is not decoration - the
 * server refuses a confirmation whose token does not match what is staged - so
 * a confirmation can only ever apply to the bytes the operator was shown.
 */
export async function confirmWhatsAppExport(token: string): Promise<WhatsAppImportResult> {
  return apiFetch<WhatsAppImportResult>(
    `/knowledge/whatsapp/import?token=${encodeURIComponent(token)}`,
    { method: "POST" },
  );
}

export function useValidateWhatsAppExport() {
  return useMutation({ mutationFn: (file: File) => validateWhatsAppExport(file) });
}

export function useConfirmWhatsAppExport() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (token: string) => confirmWhatsAppExport(token),
    onSuccess: () => {
      // The freshness card is now wrong - it was read before this import.
      void client.invalidateQueries({ queryKey: [KNOWLEDGE_SOURCES_QUERY_KEY] });
    },
  });
}
