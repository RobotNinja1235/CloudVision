import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  KnowledgeSources,
  SessionDetail,
  SessionListResponse,
} from "@/types/sessions";

import { apiFetch } from "./client";

export const SESSION_LIST_QUERY_KEY = "ai-sessions";
export const SESSION_DETAIL_QUERY_KEY = "ai-session";
export const KNOWLEDGE_SOURCES_QUERY_KEY = "knowledge-sources";

/** How many conversations one page of history holds. */
export const SESSION_PAGE_SIZE = 30;

export async function fetchSessions(query: string): Promise<SessionListResponse> {
  const trimmed = query.trim();
  const params = new URLSearchParams({ limit: String(SESSION_PAGE_SIZE) });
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
  return useQuery({
    queryKey: [SESSION_LIST_QUERY_KEY, query.trim()],
    queryFn: () => fetchSessions(query),
    placeholderData: (previous) => previous,
    staleTime: 10_000,
  });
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
