import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router-dom";

/** A query client with retries disabled so failure states appear immediately. */
export function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, refetchOnWindowFocus: false, staleTime: 0 },
    },
  });
}

/**
 * Render inside the app's providers.
 *
 * `route` sets the initial entry, so a test can start on the page it is about
 * instead of navigating there first. It defaults to `/`, which is what every
 * caller written before routing mattered relied on.
 */
export function renderWithProviders(ui: ReactElement, options: { route?: string } = {}) {
  const queryClient = createTestQueryClient();
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[options.route ?? "/"]}>{ui}</MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

/**
 * A matcher for a paragraph that *reads as* this text, whatever it is made of.
 *
 * `getByText` compares an element's own text nodes, so a sentence with a number set apart in its
 * own `<strong>` no longer matches the sentence. This compares what a reader sees: the paragraph's
 * whole text, markup aside.
 */
export function readsAs(text: string) {
  return (_content: string, element: Element | null) =>
    element?.tagName === "P" && element.textContent === text;
}

/** Build a `fetch` stub returning a JSON body with the given status. */
export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
