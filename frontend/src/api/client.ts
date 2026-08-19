/**
 * Minimal typed API client.
 *
 * The base URL is configuration-driven so no component ever hard-codes a
 * backend address. Credentials for ServiceNow, Grafana, PostgreSQL or local
 * models never reach the browser, so this client carries none.
 */

const DEFAULT_BASE_URL = "http://localhost:8000/api";

/** An error carrying the HTTP status of a non-2xx API response. */
export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(message: string, status: number, body: unknown = undefined) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

/** Normalise the configured base URL to a form without a trailing slash. */
export function resolveApiBaseUrl(rawBaseUrl?: string): string {
  const configured = rawBaseUrl?.trim();
  const base = configured && configured.length > 0 ? configured : DEFAULT_BASE_URL;
  return base.replace(/\/+$/, "");
}

export const API_BASE_URL = resolveApiBaseUrl(import.meta.env.VITE_API_BASE_URL);

export function buildUrl(path: string, baseUrl: string = API_BASE_URL): string {
  const suffix = path.startsWith("/") ? path : `/${path}`;
  return `${baseUrl}${suffix}`;
}

async function readBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return undefined;
  }
}

/**
 * Perform a JSON request.
 *
 * A non-2xx response throws {@link ApiError}. Health checks intentionally do
 * not use this helper for the 503 case: a degraded backend still returns a
 * meaningful body that the UI should render.
 */
export async function apiFetch<TResponse>(
  path: string,
  init: RequestInit = {},
): Promise<TResponse> {
  const response = await fetch(buildUrl(path), {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init.headers ?? {}),
    },
  });

  const body = await readBody(response);
  if (!response.ok) {
    throw new ApiError(
      `Request to ${path} failed with status ${response.status}`,
      response.status,
      body,
    );
  }

  return body as TResponse;
}

/**
 * Perform a JSON request, returning the parsed body together with its status.
 *
 * Used where a non-2xx response is still a valid, renderable answer.
 */
export async function apiFetchWithStatus<TResponse>(
  path: string,
  init: RequestInit = {},
): Promise<{ status: number; body: TResponse }> {
  const response = await fetch(buildUrl(path), {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init.headers ?? {}),
    },
  });

  const body = await readBody(response);
  if (body === undefined) {
    throw new ApiError(`Response from ${path} was not valid JSON`, response.status);
  }

  return { status: response.status, body: body as TResponse };
}
