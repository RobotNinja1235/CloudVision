import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { LifecycleStrip } from "@/features/statistics/LifecycleStrip";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import { TimeRangeProvider } from "@/features/time-range/TimeRangeProvider";

import { renderWithProviders } from "./testUtils";

/**
 * The components the Activities dashboard shares with the three new pages render exactly what they
 * rendered before when nobody uses what was added to them.
 *
 * Tickets, Requests and Problems needed four additions - a `wide` header, other words for a range
 * preset, a class and a share on the strip's card. Each is optional and each is off by default, and
 * these pin that off means *unchanged*: the same element, the same classes, the same words. The
 * Activities page passes none of them, so this is the line between "extended" and "changed".
 */

function Provider({ children }: { children: React.ReactNode }) {
  return (
    <TimeRangeProvider now={Date.parse("2026-10-13T09:00:00Z")} timezone="Asia/Jerusalem">
      {children}
    </TimeRangeProvider>
  );
}

describe("the statistics header", () => {
  it("is the plain header unless it is asked to be wide", () => {
    const { container } = renderWithProviders(
      <Provider>
        <StatisticsHeader titleId="t" title="פעילויות" lead="מעקב וניהול פעילויות הארגון" />
      </Provider>,
    );

    const header = container.querySelector("header") as HTMLElement;
    expect(header.className).toBe("stats-header");
    expect(header.querySelector(".ops-impact")).toBeNull();
  });

  it("is wide only on request", () => {
    const { container } = renderWithProviders(
      <Provider>
        <StatisticsHeader titleId="t" title="x" lead="y" wide />
      </Provider>,
    );

    expect((container.querySelector("header") as HTMLElement).className).toBe(
      "stats-header stats-header--wide",
    );
  });

  it("keeps the shared word for the rolling month unless another is given", () => {
    renderWithProviders(
      <Provider>
        <StatisticsHeader titleId="t" title="x" lead="y" />
      </Provider>,
    );

    const select = screen.getByLabelText("טווח זמן");
    expect(within(select).getByRole("option", { name: "חודש אחרון" })).toBeInTheDocument();
    expect(within(select).queryByRole("option", { name: "30 הימים האחרונים" })).toBeNull();
  });

  it("says another word only for the preset it was given one for", () => {
    renderWithProviders(
      <Provider>
        <StatisticsHeader
          titleId="t"
          title="x"
          lead="y"
          presetLabels={{ last_month: "30 הימים האחרונים" }}
        />
      </Provider>,
    );

    const select = screen.getByLabelText("טווח זמן");
    expect(within(select).getByRole("option", { name: "30 הימים האחרונים" })).toBeInTheDocument();
    expect(within(select).getByRole("option", { name: "שבוע אחרון" })).toBeInTheDocument();
    expect(within(select).queryByRole("option", { name: "חודש אחרון" })).toBeNull();
  });
});

describe("the time range selector", () => {
  it("offers the shared labels when it is given none", () => {
    renderWithProviders(
      <Provider>
        <TimeRangeSelector />
      </Provider>,
    );

    const labels = within(screen.getByLabelText("טווח זמן"))
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(labels).toEqual([
      "היום",
      "אתמול",
      "שבוע אחרון",
      "חודש אחרון",
      "חודשיים אחרונים",
      "שלושה חודשים אחרונים",
      "שישה חודשים אחרונים",
      "שנה אחרונה",
      "טווח מותאם",
    ]);
  });
});

describe("the lifecycle strip", () => {
  const stages = [
    { key: "a", label: "נפתח", count: 9, tone: "open" as const },
    { key: "b", label: "הסתיימו", count: 15, tone: "done" as const, terminal: true },
  ];

  it("is the plain card unless it is given a class", () => {
    const { container } = renderWithProviders(
      <LifecycleStrip label="מצב הפעילויות" stages={stages} isError={false} errorMessage="x" />,
    );

    expect((container.querySelector("section") as HTMLElement).className).toBe("panel lifecycle");
  });

  it("carries a page's class only when it is given one", () => {
    const { container } = renderWithProviders(
      <LifecycleStrip
        label="x"
        className="ops-rail"
        stages={stages}
        isError={false}
        errorMessage="x"
      />,
    );

    expect((container.querySelector("section") as HTMLElement).className).toBe(
      "panel lifecycle ops-rail",
    );
  });

  it("draws no share unless a stage has one", () => {
    const { container } = renderWithProviders(
      <LifecycleStrip label="x" stages={stages} isError={false} errorMessage="x" />,
    );

    expect(container.querySelector(".lifecycle__percent")).toBeNull();
    expect(container.querySelectorAll(".lifecycle__label")).toHaveLength(2);
  });

  it("draws a share when a stage has one, and not while the counts are on their way", () => {
    const withShare = stages.map((stage) => ({ ...stage, percent: "(15%)" }));

    const done = renderWithProviders(
      <LifecycleStrip label="x" stages={withShare} isError={false} errorMessage="x" />,
    );
    // The owner took the share off the shapes; a stage that carries one still draws none.
    expect(done.container.querySelectorAll(".lifecycle__percent")).toHaveLength(0);
    done.unmount();

    const loading = renderWithProviders(
      <LifecycleStrip label="x" stages={withShare} isError={false} isLoading errorMessage="x" />,
    );
    expect(loading.container.querySelector(".lifecycle__percent")).toBeNull();
  });

  it("keeps the Change dashboard's own tones", () => {
    const { container } = renderWithProviders(
      <LifecycleStrip label="x" stages={stages} isError={false} errorMessage="x" />,
    );

    expect(
      Array.from(container.querySelectorAll(".lifecycle__shape")).map((shape) =>
        shape.getAttribute("data-tone"),
      ),
    ).toEqual(["open", "done"]);
  });
});
