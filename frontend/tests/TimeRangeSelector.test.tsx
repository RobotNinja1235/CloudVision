/**
 * The shared filter as a user drives it.
 *
 * The resolution maths is proved in `timeRangePresets.test.ts`; this is about
 * the control - that the selection reaches consumers, that a bad custom range
 * withholds a window instead of guessing one, and that the zone the boundaries
 * were computed in is the configured one rather than the browser's.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import { zoneLabel } from "@/features/time-range/zoneLabel";
import { useTimeRange } from "@/features/time-range/timeRangeState";
import { toQuery } from "@/types/timeRange";

import { createTestQueryClient } from "./testUtils";

/** Wednesday 12 August 2026, 09:30 UTC. */
const NOW = Date.UTC(2026, 7, 12, 9, 30);
const TZ = "Asia/Jerusalem";

/** Shows exactly what a future dashboard would receive. */
function Consumer() {
  const { range } = useTimeRange();
  return <div data-testid="consumer">{range ? JSON.stringify(toQuery(range)) : "no-range"}</div>;
}

function renderSelector(timezone = TZ) {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TimeRangeProvider now={NOW} timezone={timezone}>
        <TimeRangeSelector />
        <Consumer />
      </TimeRangeProvider>
    </QueryClientProvider>,
  );
}

function received(): Record<string, string> | null {
  const text = screen.getByTestId("consumer").textContent ?? "";
  return text === "no-range" ? null : JSON.parse(text);
}

describe("time range selector", () => {
  it("offers every required preset", () => {
    renderSelector();

    const labels = [
      "היום",
      "אתמול",
      "שבוע אחרון",
      "חודש אחרון",
      "חודשיים אחרונים",
      "שלושה חודשים אחרונים",
      "שישה חודשים אחרונים",
      "שנה אחרונה",
      "טווח מותאם",
    ];
    for (const label of labels) {
      expect(screen.getByRole("option", { name: label })).toBeInTheDocument();
    }
  });

  it("offers no hour preset to a dashboard that does not ask for one", () => {
    // The hour presets belong to the DCI page, which hands them to this control.
    // Every other dashboard mounts it bare, and its question is about days.
    renderSelector();

    const labels = screen.getAllByRole("option").map((option) => option.textContent);

    expect(labels).toHaveLength(9);
    for (const hours of ["שעה אחרונה", "3 שעות אחרונות", "12 שעות אחרונות"]) {
      expect(labels).not.toContain(hours);
    }
  });

  it("offers the options it is given, in the order it is given them", () => {
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <TimeRangeProvider now={NOW} timezone={TZ}>
          <TimeRangeSelector presets={["last_hour", "today", "custom"]} />
        </TimeRangeProvider>
      </QueryClientProvider>,
    );

    expect(screen.getAllByRole("option").map((option) => option.textContent)).toEqual([
      "שעה אחרונה",
      "היום",
      "טווח מותאם",
    ]);
  });

  it("holds a day in each custom field unless it is told to hold a time too", async () => {
    renderSelector();
    await userEvent.selectOptions(screen.getByLabelText("טווח זמן"), "custom");

    expect(screen.getByLabelText("מתאריך")).toHaveAttribute("type", "date");
    expect(screen.getByLabelText("עד תאריך")).toHaveAttribute("type", "date");
  });

  it("holds a date and a time in the one field when it is told to", async () => {
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <TimeRangeProvider now={NOW} timezone={TZ}>
          <TimeRangeSelector customInput="datetime-local" />
        </TimeRangeProvider>
      </QueryClientProvider>,
    );
    await userEvent.selectOptions(screen.getByLabelText("טווח זמן"), "custom");

    expect(screen.getByLabelText("מתאריך")).toHaveAttribute("type", "datetime-local");
    expect(screen.getByLabelText("עד תאריך")).toHaveAttribute("type", "datetime-local");
  });

  it("starts on the documented default preset", () => {
    renderSelector();
    expect(screen.getByLabelText("טווח זמן")).toHaveValue("last_3_months");
  });

  it("hands a consumer the normalized three-field range and nothing else", () => {
    renderSelector();

    const query = received();
    expect(query).not.toBeNull();
    // Presentation metadata - the preset name, the Hebrew label - must not
    // reach the API contract.
    expect(Object.keys(query ?? {}).sort()).toEqual(["from", "timezone", "to"]);
  });

  it("updates the consumer when the preset changes", async () => {
    const user = userEvent.setup();
    renderSelector();

    const before = received();
    await user.selectOptions(screen.getByLabelText("טווח זמן"), "today");
    const after = received();

    expect(after?.from).not.toBe(before?.from);
    expect(after?.from).toBe("2026-08-11T21:00:00.000Z");
    expect(after?.to).toBe("2026-08-12T21:00:00.000Z");
  });

  it("shows the applied window so an assumed range is never silent", async () => {
    const user = userEvent.setup();
    renderSelector();

    await user.selectOptions(screen.getByLabelText("טווח זמן"), "yesterday");
    // Scoped to the applied-window line: the same word is also an <option>,
    // and finding it there would prove nothing about what was applied.
    expect(screen.getByText("אתמול", { selector: "span" })).toBeInTheDocument();
  });

  it("names the timezone the boundaries were computed in", () => {
    renderSelector();
    // Phase 15.6 forbids surfacing the raw IANA identifier, so the assertion
    // moved to the label a reader actually sees. The contract the test
    // guards is unchanged and strictly stronger: the zone must be named,
    // and the key must not appear.
    expect(screen.getByText(zoneLabel(TZ))).toBeInTheDocument();
    expect(screen.queryByText(TZ)).not.toBeInTheDocument();
  });

  it("uses the configured zone rather than the browser's", () => {
    // Same clock, a different configured zone: the resolved instants move.
    renderSelector("Pacific/Honolulu");

    expect(screen.getByText(zoneLabel("Pacific/Honolulu"))).toBeInTheDocument();
    expect(received()?.timezone).toBe("Pacific/Honolulu");
  });

  describe("custom dates", () => {
    it("reveals the date inputs only for the custom preset", async () => {
      const user = userEvent.setup();
      renderSelector();

      expect(screen.queryByLabelText("מתאריך")).not.toBeInTheDocument();
      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      expect(screen.getByLabelText("מתאריך")).toBeInTheDocument();
      expect(screen.getByLabelText("עד תאריך")).toBeInTheDocument();
    });

    it("turns an inclusive end date into an exclusive boundary", async () => {
      const user = userEvent.setup();
      renderSelector();

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("מתאריך"));
      await user.type(screen.getByLabelText("מתאריך"), "2026-08-10");
      await user.clear(screen.getByLabelText("עד תאריך"));
      await user.type(screen.getByLabelText("עד תאריך"), "2026-08-12");

      // Three whole days: the upper bound is the start of the 13th.
      expect(received()?.from).toBe("2026-08-09T21:00:00.000Z");
      expect(received()?.to).toBe("2026-08-12T21:00:00.000Z");
    });

    it("withholds a range and explains when the dates are reversed", async () => {
      const user = userEvent.setup();
      renderSelector();

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("מתאריך"));
      await user.type(screen.getByLabelText("מתאריך"), "2026-08-12");
      await user.clear(screen.getByLabelText("עד תאריך"));
      await user.type(screen.getByLabelText("עד תאריך"), "2026-08-10");

      // No range at all, rather than a silently swapped or empty one.
      expect(received()).toBeNull();
      expect(screen.getByRole("alert")).toHaveTextContent("טווח התאריכים אינו תקין");
    });

    it("recovers once the dates make sense again", async () => {
      const user = userEvent.setup();
      renderSelector();

      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      await user.clear(screen.getByLabelText("עד תאריך"));
      await user.type(screen.getByLabelText("עד תאריך"), "2026-08-01");
      expect(received()).toBeNull();

      await user.clear(screen.getByLabelText("עד תאריך"));
      await user.type(screen.getByLabelText("עד תאריך"), "2026-08-20");
      expect(received()).not.toBeNull();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });
  });

  describe("accessibility", () => {
    it("labels every control", async () => {
      const user = userEvent.setup();
      renderSelector();

      expect(screen.getByLabelText("טווח זמן")).toBeInTheDocument();
      await user.selectOptions(screen.getByLabelText("טווח זמן"), "custom");
      expect(screen.getByLabelText("מתאריך")).toBeInTheDocument();
      expect(screen.getByLabelText("עד תאריך")).toBeInTheDocument();
    });

    it("is operable from the keyboard", async () => {
      const user = userEvent.setup();
      renderSelector();

      await user.tab();
      expect(screen.getByLabelText("טווח זמן")).toHaveFocus();
    });
  });
});
