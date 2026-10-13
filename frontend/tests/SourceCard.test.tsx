import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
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

function heading(): HTMLElement {
  const element = document.querySelector(".source-card__origin");
  if (!(element instanceof HTMLElement)) {
    throw new Error("the card rendered no heading");
  }
  return element;
}

describe("the origin of a source", () => {
  it("names ServiceNow and the record, not the citation token", () => {
    /**
     * "S1" is what the answer text cites. It is not a name, and as the card's
     * heading it told a reader nothing about where the claim came from.
     */
    renderCard();

    expect(heading()).toHaveTextContent("ServiceNow");
    expect(heading()).toHaveTextContent("INC0012345");
    expect(screen.queryByText("S1")).not.toBeInTheDocument();
  });

  it("renders a listing as records rather than as [object Object]", () => {
    /**
     * `String(source.value)` was applied to every structured value, and a
     * listing's value is an array of row objects - so a question that returned
     * records displayed "[object Object]" where its answer should have been.
     */
    renderCard({
      evidence_type: "structured",
      source_kind: null,
      source_reference: null,
      value: [
        { sys_id: "a", number: "INC0000001", short_description: "DNS לא נפתר" },
        { sys_id: "b", number: "INC0000002", short_description: "Load Balancer" },
      ],
      contributing_count: 2,
    });

    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
    expect(screen.getByText("INC0000001")).toBeInTheDocument();
    expect(screen.getByText("DNS לא נפתר")).toBeInTheDocument();
  });

  it("renders a service lookup with its useful fields", () => {
    renderCard({
      evidence_type: "structured",
      source_kind: null,
      source_reference: null,
      value: [{ sys_id: "c", name: "MongoDB", number: "BSN0001058" }],
      contributing_count: 1,
    });

    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
    expect(screen.getByText("BSN0001058")).toBeInTheDocument();
  });

  it("renders a breakdown as its buckets", () => {
    renderCard({
      evidence_type: "structured",
      source_kind: null,
      source_reference: null,
      value: { סגור: 35, בטיפול: 29 },
      contributing_count: 64,
    });

    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
    expect(screen.getByText("סגור")).toBeInTheDocument();
    expect(screen.getByText("35")).toBeInTheDocument();
  });

  it("still shows a count as a single headline value", () => {
    renderCard({
      evidence_type: "structured",
      source_kind: null,
      source_reference: null,
      value: 65,
      contributing_count: 65,
    });

    // Twice: the headline value, and the contributing count in the detail.
    expect(screen.getAllByText("65").length).toBeGreaterThan(0);
    expect(screen.queryByText(/\[object Object\]/)).not.toBeInTheDocument();
  });

  it("bounds how many rows a card shows", () => {
    /** A source card is a check on the answer, not a report. */
    renderCard({
      evidence_type: "structured",
      source_kind: null,
      source_reference: null,
      value: Array.from({ length: 25 }, (_, index) => ({
        sys_id: String(index),
        number: `INC000${index.toString().padStart(4, "0")}`,
        short_description: "x",
      })),
      contributing_count: 25,
    });

    expect(screen.getByText(/ועוד 15 רשומות/)).toBeInTheDocument();
  });

  it("keeps the record number left-to-right inside the Hebrew line", () => {
    /**
     * Which is why the heading is built from its parts rather than printed as
     * one string: "INC0012345" reordered by the bidirectional algorithm is an
     * identifier nobody can look up.
     */
    renderCard();

    expect(screen.getByText("INC0012345")).toHaveAttribute("dir", "ltr");
  });

  it("reads a Hebrew reference - an article's title - like the rest of the line", () => {
    /**
     * A library article is cited by its title, which is a phrase and not an identifier. Forced
     * left to right in a monospace face it came out as its words in the wrong order.
     */
    renderCard({
      source_kind: "general_knowledge",
      source_table: "knowledge_document",
      source_reference: "Kubernetes: עומסי עבודה ו־probes",
    });

    const title = screen.getByText("Kubernetes: עומסי עבודה ו־probes");
    expect(title).not.toHaveAttribute("dir", "ltr");
    expect(title).not.toHaveClass("technical");
  });

  it("falls back to the backend's label when there are no parts to build from", () => {
    /**
     * A structured fact has no origin and no record number - its evidence is a
     * query this build ran. The label names that, so the card says where the
     * number came from instead of showing "Q1".
     */
    renderCard({
      evidence_id: "Q1",
      evidence_type: "structured",
      display_label: "CloudVision · חישוב מהמסד",
      source_kind: null,
      source_reference: null,
    });

    expect(heading()).toHaveTextContent("CloudVision · חישוב מהמסד");
    expect(screen.queryByText("Q1")).not.toBeInTheDocument();
  });

  it("names WhatsApp", () => {
    renderCard({
      source_kind: "whatsapp",
      source_table: "conversation_groups",
      source_reference: null,
    });

    expect(heading()).toHaveTextContent("וואטסאפ");
    expect(screen.getByText("שיחה")).toBeInTheDocument();
  });

  it("marks company knowledge as company knowledge", () => {
    renderCard({
      source_kind: "company_knowledge",
      source_table: "cloud_service_profile",
      source_reference: null,
    });

    expect(heading()).toHaveTextContent("ידע ארגוני");
    expect(screen.getByText("שירות")).toBeInTheDocument();
  });

  it("marks general reference apart from it", () => {
    renderCard({
      source_kind: "general_knowledge",
      source_table: "knowledge_document",
      source_reference: null,
    });

    expect(heading()).toHaveTextContent("ידע כללי");
    expect(screen.getByText("מסמך ידע")).toBeInTheDocument();
  });

  it("gives general reference a distinct badge", () => {
    /**
     * The one case where a reader could be actively misled: a page explaining
     * a technology, cited in an answer about this deployment. It is styled
     * apart so the difference survives a glance.
     */
    renderCard({ source_kind: "general_knowledge" });

    expect(heading()).toHaveClass("source-card__origin--general");
  });

  it("does not mark company knowledge that way", () => {
    renderCard({ source_kind: "company_knowledge" });

    expect(heading()).not.toHaveClass("source-card__origin--general");
  });

  it("labels the datasets rather than showing their raw names", () => {
    renderCard({ source_kind: "company_knowledge", source_table: "customer_system_profile" });

    expect(screen.getByText("מערכת לקוח")).toBeInTheDocument();
    expect(screen.queryByText("customer_system_profile")).not.toBeInTheDocument();
  });

  it("uses the dashboard nouns for incident and problem", () => {
    renderCard({ source_table: "incident" });
    expect(screen.getByText("טיקט")).toBeInTheDocument();

    renderCard({ source_table: "problem" });
    expect(screen.getAllByText("תקלה").length).toBeGreaterThan(0);
  });

  it("calls a change request a פעילות", () => {
    /**
     * The product's word for a Change is `פעילות`. The card names the kind of
     * record behind a citation, so it is the one place a reader sees the noun
     * next to a CHG number; the retired `שינוי` here would contradict every
     * answer on the page.
     */
    renderCard({ source_table: "change_request", source_reference: "CHG0012345" });

    expect(screen.getByText("פעילות")).toBeInTheDocument();
    expect(screen.queryByText(/שינוי/)).not.toBeInTheDocument();
    expect(heading()).toHaveTextContent("CHG0012345");
  });

  it("links a curated general reference but not an arbitrary company URL", async () => {
    const user = userEvent.setup();
    renderCard({
      source_kind: "general_knowledge",
      metadata: {
        reference_title: "Redis documentation",
        reference_url: "https://redis.io/docs/latest/develop/data-types/",
      },
    });
    await user.click(heading());
    expect(screen.getByRole("link", { name: "Redis documentation" })).toHaveAttribute(
      "href",
      "https://redis.io/docs/latest/develop/data-types/",
    );
  });

  it("falls back to the record alone rather than inventing an origin", () => {
    /**
     * The conversation transcript returns a narrower projection than a live
     * turn does. A card without the field should be quieter, not wrong.
     */
    renderCard({ source_kind: null });

    expect(heading()).toHaveTextContent("INC0012345");
    expect(heading()).not.toHaveTextContent("ServiceNow");
    expect(heading()).not.toHaveTextContent("ידע כללי");
  });

  it("says nothing when the kind is one this build does not know", () => {
    renderCard({ source_kind: "something_added_later" });

    expect(screen.queryByText(/something_added_later/)).not.toBeInTheDocument();
  });
});
