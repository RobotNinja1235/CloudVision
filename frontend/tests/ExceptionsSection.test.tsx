import { cleanup, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ExceptionsSection } from "@/features/coordination/ExceptionsSection";
import type { ActivitySummary } from "@/types/coordination";

import { renderWithProviders } from "./testUtils";

/**
 * The "איחורים וחריגות" section of a finished activity's record: the plan against what happened.
 *
 * Three cards - the start, the end, the length - each saying what was planned, what happened and how
 * far apart they are. The delay and the overrun are the instance's own figures and are drawn in the
 * red the Activities tables draw them in. Over the cards stands one centred red line that names the
 * section (the owner, 2026-11-03); the section has no verdict chip and draws no picture of the two
 * intervals on an axis: the owner removed both, and what else says it is the exceptions is its rose
 * ground (CSS, which jsdom does not paint).
 */

function finished(overrides: Partial<ActivitySummary> = {}): ActivitySummary {
  return {
    sys_id: "a1",
    number: "CHG1",
    title: "t",
    team: "Identity",
    service: "Kafka",
    planned_start: "2026-10-04T10:00:00Z",
    planned_end: "2026-10-04T12:00:00Z",
    u_state: 3,
    state_label: "הסתיים",
    u_type: null,
    type_label: null,
    planned_duration_seconds: 7200,
    actual_start: "2026-10-04T10:00:00Z",
    actual_end: "2026-10-04T13:30:00Z",
    change_type: null,
    actual_duration_seconds: 12600,
    delay_seconds: 5400,
    percents_exceeded: 75,
    state_since: null,
    ...overrides,
  };
}

/** The line over the cards: the section says what it is, and that it is about the finished activity. */
const HEADING = "איחורים וחריגות לאחר סיום הפעילות";

function render(summary: ActivitySummary, showNames = false) {
  renderWithProviders(
    <ExceptionsSection summary={summary} timeZone="Asia/Jerusalem" showNames={showNames} />,
  );
  return screen.getByRole("region", { name: HEADING });
}

describe("the exceptions of a finished activity", () => {
  it("says the plan and what happened, for the start, the end and the length", () => {
    const section = render(finished());

    for (const label of [
      "התחלה מתוכננת",
      "התחלה בפועל",
      "סיום מתוכנן",
      "סיום בפועל",
      "משך מתוכנן",
      "משך בפועל",
    ]) {
      expect(within(section).getByText(label)).toBeInTheDocument();
    }
    for (const title of ["התחלה", "סיום", "משך"]) {
      expect(within(section).getByRole("heading", { name: title, level: 4 })).toBeInTheDocument();
    }
    // The cards are in the order the work happened, which on an RTL page runs from the right.
    const kinds = [...section.querySelectorAll(".coord-exceptions__card")].map(
      (card) => (card as HTMLElement).dataset.kind,
    );
    expect(kinds).toEqual(["start", "end", "length"]);
    expect(section.querySelector('[data-field="planned_duration"]')).toHaveTextContent("2 ש׳");
    expect(section.querySelector('[data-field="actual_duration"]')).toHaveTextContent(
      "3 ש׳ 30 דק׳",
    );
  });

  it("draws the delay and the overrun in the red the Activities tables draw them in", () => {
    const section = render(finished());

    expect(section.querySelectorAll(".top-table__flag")).toHaveLength(2);
    expect(section.querySelector('[data-field="delay"]')).toHaveTextContent("איחור");
    expect(section.querySelector('[data-field="delay"] .top-table__flag')).toHaveTextContent(
      "1 ש׳ 30 דק׳",
    );
    expect(section.querySelector('[data-field="exceeded"] .top-table__flag')).toHaveTextContent(
      "75%",
    );
  });

  it("is not drawn for an activity that has not finished", () => {
    renderWithProviders(
      <ExceptionsSection
        summary={finished({ u_state: -1, state_label: "בביצוע" })}
        timeZone="Asia/Jerusalem"
        showNames={false}
      />,
    );

    expect(screen.queryByRole("region", { name: HEADING })).not.toBeInTheDocument();
  });

  it("says where the instance holds no value, and flags nothing for a zero", () => {
    const section = render(
      finished({ delay_seconds: 0, percents_exceeded: null, actual_end: null }),
    );

    expect(section.querySelectorAll(".top-table__flag")).toHaveLength(0);
    expect(within(section).getAllByText("לא הוזן").length).toBeGreaterThanOrEqual(2);
    // A delay of zero is a word, not a flag.
    expect(section.querySelector('[data-field="delay"]')).toHaveTextContent("ללא איחור");
  });

  it("names the fields in ServiceNow when asked, and the one it makes itself apart", () => {
    const section = render(finished(), true);

    for (const name of [
      "start_date",
      "db_actual_start_date",
      "end_date",
      "db_actual_end_date",
      "db_duration",
      "db_actual_duration",
      "db_delay_duration",
      "db_actual_percents_exceeded",
    ]) {
      expect(within(section).getByText(name)).toBeInTheDocument();
    }
    // The start's difference is arithmetic on two dates: CloudVision's own, in violet.
    const own = within(section).getByText("db_actual_start_date - start_date");
    expect(own).toHaveClass("coord-tech--own");
  });

  it("names no field when not asked", () => {
    const section = render(finished(), false);

    expect(section.querySelector(".coord-tech")).toBeNull();
  });
});

describe("the line over the cards", () => {
  /** What used to head the section - a verdict chip beside a heading. The owner removed it. */
  const HEADER_PARTS = [
    ".coord-exceptions__header",
    ".coord-exceptions__heading",
    ".coord-exceptions__chip",
  ];

  const OUTCOMES = [
    // Ran past its plan, finished on time, and the instance holds no figures.
    {},
    { delay_seconds: 0, percents_exceeded: 0 },
    { delay_seconds: null, percents_exceeded: null },
  ];

  it("is one heading, first in the section, the same words whatever the outcome", () => {
    for (const overrides of OUTCOMES) {
      const section = render(finished(overrides));

      const headings = within(section).getAllByRole("heading", { level: 3 });
      expect(headings).toHaveLength(1);
      expect(headings[0]).toHaveTextContent(HEADING);
      expect(headings[0]).toHaveClass("coord-exceptions__title");
      // First, so it is the first thing a reader (and a screen reader) meets; the cards follow.
      expect(section.firstElementChild).toBe(headings[0]);
      expect(section.children[1]).toHaveClass("coord-exceptions__cards");
      cleanup();
    }
  });

  it("carries no verdict chip: the owner removed it and the line says it all", () => {
    for (const overrides of OUTCOMES) {
      const section = render(finished(overrides));

      for (const part of HEADER_PARTS) {
        expect(section.querySelector(part), part).toBeNull();
      }
      cleanup();
    }
  });

  it("names the region for a screen reader: the line is its label", () => {
    const section = render(finished());

    expect(section).toHaveAccessibleName(HEADING);
    expect(section.getAttribute("aria-labelledby")).toBe(
      section.querySelector(".coord-exceptions__title")?.id,
    );
  });

  it("has one ground for every outcome: nothing on it changes with the result", () => {
    for (const overrides of OUTCOMES) {
      const section = render(finished(overrides));

      expect(section.hasAttribute("data-state")).toBe(false);
      cleanup();
    }
  });

  it("says there is none, in the cards, when there is none", () => {
    const section = render(finished({ delay_seconds: 0, percents_exceeded: 0 }));

    expect(section.querySelector('[data-field="delay"]')).toHaveTextContent("ללא איחור");
    expect(section.querySelector('[data-field="exceeded"]')).toHaveTextContent("ללא חריגה");
    expect(section.querySelectorAll(".top-table__flag")).toHaveLength(0);
  });
});

describe("no picture of the two intervals", () => {
  /** What the section used to draw between its title and its cards; the owner asked for it gone. */
  const PICTURE_PARTS = [
    ".coord-exceptions__picture",
    ".coord-exceptions__lane",
    ".coord-exceptions__track",
    ".coord-exceptions__bar",
  ];

  it("draws no axis for an activity that ran past its plan", () => {
    const section = render(finished());

    for (const part of PICTURE_PARTS) {
      expect(section.querySelector(part), part).toBeNull();
    }
    // What the picture showed is still said, by the cards.
    expect(section.querySelectorAll(".coord-exceptions__card")).toHaveLength(3);
  });

  it("draws none for an activity that finished on time, or for dates the instance does not hold", () => {
    for (const overrides of [
      { actual_end: "2026-10-04T11:00:00Z", delay_seconds: 0, percents_exceeded: 0 },
      {
        planned_start: null,
        planned_end: null,
        actual_start: null,
        actual_end: null,
        planned_duration_seconds: null,
        actual_duration_seconds: null,
      },
      // A pair of dates that cannot be a stay: the cards show both dates as they are.
      { actual_start: "2026-10-05T10:00:00Z", actual_end: "2026-10-01T10:00:00Z" },
    ]) {
      const section = render(finished(overrides));

      for (const part of PICTURE_PARTS) {
        expect(section.querySelector(part), part).toBeNull();
      }
      expect(section.querySelector(".coord-exceptions__warn")).toBeNull();
      cleanup();
    }
  });
});

describe("the difference of the start", () => {
  const start = (section: HTMLElement) =>
    section.querySelector('[data-field="start_difference"]') as HTMLElement;

  it("is on time when the two dates are the same minute", () => {
    const section = render(finished());

    expect(start(section)).toHaveTextContent("בזמן");
  });

  it("says on time in green, and says nothing else in green", () => {
    const onTime = render(finished());
    expect(within(start(onTime)).getByText("בזמן")).toHaveClass("coord-exceptions__on-time");
    cleanup();

    // Late, early and "cannot be told" are plain words: only the good news is coloured.
    for (const overrides of [
      { actual_start: "2026-10-04T11:30:00Z" },
      { actual_start: "2026-10-04T09:45:00Z" },
      { actual_start: null },
    ]) {
      const section = render(finished(overrides));
      expect(section.querySelector(".coord-exceptions__on-time")).toBeNull();
      cleanup();
    }
  });

  it("says how late, and how early, in the words of a duration", () => {
    const late = render(finished({ actual_start: "2026-10-04T11:30:00Z" }));
    expect(start(late)).toHaveTextContent("באיחור של 1 ש׳ 30 דק׳");
    cleanup();

    const early = render(finished({ actual_start: "2026-10-04T09:45:00Z" }));
    expect(start(early)).toHaveTextContent("מוקדמת ב-15 דק׳");
  });

  it("cannot be told without both dates, and says so", () => {
    const section = render(finished({ actual_start: null }));

    expect(start(section)).toHaveTextContent("לא ניתן להשוות");
  });
});

describe("the overrun in words", () => {
  it("says how many times the plan the stay was, once it was at least double", () => {
    const section = render(finished({ percents_exceeded: 22338.4 }));

    expect(section.querySelector('[data-field="exceeded"]')).toHaveTextContent("22,338.4%");
    expect(section.querySelector(".coord-exceptions__note")).toHaveTextContent("פי 224 מהמתוכנן");
  });

  it("says nothing of the kind for a small overrun", () => {
    const section = render(finished({ percents_exceeded: 75 }));

    expect(section.querySelector(".coord-exceptions__note")).toBeNull();
  });
});
