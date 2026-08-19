import { screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HomePage } from "@/pages/HomePage";
import type { HealthResponse } from "@/types/health";

import { jsonResponse, renderWithProviders } from "./testUtils";

const healthyPayload: HealthResponse = {
  status: "ok",
  service: "cloudvision-api",
  database: "ok",
  environment: "development",
  version: "0.1.0",
};

const degradedPayload: HealthResponse = {
  status: "unhealthy",
  service: "cloudvision-api",
  database: "unavailable",
  environment: "development",
  version: "0.1.0",
};

describe("HomePage", () => {
  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders the application title and tagline", () => {
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<HomePage />);

    expect(screen.getByRole("heading", { name: "CloudVision" })).toBeInTheDocument();
    expect(screen.getByText("Cloud Operations Intelligence")).toBeInTheDocument();
  });

  it("shows the loading state while health is being fetched", () => {
    vi.mocked(fetch).mockReturnValue(new Promise(() => {}));

    renderWithProviders(<HomePage />);

    expect(screen.getByText("Checking system status…")).toBeInTheDocument();
  });

  it("shows a healthy API and database when the backend reports ok", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(healthyPayload));

    renderWithProviders(<HomePage />);

    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(await screen.findByText("Healthy")).toBeInTheDocument();
    expect(screen.getByText("0.1.0")).toBeInTheDocument();
  });

  it("reports the database as unavailable when the backend returns 503", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(degradedPayload, 503));

    renderWithProviders(<HomePage />);

    expect(await screen.findByText("Unavailable")).toBeInTheDocument();
    // The API itself answered, so it is still reported as connected.
    expect(screen.getByText("Connected")).toBeInTheDocument();
  });

  it("shows a backend failure message when the API cannot be reached", async () => {
    vi.mocked(fetch).mockRejectedValue(new TypeError("Failed to fetch"));

    renderWithProviders(<HomePage />);

    await waitFor(() => {
      expect(screen.getByText("Backend unavailable")).toBeInTheDocument();
    });
  });

  it("calls the health endpoint of the configured API base URL", async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse(healthyPayload));

    renderWithProviders(<HomePage />);

    await screen.findByText("Connected");
    const [requestedUrl] = vi.mocked(fetch).mock.calls[0]!;
    expect(String(requestedUrl)).toMatch(/\/api\/health$/);
  });
});
