/**
 * What the page accepts as an activity's record, and where it reads a file from.
 *
 * A record is one answer carrying pieces that each have their own state - the form
 * fields, the files, six related tables - so the parser's job is to refuse a body
 * that is not whole rather than let a half-described piece be drawn as if it were
 * true. What it must tolerate is only what the server is allowed to leave out.
 */

import { describe, expect, it } from "vitest";

import {
  CoordinationResponseError,
  attachmentUrl,
  parseRecord,
  parseRecords,
  parseRelated,
} from "@/api/coordination";

import { SYS, file, recordPayload, section, without } from "./coordinationFixtures";

const base = () => recordPayload(SYS(1), "Upgrade");
const withForm = (form: Record<string, unknown>) => ({
  ...base(),
  form: { ...(base().form as object), ...form },
});
const withFiles = (files: unknown[]) => ({
  ...base(),
  attachments: { state: "loaded", groups: [{ field: null, label: "קבצים מצורפים", files }] },
});
const withSections = (list: unknown[]) => ({ ...base(), sections: list });

describe("a record", () => {
  it("is taken whole: summary, fields, files, and every section", () => {
    const record = parseRecord(
      recordPayload(SYS(1), "Upgrade", {
        attachments: {
          state: "loaded",
          groups: [
            {
              field: "u_previous_a",
              label: "תחקירים קודמים",
              files: [file(SYS(2), "perfect.txt")],
            },
          ],
        },
      }),
    );

    expect(record.summary).toMatchObject({ sys_id: SYS(1), title: "Upgrade", u_state: -3 });
    expect(record.form.state).toBe("loaded");
    expect(record.form.fields.map((field) => field.name)).toEqual([
      "number",
      "assignment_group",
      "business_service",
      "cmdb_ci",
      "short_description",
      "description",
      "u_state",
      "u_type",
      "start_date",
      "u_duration",
      "end_date",
    ]);
    expect(record.attachments.groups[0]).toEqual({
      field: "u_previous_a",
      label: "תחקירים קודמים",
      files: [
        {
          sys_id: SYS(2),
          file_name: "perfect.txt",
          content_type: "text/plain",
          size_bytes: 1536,
          created_at: "2026-09-02T08:15:00+00:00",
          created_by: "harel",
          is_image: false,
        },
      ],
    });
    expect(record.sections.map((entry) => [entry.key, entry.state])).toEqual([
      ["participants", "unavailable"],
      ["preparations", "error"],
      ["execution", "loaded"],
      ["rollback", "loaded"],
      ["rollback_total", "unavailable"],
      ["risk", "forbidden"],
    ]);
  });

  it("keeps each field's technical name beside its label and value", () => {
    const [first] = parseRecord(base()).form.fields;

    expect(first).toEqual({
      name: "number",
      label: "Number",
      kind: "text",
      value: "CHG0030061",
      display: "CHG0030061",
    });
  });

  it("keeps a section's rows, its total, and whether more exist", () => {
    const record = parseRecord(
      withSections([section("execution", "loaded", [], { total: 120, has_more: true })]),
    );

    expect(record.sections[0]).toMatchObject({ total: 120, has_more: true, rows: [] });
  });

  it("takes an unknown total as unknown, not as zero", () => {
    const record = parseRecord(
      withSections([section("execution", "loaded", [], { total: null, has_more: true })]),
    );

    expect(record.sections[0]?.total).toBeNull();
  });

  it("takes a form whose schedule flag is absent as unchanged", () => {
    const form = without(base().form as Record<string, unknown>, "schedule_changed");

    expect(parseRecord({ ...base(), form }).form.schedule_changed).toBe(false);
  });

  it("has files added to the record in a group of no column", () => {
    const record = parseRecord(withFiles([file(SYS(2), "a.txt")]));

    expect(record.attachments.groups[0]?.field).toBeNull();
  });

  it("takes a picture's flag from the server, never from the file's name", () => {
    const record = parseRecord(
      withFiles([
        file(SYS(2), "photo.png", { is_image: false }),
        file(SYS(3), "x", { is_image: true }),
      ]),
    );

    expect(record.attachments.groups[0]?.files.map((entry) => entry.is_image)).toEqual([
      false,
      true,
    ]);
  });

  it("ignores what it does not know about, so a newer server does not break it", () => {
    const record = parseRecord({ ...base(), something_new: { a: 1 } });

    expect(record.summary.sys_id).toBe(SYS(1));
  });

  it.each([
    ["a body that is not an object", "record"],
    ["a null body", null],
    ["no summary", { ...base(), summary: undefined }],
    ["no sections", { ...base(), sections: undefined }],
    ["no attachments", { ...base(), attachments: undefined }],
    ["a form state it does not know", withForm({ state: "mystery" })],
    ["form fields that are not a list", withForm({ fields: "x" })],
    [
      "a form field without a label",
      withForm({ fields: [{ name: "a", kind: "text", value: null, display: null }] }),
    ],
    ["a form time that is not a time", withForm({ fetched_at: "soon" })],
    [
      "an attachments state it does not know",
      { ...base(), attachments: { state: "x", groups: [] } },
    ],
    [
      "attachment groups that are not a list",
      { ...base(), attachments: { state: "loaded", groups: {} } },
    ],
    [
      "a file without the picture flag",
      withFiles([{ ...file(SYS(2), "a.txt"), is_image: undefined }]),
    ],
    ["a file time that is not a time", withFiles([file(SYS(2), "a.txt", { created_at: "later" })])],
    ["a file size that is not a number", withFiles([file(SYS(2), "a.txt", { size_bytes: "big" })])],
    ["a file without a name", withFiles([file(SYS(2), "a.txt", { file_name: undefined })])],
    [
      "a section layout it does not know",
      withSections([section("execution", "loaded", [], { layout: "huge" })]),
    ],
    [
      "a section state it does not know",
      withSections([section("execution", "loaded", [], { state: "mystery" })]),
    ],
    [
      "a section that does not say whether more exist",
      withSections([section("execution", "loaded", [], { has_more: undefined })]),
    ],
    [
      "a column without a name",
      withSections([
        section("execution", "loaded", [], { columns: [{ label: "x", kind: "text" }] }),
      ]),
    ],
    ["a row without cells", withSections([section("execution", "loaded", [{ sys_id: "r" }])])],
    [
      "a total that is not a number",
      withSections([section("execution", "loaded", [], { total: "many" })]),
    ],
  ])("refuses %s, rather than drawing half a record", (_label, body) => {
    expect(() => parseRecord(body)).toThrow(CoordinationResponseError);
  });
});

describe("several records", () => {
  it("are each parsed, in the order the server gave them", () => {
    const answer = parseRecords({
      records: [base(), recordPayload(SYS(2), "Second")],
      unknown: [SYS(3)],
    });

    expect(answer.records.map((entry) => entry.summary.sys_id)).toEqual([SYS(1), SYS(2)]);
    expect(answer.unknown).toEqual([SYS(3)]);
  });

  it("have no unknown identities when the server does not say", () => {
    expect(parseRecords({ records: [] }).unknown).toEqual([]);
  });

  it("keep only the identities among the unknown", () => {
    expect(parseRecords({ records: [], unknown: [SYS(3), 4, null] }).unknown).toEqual([SYS(3)]);
  });

  it.each([
    ["an answer that is not an object", "x"],
    ["an answer without records", {}],
    ["records that are not a list", { records: {} }],
    ["one record that is not whole", { records: [base(), { summary: {} }] }],
  ])("refuse %s", (_label, body) => {
    expect(() => parseRecords(body)).toThrow(CoordinationResponseError);
  });
});

describe("a page of one section's own rows", () => {
  const page = (extra: Record<string, unknown> = {}) => ({
    key: "execution",
    table: "u_perform_change",
    state: "loaded",
    reason: null,
    parent_field: "u_change",
    relationship_source: "form_related_list",
    columns: [{ name: "u_order", label: "Order", kind: "number" }],
    rows: [],
    total: 120,
    offset: 50,
    limit: 50,
    ...extra,
  });

  it("is parsed with its offset, which says where it starts", () => {
    expect(parseRelated(page())).toMatchObject({ key: "execution", total: 120, offset: 50 });
  });

  it.each([
    ["a state it does not know", page({ state: "mystery" })],
    ["rows that are not a list", page({ rows: {} })],
    ["a column without a label", page({ columns: [{ name: "a", kind: "text" }] })],
  ])("refuses %s", (_label, body) => {
    expect(() => parseRelated(body)).toThrow(CoordinationResponseError);
  });
});

describe("where a file is read from", () => {
  it("is this server's file route, by identity", () => {
    expect(attachmentUrl(SYS(2))).toMatch(
      new RegExp(`/activity-coordination/attachments/${SYS(2)}/file$`),
    );
  });

  it("asks for a picture in place only when told to", () => {
    expect(attachmentUrl(SYS(2), { inline: true })).toMatch(
      new RegExp(`/activity-coordination/attachments/${SYS(2)}/file\\?inline=true$`),
    );
    expect(attachmentUrl(SYS(2), { inline: false })).not.toContain("inline");
  });

  it("keeps an identity from changing the path", () => {
    const url = attachmentUrl("../../etc/passwd");

    expect(url).not.toContain("../");
    expect(url).toContain("%2F");
  });
});
