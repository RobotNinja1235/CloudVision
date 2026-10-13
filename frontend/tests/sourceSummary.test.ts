import { describe, expect, it } from "vitest";

import { sourceSummary } from "../src/features/ai/sourceSummary";

describe("sourceSummary", () => {
  it("counts distinct records rather than chunks and keeps SQL aggregates separate", () => {
    expect(
      sourceSummary([
        {
          evidence_id: "S1",
          evidence_type: "semantic",
          source_kind: "servicenow",
          source_table: "incident",
          source_identity: "incident-1",
          chunk_indexes: [0, 1],
        },
        {
          evidence_id: "S2",
          evidence_type: "exact_record",
          source_kind: "servicenow",
          source_table: "incident",
          source_identity: "incident-1",
          chunk_indexes: [2],
        },
        {
          evidence_id: "S3",
          evidence_type: "semantic",
          source_kind: "general_knowledge",
          source_table: "knowledge_documents",
          source_identity: "redis/overview",
        },
        {
          evidence_id: "Q1",
          evidence_type: "structured",
          source_table: "incident",
          contributing_count: 250,
        },
      ]),
    ).toBe("1 רשומה תפעולית · 1 מסמך ידע · 1 חישוב מהמסד");
  });
});
