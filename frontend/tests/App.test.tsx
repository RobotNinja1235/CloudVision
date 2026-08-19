import { screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "@/App";

import { jsonResponse, renderWithProviders } from "./testUtils";

describe("App", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        jsonResponse({
          status: "ok",
          service: "cloudvision-api",
          database: "ok",
          environment: "development",
          version: "0.1.0",
        }),
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("renders the home page at the root route", async () => {
    renderWithProviders(<App />);

    expect(await screen.findByRole("heading", { name: "CloudVision" })).toBeInTheDocument();
  });
});
