import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { bidiDir } from "@/components/bidi";
import { BidiText } from "@/components/BidiText";
import { RecordsDialog } from "@/features/dashboards/RecordsDialog";
import type { StatusRecord } from "@/types/dashboards";

import { renderWithProviders } from "./testUtils";

/**
 * Free text is written the way its script reads: Hebrew - or Hebrew with English names in it -
 * right to left, English from its first character, a number or a dash in the page's direction.
 */

describe("the direction of a text", () => {
  it.each([
    // The owner's own example: it starts in English and is a Hebrew sentence.
    ["Volume אינו מתחבר ל-Virtual Machine - פרויקט Nova", "rtl"],
    ["אינו מתחבר", "rtl"],
    ["פרויקט Nova", "rtl"],
    ["CV-DEMO Project Analytics", "ltr"],
    ["[CV-DEMO] Production object requests time out", "ltr"],
    ["Storage", "ltr"],
    ["INC0010177", "ltr"],
  ])("%s is written %s", (text, direction) => {
    expect(bidiDir(text)).toBe(direction);
  });

  it.each(["", "—", "123", "2026-10-22", null, undefined])(
    "%s has no direction of its own: it takes the page's",
    (text) => {
      expect(bidiDir(text)).toBeUndefined();
    },
  );

  it("is drawn on the element, and only for a string", () => {
    renderWithProviders(
      <>
        <BidiText>Volume אינו מתחבר</BidiText>
        <BidiText>English name</BidiText>
        <BidiText>{42}</BidiText>
      </>,
    );

    expect(screen.getByText("Volume אינו מתחבר")).toHaveAttribute("dir", "rtl");
    expect(screen.getByText("English name")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("42")).not.toHaveAttribute("dir");
  });
});

function record(overrides: Partial<StatusRecord> = {}): StatusRecord {
  return {
    team_id: "t1",
    team_name: "CV-DEMO Containers",
    mapping_status: "mapped",
    sys_id: "r1",
    number: "INC0000001",
    short_description: "Volume אינו מתחבר ל-Virtual Machine - פרויקט Nova",
    impact: null,
    impact_label: null,
    date: "2026-10-04T10:00:00Z",
    service: "Kafka",
    project: "CV-DEMO Project Analytics",
    project_id: "p1",
    state_key: "in_progress",
    state_label: "בטיפול",
    ...overrides,
  };
}

function list(records: StatusRecord[]) {
  const data = {
    total: records.length,
    offset: 0,
    limit: 10,
    date_kind: "opened",
    records,
    status: null,
  };
  return {
    data,
    isPending: false,
    isError: false,
    isFetching: false,
    refetch: vi.fn(),
  } as never;
}

describe("a list's cells", () => {
  it("write each text the way its script reads, so an English name is never cut at its start", () => {
    renderWithProviders(
      <RecordsDialog
        title="x"
        query={list([record()])}
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        recordUrl={() => null}
        timezone="Asia/Jerusalem"
        columns={["number", "name", "team", "service", "project"]}
      />,
    );

    expect(screen.getByText("Volume אינו מתחבר ל-Virtual Machine - פרויקט Nova")).toHaveAttribute(
      "dir",
      "rtl",
    );
    expect(screen.getByText("CV-DEMO Containers")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("CV-DEMO Project Analytics")).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("Kafka")).toHaveAttribute("dir", "ltr");
  });
});

describe("the close button of a list", () => {
  it("is the first thing in the header, so it is the rightmost on a page that reads right to left", () => {
    renderWithProviders(
      <RecordsDialog
        title="כל הטיקטים"
        query={list([record()])}
        offset={0}
        onOffset={vi.fn()}
        onClose={vi.fn()}
        recordUrl={() => null}
        timezone="Asia/Jerusalem"
      />,
    );

    const header = document.querySelector(".ops-records__header") as HTMLElement;
    expect(header.firstElementChild).toBe(screen.getByRole("button", { name: "סגירה" }));
  });
});
