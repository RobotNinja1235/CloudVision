/**
 * The addresses of the AI page.
 *
 * The new chat is `/ai`; every conversation in the history has an address of its own, `/ai/12`, so
 * it can be opened in a tab, bookmarked, sent to a colleague and reached with the browser's back
 * button. The number is the conversation's id, the same one the API uses.
 */
export const AI_PATH = "/ai";

/** The address of one conversation. */
export function sessionPath(id: number): string {
  return `${AI_PATH}/${id}`;
}
