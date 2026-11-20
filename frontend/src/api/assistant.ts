import { useMutation, useQuery } from "@tanstack/react-query";

import type {
  AIReadiness,
  ChatRequest,
  ChatResponse,
  ConversationResponse,
} from "@/types/assistant";

import { ApiError, apiFetch } from "./client";

export const CONVERSATION_QUERY_KEY = "ai-conversation";
export const READINESS_QUERY_KEY = "ai-readiness";

/**
 * Ask one question.
 *
 * A gateway outage, an empty index and an unsupported question all come back
 * as `200` with `insufficient_evidence` set - the turn happened, and what it
 * found is the content. So a rejected promise here means a genuine transport
 * or validation failure, which is what the retry affordance is for.
 */
export async function postChat(payload: ChatRequest): Promise<ChatResponse> {
  const response = await apiFetch<ChatResponse | undefined>("/ai/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  // A 2xx with an unreadable body parses to `undefined`. Turning that into a
  // rejection puts it on the error path the UI already handles, instead of
  // letting the success handler dereference nothing and take the page down.
  if (response === undefined || response === null) {
    throw new ApiError("The assistant returned an unreadable response", 200);
  }

  return response;
}

export async function fetchConversation(conversationId: number): Promise<ConversationResponse> {
  return apiFetch<ConversationResponse>(`/ai/conversations/${conversationId}`);
}

export const RECORD_PAGE_QUERY_KEY = "ai-record-page";

/** One page of the records a table in an answer showed, as the server read it just now. */
export interface RecordPage {
  rows: Record<string, unknown>[];
  offset: number;
  page_size: number;
  total: number;
}

/**
 * The page of a stored listing that starts `offset` records in.
 *
 * The request names the answer and the evidence that listed the records, and never what to look
 * for: the server runs the query it stored with that evidence. So there is nothing here to
 * build a filter from, and nothing a page can show that the question had not already asked for.
 *
 * The one thing it may add is `states`: the stored states of a status chip, which narrow the
 * answer's own records to those in them (the list a click on "נסגר" opens). The server keeps what
 * the question said about state and only ever takes records away.
 */
export async function fetchRecordPage(
  conversationId: number,
  messageId: number,
  evidenceId: string,
  offset: number,
  states: readonly number[] = [],
): Promise<RecordPage> {
  const narrowed = states.length > 0 ? `&states=${states.join(",")}` : "";
  const page = await apiFetch<RecordPage | undefined>(
    `/ai/sessions/${conversationId}/messages/${messageId}/sources/${encodeURIComponent(
      evidenceId,
    )}/rows?offset=${offset}${narrowed}`,
  );
  if (
    page === undefined ||
    page === null ||
    !Array.isArray(page.rows) ||
    typeof page.total !== "number"
  ) {
    throw new ApiError("The page of records was unreadable", 200);
  }
  return page;
}

/**
 * A page of a table, kept while the next one loads so the table does not blink.
 *
 * The page the answer itself carries is not fetched: pass `null` for it, and only the pages
 * after it (or before it) cost a request.
 */
export function useRecordPage(
  conversationId: number,
  messageId: number,
  evidenceId: string,
  offset: number | null,
  states: readonly number[] = [],
) {
  return useQuery({
    queryKey: [RECORD_PAGE_QUERY_KEY, conversationId, messageId, evidenceId, offset, ...states],
    queryFn: () => fetchRecordPage(conversationId, messageId, evidenceId, offset as number, states),
    enabled: offset !== null,
    staleTime: 30_000,
    placeholderData: (previous) => previous,
    retry: false,
  });
}

export function useChat() {
  return useMutation({ mutationFn: postChat });
}

/**
 * Restore an open conversation.
 *
 * Disabled until there is an id to fetch, so opening the page fresh performs
 * no request at all.
 */
export function useConversation(conversationId: number | null) {
  return useQuery({
    queryKey: [CONVERSATION_QUERY_KEY, conversationId],
    queryFn: () => fetchConversation(conversationId as number),
    enabled: conversationId !== null,
    staleTime: 30_000,
  });
}

/**
 * Whether the assistant can answer, and what is standing in the way.
 *
 * Fetched once when the page opens rather than polled. The backend contacts
 * nothing to answer it, so this is cheap - but readiness changes when someone
 * edits configuration and restarts a process, which is not a thing that
 * happens while a user watches, and a poll would be motion with no news.
 *
 * A failure to fetch is deliberately *not* treated as "not ready". The chat
 * endpoint is what decides whether a question can be answered; a readiness
 * call that could not complete says nothing about that, and blocking the
 * composer on it would break the page over its own diagnostic.
 */
export function useAIReadiness() {
  return useQuery({
    queryKey: [READINESS_QUERY_KEY],
    queryFn: () => apiFetch<AIReadiness>("/ai/readiness"),
    staleTime: 60_000,
    retry: false,
  });
}
