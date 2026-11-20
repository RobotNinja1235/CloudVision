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

import { FILE_VERSION, SYS, file, recordPayload, section, without } from "./coordinationFixtures";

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
      "short_description",
      "description",
      "u_state",
      "u_type",
      "start_date",
      "u_duration",
      "end_date",
      // The three added on 2026-11-04 follow the ten, in the order the server sends them.
      "u_operational_impact_selectbox",
      "u_affected_sites",
      "u_merhav",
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
          content_state: "available",
          update_state: null,
          version: FILE_VERSION,
          source_updated_at: "2026-09-02T08:15:00+00:00",
          stored_updated_at: "2026-09-02T08:15:00+00:00",
          stored_published_at: "2026-09-02T08:25:00+00:00",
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

  it("keeps what is stored of a file apart from what the source last reported", () => {
    const record = parseRecord(
      withFiles([
        file(SYS(2), "plan.pdf", {
          content_state: "outdated",
          update_state: "failed",
          source_updated_at: "2026-09-05T09:30:00+00:00",
          stored_updated_at: "2026-09-02T08:15:00+00:00",
        }),
        file(SYS(3), "new.bin", {
          content_state: "pending",
          version: null,
          stored_updated_at: null,
          stored_published_at: null,
        }),
      ]),
    );

    const [outdated, pending] = record.attachments.groups[0]?.files ?? [];
    expect(outdated).toMatchObject({ content_state: "outdated", update_state: "failed" });
    expect(outdated?.source_updated_at).not.toBe(outdated?.stored_updated_at);
    expect(pending).toMatchObject({
      content_state: "pending",
      version: null,
      stored_updated_at: null,
    });
  });

  it.each(["available", "outdated", "pending", "failed", "too_large"])(
    "knows a file whose bytes are %s",
    (state) => {
      const record = parseRecord(withFiles([file(SYS(2), "a.txt", { content_state: state })]));

      expect(record.attachments.groups[0]?.files[0]?.content_state).toBe(state);
    },
  );

  it("takes a file with no local-state fields from an older server as unreadable, not as stored", () => {
    // The fields are the server's statement of what can be opened; guessing them would draw
    // a link to bytes that may not be there.
    expect(() =>
      parseRecord(withFiles([{ ...file(SYS(2), "a.txt"), content_state: undefined }])),
    ).toThrow(/content_state/);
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
    [
      "a file state it does not know",
      withFiles([file(SYS(2), "a.txt", { content_state: "mystery" })]),
    ],
    [
      "an update state it does not know",
      withFiles([file(SYS(2), "a.txt", { content_state: "outdated", update_state: "mystery" })]),
    ],
    [
      "a stored-version time that is not a time",
      withFiles([file(SYS(2), "a.txt", { stored_updated_at: "yesterday" })]),
    ],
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

describe("a record read from CloudVision's own copy", () => {
  const freshness = {
    source: "db",
    state: "fresh",
    published_at: "2026-10-06T11:50:00+00:00",
    mirror_checked_at: "2026-10-06T11:55:00+00:00",
    children_checked_at: "2026-10-06T11:55:00+00:00",
    reconciled_at: null,
    stale_after_minutes: 15,
    last_error: null,
    failed_streams: [],
    waiting: false,
    refresh_failed: false,
    removal_pending: false,
  };

  it("keeps the three moments apart, and has none when the server sent none", () => {
    expect(parseRecord(base()).freshness).toBeNull();
    expect(parseRecord({ ...base(), freshness }).freshness).toEqual(freshness);
  });

  it("knows that a removal is waiting for confirmation, and takes its absence as none", () => {
    const waiting = parseRecord({ ...base(), freshness: { ...freshness, removal_pending: true } });
    const absent = parseRecord({
      ...base(),
      freshness: { ...freshness, removal_pending: undefined },
    });

    expect(waiting.freshness?.removal_pending).toBe(true);
    expect(absent.freshness?.removal_pending).toBe(false);
  });

  it("refuses a freshness that is not one of the three states", () => {
    expect(() => parseRecord({ ...base(), freshness: { ...freshness, state: "recent" } })).toThrow(
      CoordinationResponseError,
    );
  });

  it("accepts a section nobody has synchronised yet, and one whose mapping is on hold", () => {
    const record = parseRecord(
      withSections([
        section("participants", "not_synced"),
        section("execution", "changed", [], { reason: "mapping_changed" }),
      ]),
    );

    expect(record.sections.map((entry) => entry.state)).toEqual(["not_synced", "changed"]);
  });

  it("accepts files that have not been synchronised yet", () => {
    const record = parseRecord({ ...base(), attachments: { state: "not_synced", groups: [] } });

    expect(record.attachments.state).toBe("not_synced");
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

  it("puts the stored version in the address, so a replaced file has a new one", () => {
    const first = attachmentUrl(SYS(2), { version: "1790000000-aaaaaaaaaaaa" });
    const replaced = attachmentUrl(SYS(2), { version: "1790009999-bbbbbbbbbbbb" });

    expect(first).toMatch(/\/file\?v=1790000000-aaaaaaaaaaaa$/);
    expect(replaced).not.toBe(first);
    // Asking for a picture in place keeps both: what is shown, and which version of it.
    expect(attachmentUrl(SYS(2), { inline: true, version: FILE_VERSION })).toMatch(
      new RegExp(`/file\\?inline=true&v=${FILE_VERSION}$`),
    );
  });

  it("adds no version when none is stored, rather than an empty one", () => {
    expect(attachmentUrl(SYS(2), { version: null })).toMatch(/\/file$/);
    expect(attachmentUrl(SYS(2), { version: "" })).toMatch(/\/file$/);
  });

  it("never points at ServiceNow", () => {
    expect(attachmentUrl(SYS(2), { inline: true, version: FILE_VERSION })).not.toMatch(
      /service-?now|\/api\/now\//i,
    );
  });

  it("keeps an identity from changing the path", () => {
    const url = attachmentUrl("../../etc/passwd");

    expect(url).not.toContain("../");
    expect(url).toContain("%2F");
  });
});
