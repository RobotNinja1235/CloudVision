import { describe, expect, it } from "vitest";

import {
  validateBoard,
  validateDuration,
  validateNature,
  validateResource,
} from "@/api/dashboardValidate";
import { MalformedResponseError } from "@/api/validate";

import { NATURE, PROBLEM_BOARD, TICKET_BOARD, duration, resource } from "./dashboardKit";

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
    expect(parsed.requests[1]?.status_key).toBeNull();
    expect(parsed.requests[1]?.status_value).toBe("mystery");
    expect(parsed.projects[1]?.project).toBeNull();
  });

  it.each([
    ["a resource there is not", { ...resource("memory", "GB"), resource: "gpu" }],
    ["a unit there is not", { ...resource("memory", "GB"), unit: "MB" }],
    [
      "a negative quantity",
      {
        ...resource("cpu", "vCPU"),
        requests: [{ ...(resource("cpu", "vCPU").requests[0] as object), quantity: -4 }],
      },
    ],
    ["more requests asked than there were", resource("cpu", "vCPU", { measured_count: 50 })],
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
        natures: [{ key: "network", label: "רשת ותקשורת" }],
      },
    ],
    ["a negative classified count", { ...NATURE, classified_count: -1 }],
  ])("rejects %s", (_name, body) => {
    expect(() => validateNature(body)).toThrow(MalformedResponseError);
  });
});
