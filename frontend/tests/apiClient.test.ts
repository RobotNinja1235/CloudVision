import { describe, expect, it } from "vitest";

import { ApiError, buildUrl, resolveApiBaseUrl } from "@/api/client";

describe("resolveApiBaseUrl", () => {
  it("uses the configured base URL", () => {
    expect(resolveApiBaseUrl("https://cloudvision.internal/api")).toBe(
      "https://cloudvision.internal/api",
    );
  });

  it("strips trailing slashes", () => {
    expect(resolveApiBaseUrl("http://localhost:8000/api///")).toBe("http://localhost:8000/api");
  });

  it("falls back to the local development API when unset or blank", () => {
    expect(resolveApiBaseUrl(undefined)).toBe("http://localhost:8000/api");
    expect(resolveApiBaseUrl("   ")).toBe("http://localhost:8000/api");
  });
});

describe("buildUrl", () => {
  it("joins the base URL and path exactly once", () => {
    expect(buildUrl("/health", "http://localhost:8000/api")).toBe(
      "http://localhost:8000/api/health",
    );
    expect(buildUrl("health", "http://localhost:8000/api")).toBe(
      "http://localhost:8000/api/health",
    );
  });
});

describe("ApiError", () => {
  it("keeps the HTTP status available to callers", () => {
    const error = new ApiError("boom", 502, { detail: "Internal server error" });

    expect(error).toBeInstanceOf(Error);
    expect(error.status).toBe(502);
    expect(error.body).toEqual({ detail: "Internal server error" });
  });
});
