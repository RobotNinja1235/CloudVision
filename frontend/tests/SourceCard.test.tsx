import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SourceCard } from "@/features/ai/SourceCard";
import type { AssistantSource } from "@/types/assistant";
import { EVIDENCE_SEMANTIC } from "@/types/assistant";

/**
 * Telling the four kinds of evidence apart.
 *
 * Once a chunk is excerpted, a reference page about PostgreSQL and this
 * company's own service profile read almost identically - both are prose about
 * PostgreSQL. The difference is that one describes how the technology works
 * anywhere and the other describes what is actually deployed here, and a reader
 * checking an answer has to be able to see which they are holding.
 *
 * The retrieval layer already orders general reference behind company evidence.
 * These tests cover the other half of that promise: that the distinction is
 * visible rather than merely honoured internally.
 */

function source(overrides: Partial<AssistantSource> = {}): AssistantSource {
  return {
    evidence_id: "S1",
    evidence_type: EVIDENCE_SEMANTIC,
    source_kind: "servicenow",
    source_table: "incident",
    source_reference: "INC0012345",
    ...overrides,
  };
}

function renderCard(overrides: Partial<AssistantSource> = {}) {
  return render(
    <ul>
      <SourceCard source={source(overrides)} />
    </ul>,
  );
}

describe("the origin of a source", () => {
  it("names ServiceNow", () => {
    renderCard();

    expect(screen.getByText("ServiceNow")).toBeInTheDocument();
  });

  it("names WhatsApp", () => {
    renderCard({ source_kind: "whatsapp", source_table: "conversation_groups" });

    expect(screen.getByText("וואטסאפ")).toBeInTheDocument();
    expect(screen.getByText("שיחה")).toBeInTheDocument();
  });

  it("marks company knowledge as company knowledge", () => {
    renderCard({ source_kind: "company_knowledge", source_table: "cloud_service_profile" });

    expect(screen.getByText("ידע ארגוני")).toBeInTheDocument();
    expect(screen.getByText("שירות")).toBeInTheDocument();
  });

  it("marks general reference apart from it", () => {
    renderCard({ source_kind: "general_knowledge", source_table: "knowledge_document" });

    expect(screen.getByText("ידע כללי")).toBeInTheDocument();
    expect(screen.getByText("מסמך ידע")).toBeInTheDocument();
  });

  it("gives general reference a distinct badge", () => {
    /**
     * The one case where a reader could be actively misled: a page explaining
     * a technology, cited in an answer about this deployment. It is styled
     * apart so the difference survives a glance.
     */
    renderCard({ source_kind: "general_knowledge" });

    expect(screen.getByText("ידע כללי")).toHaveClass("source-card__origin--general");
  });

  it("does not mark company knowledge that way", () => {
    renderCard({ source_kind: "company_knowledge" });

    expect(screen.getByText("ידע ארגוני")).not.toHaveClass("source-card__origin--general");
  });

  it("labels the new tables rather than showing their raw names", () => {
    renderCard({ source_kind: "company_knowledge", source_table: "customer_system_profile" });

    expect(screen.getByText("מערכת לקוח")).toBeInTheDocument();
    expect(screen.queryByText("customer_system_profile")).not.toBeInTheDocument();
  });

  it("shows nothing at all rather than inventing an origin", () => {
    /**
     * The conversation transcript returns a narrower projection than a live
     * turn does. A card without the field should be quieter, not wrong.
     */
    renderCard({ source_kind: null });

    expect(screen.queryByText("ServiceNow")).not.toBeInTheDocument();
    expect(screen.queryByText("ידע כללי")).not.toBeInTheDocument();
    expect(screen.getByText("INC0012345")).toBeInTheDocument();
  });

  it("says nothing when the kind is one this build does not know", () => {
    renderCard({ source_kind: "something_added_later" });

    expect(screen.queryByText("something_added_later")).not.toBeInTheDocument();
  });
});
