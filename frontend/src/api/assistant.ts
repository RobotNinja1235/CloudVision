import { useMutation, useQuery } from "@tanstack/react-query";

import type { ChatRequest, ChatResponse, ConversationResponse } from "@/types/assistant";

import { ApiError, apiFetch } from "./client";

export const CONVERSATION_QUERY_KEY = "ai-conversation";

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
