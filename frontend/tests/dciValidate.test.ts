/**
 * The DCI response boundary: well-formed answers pass untouched, and a
 * well-formed answer that contradicts itself is refused rather than drawn.
 *
 * Every contradiction below renders without throwing if let through - a tile
 * whose DATA and OOB counts do not add up is still a tidy tile - which is why
 * the check exists at the boundary and not in a component.
 */

import { describe, expect, it } from "vitest";

import {
  DciInconsistencyError,
  validateDciHistory,
  validateDciPairDetail,
  validateDciTopology,
} from "@/api/dciValidate";
import { MalformedResponseError } from "@/api/validate";
import type { DciDownLine, DciFamilySummary } from "@/types/dci";

import {
  CARRIED_OUTAGE,
  HEALTHY_PAIR,
  PARTIAL_PAIR,
  RECOVERED_OUTAGE,
  SITES,
  bucket,
  detailFor,
  family,
  history,
  pair,
  source,
  topology,
} from "./dciFixtures";

describe("topology", () => {
  it("accepts a sparse, consistent topology unchanged", () => {
    const body = topology();
    expect(validateDciTopology(body)).toBe(body);
  });

  it("accepts four sites and no pairs", () => {
    expect(validateDciTopology(topology({ pairs: [] })).pairs).toEqual([]);
  });

  it("accepts a measured zero and rejects a measurement without a unit", () => {
    const measured = pair(
      "a1a1a1a1a1a1a1a1",
      "site-east",
      "site-north",
      family(1),
      family(1),
      "HEALTHY",
      "all_lines_up",
      {
        throughput: { value: 0, unit: "bps" },
      },
    );
    expect(() => validateDciTopology(topology({ pairs: [measured] }))).not.toThrow();

    const unitless = { ...measured, throughput: { value: 5 } };
    expect(() => validateDciTopology(topology({ pairs: [unitless as never] }))).toThrow(
      MalformedResponseError,
    );
    const bare = { ...measured, latency: 12 };
    expect(() => validateDciTopology(topology({ pairs: [bare as never] }))).toThrow(
      MalformedResponseError,
    );
  });

  it.each([
    ["a state outside the contract", { state: "DEGRADED" }],
    ["a reason outside the contract", { reason: "because" }],
    ["a fractional count", { line_count: 4.5 }],
    ["a missing family", { families: { DATA: family(2) } }],
  ])("rejects %s as malformed", (_label, change) => {
    const broken = { ...HEALTHY_PAIR, ...change };
    expect(() => validateDciTopology(topology({ pairs: [broken as never] }))).toThrow(
      MalformedResponseError,
    );
  });

  it.each([
    [
      "a pair with no lines",
      pair(
        "a1a1a1a1a1a1a1a1",
        "site-east",
        "site-north",
        family(0),
        family(0),
        "HEALTHY",
        "all_lines_up",
      ),
    ],
    ["DATA and OOB not adding up", { ...HEALTHY_PAIR, line_count: 5 }],
    [
      "a family summary disagreeing with the counts",
      { ...HEALTHY_PAIR, data_count: 1, oob_count: 3 },
    ],
    [
      "family states not adding up",
      { ...HEALTHY_PAIR, families: { DATA: { ...family(2), up: 1 }, OOB: family(2) } },
    ],
    [
      "an ABSENT family with lines",
      { ...HEALTHY_PAIR, families: { DATA: { ...family(2), state: "ABSENT" }, OOB: family(2) } },
    ],
    ["a site paired with itself", { ...HEALTHY_PAIR, site_b: "site-east" }],
    ["an endpoint the response did not return", { ...HEALTHY_PAIR, site_b: "site-elsewhere" }],
  ])("refuses %s as a contradiction", (_label, broken) => {
    expect(() => validateDciTopology(topology({ pairs: [broken as never] }))).toThrow(
      DciInconsistencyError,
    );
  });

  it("refuses the same pair twice, by id or reversed endpoints", () => {
    expect(() => validateDciTopology(topology({ pairs: [HEALTHY_PAIR, HEALTHY_PAIR] }))).toThrow(
      DciInconsistencyError,
    );
    const reversed = {
      ...HEALTHY_PAIR,
      id: "ffffffffffffffff",
      site_a: "site-north",
      site_b: "site-east",
    };
    expect(() => validateDciTopology(topology({ pairs: [HEALTHY_PAIR, reversed] }))).toThrow(
      DciInconsistencyError,
    );
  });

  it("refuses a site list that disagrees with the source's own count", () => {
    const body = { ...topology(), source: source({ site_count: 5 }) };
    expect(() => validateDciTopology(body)).toThrow(DciInconsistencyError);
  });

  it("refuses a duplicated site", () => {
    const sites = [...SITES.slice(0, 3), { key: "site-east", display_name: "again" }];
    expect(() => validateDciTopology(topology({ sites, pairs: [] }))).toThrow(
      DciInconsistencyError,
    );
  });

  it("refuses an unpublished source that calls itself fresh", () => {
    const body = {
      ...topology({ pairs: [] }),
      source: source({ published_at: null, published_run_id: null, is_stale: false }),
    };
    expect(() => validateDciTopology(body)).toThrow(DciInconsistencyError);
  });

  it("rejects a non-object answer", () => {
    expect(() => validateDciTopology(null)).toThrow(MalformedResponseError);
    expect(() => validateDciTopology({ ...topology(), sites: "four" })).toThrow(
      MalformedResponseError,
    );
  });
});

describe("pair detail", () => {
  it("accepts every line of a consistent pair", () => {
    const body = detailFor(PARTIAL_PAIR);
    expect(validateDciPairDetail(body).lines).toHaveLength(4);
  });

  it("refuses fewer rows than the summary counts", () => {
    const body = detailFor(PARTIAL_PAIR);
    expect(() => validateDciPairDetail({ ...body, lines: body.lines.slice(1) })).toThrow(
      DciInconsistencyError,
    );
  });

  it("refuses rows whose states disagree with the family summary", () => {
    const body = detailFor(PARTIAL_PAIR);
    const lines = body.lines.map((line) =>
      line.state === "DOWN" ? { ...line, state: "UP" as const } : line,
    );
    expect(() => validateDciPairDetail({ ...body, lines })).toThrow(DciInconsistencyError);
  });

  it("refuses a line listed twice", () => {
    const body = detailFor(HEALTHY_PAIR);
    const [first, second, ...rest] = body.lines;
    const lines = [first, { ...second, key: first?.key }, ...rest];
    expect(() => validateDciPairDetail({ ...body, lines })).toThrow(DciInconsistencyError);
  });

  it("refuses an UNKNOWN line without a reason, and a reason without UNKNOWN", () => {
    const body = detailFor(HEALTHY_PAIR);
    const [first, ...rest] = body.lines;
    const reasonless = { ...first, state: "UNKNOWN", unknown_reason: null };
    const reasoned = { ...first, unknown_reason: "stale" };
    for (const line of [reasonless, reasoned]) {
      expect(() => validateDciPairDetail({ ...body, lines: [line, ...rest] })).toThrow();
    }
  });

  it("rejects a family outside the contract", () => {
    const body = detailFor(HEALTHY_PAIR);
    const [first, ...rest] = body.lines;
    expect(() =>
      validateDciPairDetail({ ...body, lines: [{ ...first, family: "data" }, ...rest] }),
    ).toThrow(MalformedResponseError);
  });
});

describe("redundancy", () => {
  const withData = (data: DciFamilySummary) =>
    topology({
      pairs: [
        pair(
          "a1a1a1a1a1a1a1a1",
          "site-east",
          "site-north",
          data,
          family(2),
          "AT_RISK",
          "data_family_last_line",
        ),
      ],
    });

  it.each([
    ["one line up and one down: the last line", family(1, 1)],
    ["one line up of three", family(1, 2)],
    ["two up and one down: redundancy remains", family(2, 1)],
    ["none up", family(0, 2)],
  ])("accepts %s", (_label, data) => {
    expect(() => validateDciTopology(withData(data))).not.toThrow();
  });

  it.each([
    ["AT_RISK with two lines still up", { ...family(2, 1), state: "AT_RISK" }],
    ["AT_RISK with nothing down", { ...family(1), state: "AT_RISK" }],
    ["AT_RISK with a line unknown", { ...family(1, 1, 1), state: "AT_RISK" }],
    ["PARTIAL with one line up", { ...family(1, 1), state: "PARTIAL" }],
    ["PARTIAL with nothing down", { ...family(2), state: "PARTIAL" }],
  ])("refuses a family drawn as %s", (_label, data) => {
    expect(() => validateDciTopology(withData(data as DciFamilySummary))).toThrow(
      DciInconsistencyError,
    );
  });
});

describe("the lines that are down", () => {
  const DOWN = PARTIAL_PAIR.down_lines[0] as DciDownLine;
  const withDown = (downLines: unknown) =>
    topology({ pairs: [{ ...PARTIAL_PAIR, down_lines: downLines } as never] });

  it("accepts the list the counts call for, confirmed or not", () => {
    expect(() => validateDciTopology(withDown([DOWN]))).not.toThrow();
    expect(() =>
      validateDciTopology(withDown([{ ...DOWN, since_confirmed: false }])),
    ).not.toThrow();
  });

  it("rejects a pair with no list at all as malformed", () => {
    const bare: Record<string, unknown> = { ...PARTIAL_PAIR };
    delete bare.down_lines;
    expect(() => validateDciTopology(topology({ pairs: [bare as never] }))).toThrow(
      MalformedResponseError,
    );
  });

  it.each([
    ["a time that is not a timestamp", { ...DOWN, since: "yesterday" }],
    ["a flag that is not a boolean", { ...DOWN, since_confirmed: "yes" }],
    ["a family outside the contract", { ...DOWN, family: "data" }],
    ["no key", { ...DOWN, key: "" }],
  ])("rejects a down line with %s as malformed", (_label, line) => {
    expect(() => validateDciTopology(withDown([line]))).toThrow(MalformedResponseError);
  });

  it.each([
    ["fewer lines than the family counts as down", []],
    ["a line listed twice", [DOWN, DOWN]],
    ["a line in the wrong family", [{ ...DOWN, family: "OOB" }]],
  ])("refuses %s as a contradiction", (_label, downLines) => {
    expect(() => validateDciTopology(withDown(downLines))).toThrow(DciInconsistencyError);
  });

  it("refuses a line that fell after the answer that reports it was written", () => {
    // The fixtures' answer is written at 09:00:30Z.
    expect(() =>
      validateDciTopology(withDown([{ ...DOWN, since: "2026-10-01T09:30:00Z" }])),
    ).toThrow(DciInconsistencyError);
  });

  it("refuses a pair detail whose rows disagree with the list", () => {
    const body = detailFor(PARTIAL_PAIR);
    // Same count, but the list names a line that is up, and the one that is down
    // goes unnamed: the row would be drawn with no time, or a time on the wrong row.
    const up = body.lines.find((line) => line.state === "UP");
    const wrong = { ...body, pair: { ...body.pair, down_lines: [{ ...DOWN, key: up?.key }] } };
    expect(() => validateDciPairDetail(wrong)).toThrow(DciInconsistencyError);
  });

  it("refuses a pair detail with a fall after the answer was written", () => {
    const body = detailFor(PARTIAL_PAIR);
    const late = { ...DOWN, since: "2026-10-01T09:30:00Z" };
    expect(() =>
      validateDciPairDetail({ ...body, pair: { ...body.pair, down_lines: [late] } }),
    ).toThrow(DciInconsistencyError);
  });
});

describe("history", () => {
  it("accepts buckets, outages and the metric lists", () => {
    const body = history();
    expect(validateDciHistory(body)).toBe(body);
  });

  it("refuses buckets that leave a hole", () => {
    const body = history({
      series: [
        bucket("2026-09-28T21:00:00Z", "2026-09-29T21:00:00Z"),
        bucket("2026-09-29T22:00:00Z", "2026-09-30T21:00:00Z"),
      ],
    });
    expect(() => validateDciHistory(body)).toThrow(DciInconsistencyError);
  });

  it.each([
    ["samples not adding up", { observations: 7 }],
    ["more lines down than observed", { lines_observed: 1, lines_down: 2 }],
    ["more starts than down samples", { down: 1, outage_starts: 2 }],
  ])("refuses a bucket with %s", (_label, change) => {
    const broken = {
      ...bucket("2026-09-29T21:00:00Z", "2026-09-30T21:00:00Z", { up: 5 }),
      ...change,
    };
    expect(() => validateDciHistory(history({ series: [broken] }))).toThrow(DciInconsistencyError);
  });

  it.each([
    [
      "a start both before and inside the range",
      { ...CARRIED_OUTAGE, started_at: "2026-09-29T21:30:00Z" },
    ],
    ["a confirmed start with no lower bound", { ...RECOVERED_OUTAGE, start_not_before: null }],
    ["a recovery that is not confirmed", { ...RECOVERED_OUTAGE, recovery_confirmed: false }],
    [
      "duration bounds the wrong way round",
      { ...RECOVERED_OUTAGE, duration_seconds_at_least: 901 },
    ],
    [
      "one duration bound without the other",
      { ...RECOVERED_OUTAGE, duration_seconds_at_most: null },
    ],
  ])("refuses an outage with %s", (_label, outage) => {
    expect(() => validateDciHistory(history({ outages: [outage] }))).toThrow(DciInconsistencyError);
  });

  it.each(["five_minutes", "fifteen_minutes", "hour", "day"] as const)(
    "accepts a %s bucket",
    (size) => {
      expect(validateDciHistory({ ...history(), bucket: size }).bucket).toBe(size);
    },
  );

  it("rejects an unknown bucket size", () => {
    expect(() => validateDciHistory({ ...history(), bucket: "week" })).toThrow(
      MalformedResponseError,
    );
  });
});
