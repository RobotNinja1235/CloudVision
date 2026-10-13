/**
 * The small rules behind a record: how a file's size is written, which fields the
 * mirror can stand in for, how the fields are arranged, and how the first rows of a
 * section and the rows loaded after them become one list.
 */

import { describe, expect, it } from "vitest";

import { parseRecord } from "@/api/coordination";
import {
  FIELD_LABELS,
  fieldsFromSummary,
  fieldMap,
  stateTone,
} from "@/features/coordination/fieldLayout";
import { mergeRows } from "@/features/coordination/relatedRows";
import { formatBytes } from "@/features/coordination/text";
import type { RelatedRow, RelatedSection } from "@/types/coordination";

import { SYS, recordPayload } from "./coordinationFixtures";

const RECORD = () => parseRecord(recordPayload(SYS(1), "Upgrade"));

describe("a file's size", () => {
  it.each([
    [0, "0 B"],
    [1023, "1023 B"],
    [1024, "1 KB"],
    [1536, "1.5 KB"],
    [10_240, "10 KB"],
    [1_048_576, "1 MB"],
    [26_214_400, "25 MB"],
    [3 * 1024 ** 3, "3 GB"],
    [5 * 1024 ** 4, "5120 GB"],
  ])("%i bytes is %s", (bytes, written) => {
    expect(formatBytes(bytes)).toBe(written);
  });
});

describe("the labels the record falls back on", () => {
  it("are exactly the ten fields the record reads, in form order", () => {
    expect(Object.keys(FIELD_LABELS)).toEqual([
      "number",
      "assignment_group",
      "business_service",
      "short_description",
      "description",
      "u_state",
      "u_type",
      "start_date",
      "u_duration",
      "end_date",
    ]);
  });
});

describe("the mirror standing in for the form", () => {
  const fields = () => fieldsFromSummary(RECORD().summary);

  it("holds the nine fields the mirror keeps, in form order", () => {
    expect(fields().map((field) => field.name)).toEqual([
      "number",
      "assignment_group",
      "business_service",
      "short_description",
      "u_state",
      "u_type",
      "start_date",
      "u_duration",
      "end_date",
    ]);
  });

  it("does not invent the configuration item or the description", () => {
    const names = fields().map((field) => field.name);

    expect(names).not.toContain("cmdb_ci");
    expect(names).not.toContain("description");
  });

  it("uses the labels the form carries", () => {
    for (const field of fields()) {
      expect(field.label).toBe(FIELD_LABELS[field.name]);
    }
  });

  it("carries the state's number and its words, as the live form does", () => {
    const state = fields().find((field) => field.name === "u_state");

    expect(state).toMatchObject({ value: "-3", display: "ממתין לביצוע", kind: "choice" });
  });

  it("carries instants and a duration in the shape the page formats", () => {
    const byName = Object.fromEntries(fields().map((field) => [field.name, field]));

    expect(byName.start_date).toMatchObject({
      kind: "datetime",
      value: "2026-09-10T06:00:00+00:00",
    });
    expect(byName.u_duration).toMatchObject({ kind: "duration", value: "21600" });
  });

  it("has nothing for what the mirror does not know, rather than a placeholder", () => {
    const summary = {
      ...RECORD().summary,
      u_state: null,
      state_label: null,
      planned_duration_seconds: null,
    };

    const byName = Object.fromEntries(
      fieldsFromSummary(summary).map((field) => [field.name, field]),
    );

    expect(byName.u_state).toMatchObject({ value: null, display: null });
    expect(byName.u_duration).toMatchObject({ value: null, display: null });
  });
});

describe("the fields by name", () => {
  it("finds each field by its ServiceNow name, so a layout places it by what it is", () => {
    const all = RECORD().form.fields;
    const byName = fieldMap(all);

    expect(byName.size).toBe(all.length);
    expect(byName.get("start_date")?.name).toBe("start_date");
    expect(byName.get("u_duration")?.kind).toBe("duration");
  });

  it("has no configuration item: the record does not read it", () => {
    expect(fieldMap(RECORD().form.fields).has("cmdb_ci")).toBe(false);
  });

  it("answers nothing for a field the form did not carry", () => {
    expect(fieldMap([]).get("end_date")).toBeUndefined();
  });
});

describe("an activity's state, by colour", () => {
  it.each([
    [-5, "open"],
    [-3, "scheduled"],
    [-2, "waiting"],
    [-1, "active"],
    [3, "done"],
    [4, "cancelled"],
    [null, "unknown"],
    [99, "unknown"],
  ])("%s is %s", (state, tone) => {
    expect(stateTone(state)).toBe(tone);
  });
});

describe("the first rows of a section and the rows loaded after them", () => {
  const rows = (...ids: string[]): RelatedRow[] => ids.map((id) => ({ sys_id: id, cells: [] }));
  const page = (...ids: string[]) => ({ rows: rows(...ids) }) as unknown as RelatedSection;

  it("are one list, the first rows first", () => {
    expect(mergeRows(rows("a", "b"), [page("c", "d"), page("e")]).map((row) => row.sys_id)).toEqual(
      ["a", "b", "c", "d", "e"],
    );
  });

  it("show a row once, in the place it first appeared", () => {
    expect(
      mergeRows(rows("a", "b"), [page("b", "c"), page("a", "d")]).map((row) => row.sys_id),
    ).toEqual(["a", "b", "c", "d"]);
  });

  it("are the first rows alone when nothing was loaded after them", () => {
    expect(mergeRows(rows("a"), [])).toEqual(rows("a"));
  });

  it("are empty when there is nothing at all", () => {
    expect(mergeRows([], [])).toEqual([]);
  });
});
