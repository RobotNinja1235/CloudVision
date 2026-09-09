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

    // The AI page's own heading. The shell owns the CloudVision wordmark;
    // the page under it is the assistant, and since Phase 15.2 it says so
    // rather than repeating the product name as its title.
    expect(
      await screen.findByRole("heading", { name: /AI/, level: 1 }),
    ).toBeInTheDocument();
  });
});
