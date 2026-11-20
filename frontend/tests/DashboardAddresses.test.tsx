import { waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLocation } from "react-router-dom";

import { App } from "@/App";
import { changeDashboardPath } from "@/navigation/changeRanges";

import { jsonResponse, renderWithProviders } from "./testUtils";

/**
 * Every dashboard has one address format - `/statistics/<page>?range=<range>` - and opens on the
 * last week. The Activities dashboard used to keep its range in the path
 * (`/statistics/changes/last-week`); that address still opens and becomes the one above.
 */

let here = "";

function Probe() {
  const location = useLocation();
  here = `${location.pathname}${location.search}`;
  return null;
}

beforeEach(() => {
  here = "";
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/ui-config")) return jsonResponse({ timezone: "Asia/Jerusalem" });
      return jsonResponse({});
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function open(route: string) {
  return renderWithProviders(
    <>
      <App />
      <Probe />
    </>,
    { route },
  );
}

const query = () => new URLSearchParams(here.split("?")[1] ?? "");
const path = () => here.split("?")[0];

describe("the default range", () => {
  it.each([
    "/statistics/changes",
    "/statistics/incidents",
    "/statistics/requests",
    "/statistics/problems",
  ])("%s opens on the last week, written in its own address", async (page) => {
    open(page);

    await waitFor(() => expect(query().get("range")).toBe("last-week"));
    expect(path()).toBe(page);
  });
});

describe("the Activities dashboard's address", () => {
  it("is the one the other dashboards have", async () => {
    open("/statistics/changes?range=last-month&team=Software");

    await waitFor(() => expect(query().get("range")).toBe("last-month"));
    expect(path()).toBe("/statistics/changes");
    expect(query().get("team")).toBe("Software");
  });

  it("is reached from the old one, which keeps its team and its dates", async () => {
    open("/statistics/changes/custom?from=2026-09-01&to=2026-09-03&team=Network");

    await waitFor(() => expect(query().get("range")).toBe("custom"));
    expect(path()).toBe("/statistics/changes");
    // The range first, then what the old address carried.
    expect(here).toBe(
      "/statistics/changes?range=custom&from=2026-09-01&to=2026-09-03&team=Network",
    );
    expect(query().get("from")).toBe("2026-09-01");
    expect(query().get("to")).toBe("2026-09-03");
    expect(query().get("team")).toBe("Network");
  });

  it("is reached from the old one for every range", async () => {
    open("/statistics/changes/last-week");

    await waitFor(() => expect(here).toBe("/statistics/changes?range=last-week"));
  });

  it("falls back to the default for an old address that names no range", async () => {
    open("/statistics/changes/not-a-range");

    await waitFor(() => expect(here).toBe("/statistics/changes?range=last-week"));
  });

  it("is built the same way by the helper that builds it", () => {
    expect(changeDashboardPath({ preset: "last_week" })).toBe(
      "/statistics/changes?range=last-week",
    );
    expect(
      changeDashboardPath({
        preset: "custom",
        custom: { start: "2026-09-01", end: "2026-09-03" },
        team: "Software",
      }),
    ).toBe("/statistics/changes?range=custom&from=2026-09-01&to=2026-09-03&team=Software");
  });
});
