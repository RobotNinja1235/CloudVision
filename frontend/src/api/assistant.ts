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
