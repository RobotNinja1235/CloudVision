import { describe, expect, it } from "vitest";

import {
  validateBoard,
  validateDuration,
  validateFalseUrgent,
  validateNature,
  validateRecordDetail,
  validateResource,
  validateStatusRecords,
} from "@/api/dashboardValidate";
import { MalformedResponseError } from "@/api/validate";

import {
  NATURE,
  PROBLEM_BOARD,
  TICKET_BOARD,
  duration,
  falseUrgent,
  manyRecords,
  resource,
  statusRecords,
  team,
} from "./dashboardKit";

/**
 * A response that cannot be rendered is rejected at the boundary and becomes one panel's error
 * state. It is never repaired: a missing average turned into zero, or a broken list into an empty
 * one, draws a confident, wrong dashboard.
 */

describe("a board", () => {
  it("accepts what the API sends", () => {
    expect(validateBoard(TICKET_BOARD).stages).toHaveLength(4);
    expect(validateBoard(PROBLEM_BOARD).stages).toHaveLength(2);
  });

  it("accepts a rail with nothing in it, and its shares are null", () => {
    const empty = {
      ...TICKET_BOARD,
      stages: TICKET_BOARD.stages.map((stage) => ({ ...stage, count: 0, share: null })),
      total: 0,
    };

    expect(validateBoard(empty).stages.every((stage) => stage.share === null)).toBe(true);
  });

  it.each([
    ["not an object", "board"],
    ["a count that is not a whole number", { ...TICKET_BOARD, unclassified_count: 1.5 }],
    ["a negative count", { ...TICKET_BOARD, unsupported_count: -1 }],
    ["stages that do not add up to the total", { ...TICKET_BOARD, total: 7 }],
    [
      "a share above one",
      {
        ...TICKET_BOARD,
        stages: TICKET_BOARD.stages.map((stage, index) =>
          index === 0 ? { ...stage, share: 1.2 } : stage,
        ),
      },
    ],
    [
      "a stage the pages do not have",
      {
        ...TICKET_BOARD,
        stages: TICKET_BOARD.stages.map((stage, index) =>
          index === 0 ? { ...stage, key: "on_hold" } : stage,
        ),
      },
    ],
    ["no stages", { ...TICKET_BOARD, stages: undefined }],
  ])("rejects %s", (_name, body) => {
    expect(() => validateBoard(body)).toThrow(MalformedResponseError);
  });
});

describe("a duration panel", () => {
  it("accepts what the API sends, with or without an impact", () => {
    const parsed = validateDuration(duration());

    expect(parsed.records[0]?.impact_label).toBe("High");
    expect(parsed.records[1]?.impact).toBeNull();
    expect(parsed.records[1]?.ended_at).toBeNull();
  });

  it("accepts a record from a page that has no impact at all", () => {
    const body = duration();
    const bare = {
      ...body,
      impacts: undefined,
      records: body.records.map((record) => {
        const rest = { ...(record as Record<string, unknown>) };
        delete rest.impact;
        delete rest.impact_label;
        return rest;
      }),
    };

    expect(validateDuration(bare).records[0]?.impact).toBeNull();
  });

  it.each([
    [
      "a negative duration",
      { ...duration(), records: [{ ...(duration().records[0] as object), duration_seconds: -1 }] },
    ],
    [
      "a non-numeric average",
      { ...duration(), teams: [{ ...(duration().teams[0] as object), average_seconds: "7" }] },
    ],
    [
      "more measured than there are in the population",
      duration({ measured_count: 9, population_count: 4 }),
    ],
    [
      "a team with no mapping state",
      { ...duration(), teams: [{ team_id: "x", team_name: "x", average_seconds: 1, count: 1 }] },
    ],
    ["records that are not a list", { ...duration(), records: {} }],
  ])("rejects %s", (_name, body) => {
    expect(() => validateDuration(body)).toThrow(MalformedResponseError);
  });
});

describe("a resource panel", () => {
  it("accepts what the API sends", () => {
    const parsed = validateResource(resource("memory", "GB"));

    expect(parsed.unit).toBe("GB");
    // The cards are about the closed requests only, and say how much they asked for in all.
    expect(parsed.status_key).toBe("closed");
    expect(parsed.total_quantity).toBe(25);
    expect(parsed.requests.map((request) => request.status_key)).toEqual(["closed", "closed"]);
    expect(parsed.requests[1]?.status_value).toBe("3");
    expect(parsed.projects[1]?.project).toBeNull();
  });

  it("takes a response that says nothing of the stage or the total as the closed requests', total unknown", () => {
    const body = resource("memory", "GB") as Record<string, unknown>;
    delete body.status_key;
    delete body.total_quantity;

    const parsed = validateResource(body);

    expect(parsed.status_key).toBe("closed");
    expect(parsed.total_quantity).toBeNull();
  });

  it("rejects a total that is not a quantity", () => {
    expect(() => validateResource({ ...resource("memory", "GB"), total_quantity: "lots" })).toThrow(
      MalformedResponseError,
    );
  });

  it.each([
    ["a resource there is not", { ...resource("memory", "GB"), resource: "gpu" }],
    ["a unit there is not", { ...resource("memory", "GB"), unit: "MB" }],
    ["the retired processor-count unit", { ...resource("cpu", "GB"), unit: "vCPU" }],
    [
      "a negative quantity",
      {
        ...resource("cpu", "GB"),
        requests: [{ ...(resource("cpu", "GB").requests[0] as object), quantity: -4 }],
      },
    ],
    ["more requests asked than there were", resource("cpu", "GB", { measured_count: 50 })],
  ])("rejects %s", (_name, body) => {
    expect(() => validateResource(body)).toThrow(MalformedResponseError);
  });
});

describe("the nature panel", () => {
  it("accepts what the API sends", () => {
    expect(validateNature(NATURE).teams).toHaveLength(2);
  });

  it.each([
    [
      "a team whose total is not the sum of its natures",
      {
        ...NATURE,
        teams: [{ ...(NATURE.teams[0] as object), total: 9 }],
      },
    ],
    [
      "a nature with no count",
      {
        ...NATURE,
        natures: [{ key: "infrastructure", label: "כשל תשתית" }],
      },
    ],
    ["a negative classified count", { ...NATURE, classified_count: -1 }],
  ])("rejects %s", (_name, body) => {
    expect(() => validateNature(body)).toThrow(MalformedResponseError);
  });
});

describe("a page of the records behind a status", () => {
  it("accepts what the API sends", () => {
    const parsed = validateStatusRecords(statusRecords({ total: 25, records: manyRecords(10) }));

    expect(parsed.records).toHaveLength(10);
    expect(parsed.total).toBe(25);
    expect(parsed.date_kind).toBe("opened");
  });

  it("accepts the three kinds of date and a card that said it is unavailable", () => {
    for (const kind of ["opened", "created", "planned_start"]) {
      expect(validateStatusRecords(statusRecords({ date_kind: kind })).date_kind).toBe(kind);
    }
    const unavailable = validateStatusRecords(
      statusRecords({ total: 0, records: [], status: "unavailable", reason: "sla_data_not_read" }),
    );
    expect(unavailable.reason).toBe("sla_data_not_read");
  });

  it.each([
    [
      "more records than the page holds",
      statusRecords({ total: 30, limit: 5, records: manyRecords(6) }),
    ],
    [
      "a page that runs past the total",
      statusRecords({ total: 3, offset: 2, records: manyRecords(3) }),
    ],
    ["a negative offset", statusRecords({ offset: -10 })],
    ["a date kind there is not", statusRecords({ date_kind: "closed" })],
    ["records that are not a list", { ...statusRecords(), records: {} }],
    [
      "a record with no identity",
      statusRecords({ records: [{ ...manyRecords(1)[0], sys_id: null }] }),
    ],
  ])("rejects %s", (_name, body) => {
    expect(() => validateStatusRecords(body)).toThrow(MalformedResponseError);
  });
});

describe("the False Urgent card", () => {
  it("accepts what the API sends", () => {
    const parsed = validateFalseUrgent(falseUrgent());

    expect(parsed.teams).toHaveLength(2);
    expect(parsed.status).toBe("available");
  });

  it("accepts a figure that is partial, and one that is unavailable with its reason", () => {
    expect(validateFalseUrgent(falseUrgent({ status: "partial", checked_count: 3 })).status).toBe(
      "partial",
    );
    const unavailable = validateFalseUrgent(
      falseUrgent({
        status: "unavailable",
        reason: "sla_definition_not_found",
        teams: [],
        total: 0,
      }),
    );
    expect(unavailable.reason).toBe("sla_definition_not_found");
  });

  it.each([
    ["a state there is not", falseUrgent({ status: "maybe" })],
    ["a total that is not the sum of the teams", falseUrgent({ total: 99 })],
    ["more tickets read than there were", falseUrgent({ checked_count: 50, population_count: 20 })],
    [
      "a team with a negative count",
      falseUrgent({ teams: [{ ...(falseUrgent().teams[0] as object), count: -1 }], total: -1 }),
    ],
  ])("rejects %s", (_name, body) => {
    expect(() => validateFalseUrgent(body)).toThrow(MalformedResponseError);
  });
});

describe("one record in full", () => {
  const detail = (overrides: Record<string, unknown> = {}) => ({
    ...team("Network"),
    kind: "request",
    sys_id: "q1",
    number: "RITM0010081",
    short_description: "בקשה",
    description: null,
    status_key: null,
    status_label: null,
    status_value: null,
    impact: null,
    impact_label: null,
    urgent: null,
    service: null,
    project: null,
    project_id: null,
    opened_at: null,
    resolved_at: null,
    closed_at: null,
    first_response_at: null,
    first_response_minutes: null,
    resources: [
      { key: "cpu", unit: "GB", value: 0 },
      { key: "memory", unit: "GB", value: null },
    ],
    created_at: null,
    updated_at: null,
    ...overrides,
  });

  it("keeps zero, not-asked-for and unknown apart", () => {
    const record = validateRecordDetail(detail());

    expect(record.resources.map((resource) => resource.value)).toEqual([0, null]);
    expect(record.urgent).toBeNull();
    expect(validateRecordDetail(detail({ urgent: false })).urgent).toBe(false);
  });

  it("rejects an urgent answer that is not true, false or null", () => {
    expect(() => validateRecordDetail(detail({ urgent: "false" }))).toThrow(MalformedResponseError);
  });

  it("rejects a kind it does not know and a negative first-response time", () => {
    expect(() => validateRecordDetail(detail({ kind: "change" }))).toThrow(MalformedResponseError);
    expect(() => validateRecordDetail(detail({ first_response_minutes: -1 }))).toThrow(
      MalformedResponseError,
    );
  });

  it("rejects a resource in a unit it does not know", () => {
    expect(() =>
      validateRecordDetail(detail({ resources: [{ key: "cpu", unit: "MB", value: 1 }] })),
    ).toThrow(MalformedResponseError);
  });
});

describe("the records behind a bar", () => {
  it("accepts what a bar measured, and a completed-activities date", () => {
    const page = validateStatusRecords(
      statusRecords({
        date_kind: "completed",
        records: [
          {
            ...team("Network"),
            sys_id: "s1",
            number: "CHG1",
            short_description: "x",
            impact: null,
            impact_label: null,
            date: null,
            duration_seconds: 3600,
            quantity: 12.5,
            unit: "percent",
            nature_label: "תחזוקה",
          },
        ],
      }),
    );

    expect(page.date_kind).toBe("completed");
    expect(page.records[0]?.duration_seconds).toBe(3600);
    expect(page.records[0]?.unit).toBe("percent");
  });

  it("rejects a negative measure", () => {
    expect(() =>
      validateStatusRecords(
        statusRecords({
          records: [
            {
              ...team("Network"),
              sys_id: "s1",
              number: "x",
              short_description: "x",
              impact: null,
              impact_label: null,
              date: null,
              duration_seconds: -5,
            },
          ],
        }),
      ),
    ).toThrow(MalformedResponseError);
  });
});

describe("the registry's parts of a record", () => {
  const body = (overrides: Record<string, unknown> = {}) => ({
    ...team("Network"),
    kind: "incident",
    sys_id: "r1",
    number: "INC1",
    short_description: "x",
    description: null,
    status_key: null,
    status_label: null,
    status_value: null,
    impact: null,
    impact_label: null,
    urgent: null,
    service: null,
    project: null,
    project_id: null,
    opened_at: null,
    resolved_at: null,
    closed_at: null,
    first_response_at: null,
    first_response_minutes: null,
    resources: [],
    created_at: null,
    updated_at: null,
    ...overrides,
  });

  const field = (overrides: Record<string, unknown> = {}) => ({
    key: "environment",
    label: "סביבה",
    group: "status",
    group_label: "מצב",
    order: 70,
    evidence: "PHOTO_OBSERVED",
    value: { kind: "choice", text: "Production", raw: "2", items: [] },
    ...overrides,
  });

  it("accepts the fields, the variables and the unbound ones the API sends", () => {
    const record = validateRecordDetail(
      body({
        fields: [field()],
        variables: [
          { name: "cpu", label: "CPU", order: 100, value: { kind: "text", text: "8", items: [] } },
          { name: "x", label: "x", order: null, value: { kind: "reference", text: null } },
        ],
        unbound: [{ key: "body_what_happened", label: "מה קרה?", binding: "" }],
      }),
    );

    expect(record.fields[0]?.value.text).toBe("Production");
    expect(record.variables.map((item) => item.order)).toEqual([100, null]);
    expect(record.variables[1]?.value.items).toEqual([]);
    expect(record.unbound[0]?.label).toBe("מה קרה?");
  });

  it("treats an answer without them as having none, which is not an error", () => {
    const record = validateRecordDetail(body());

    expect([record.fields, record.variables, record.unbound]).toEqual([[], [], []]);
  });

  it.each([
    ["a value kind it does not know", { value: { kind: "html", text: "x", items: [] } }],
    ["an order that is not a number", { order: "70" }],
    ["a value that is not an object", { value: "Production" }],
  ])("rejects a field with %s", (_name, override) => {
    expect(() => validateRecordDetail(body({ fields: [field(override)] }))).toThrow(
      MalformedResponseError,
    );
  });

  it("rejects a variable whose order is not a number or null", () => {
    expect(() =>
      validateRecordDetail(
        body({
          variables: [
            {
              name: "cpu",
              label: "CPU",
              order: "1",
              value: { kind: "text", text: "8", items: [] },
            },
          ],
        }),
      ),
    ).toThrow(MalformedResponseError);
  });
});

describe("the False Urgent card's environment counts", () => {
  it("accepts them", () => {
    const parsed = validateFalseUrgent({
      ...falseUrgent(),
      environment_unknown_count: 3,
      production_excluded_count: 2,
    });

    expect([parsed.environment_unknown_count, parsed.production_excluded_count]).toEqual([3, 2]);
  });

  it("reads an older answer without them as nothing counted apart", () => {
    const parsed = validateFalseUrgent(falseUrgent());

    expect([parsed.environment_unknown_count, parsed.production_excluded_count]).toEqual([0, 0]);
  });

  it("rejects a count that is not a whole number", () => {
    expect(() => validateFalseUrgent({ ...falseUrgent(), environment_unknown_count: -1 })).toThrow(
      MalformedResponseError,
    );
  });
});
