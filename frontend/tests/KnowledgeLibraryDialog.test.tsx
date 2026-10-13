import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { KnowledgeLibraryDialog } from "@/features/ai/KnowledgeLibraryDialog";

import { jsonResponse, renderWithProviders } from "./testUtils";

const knowledgeDocument = {
  id: 5,
  canonical_key: "postgresql/overview",
  version: 2,
  title: "PostgreSQL",
  topic: "Database",
  technology: "PostgreSQL",
  source_title: "Technical handbook",
  source_reference: "https://example.test/postgresql",
  author: "Docs team",
  organization: "Example Org",
  license: "CC BY",
  license_note: "Attribution required",
  state: "current",
  imported_at: "2026-10-10T12:00:00Z",
  knowledge_type: "general_knowledge",
  editable: false,
};

describe("general knowledge dialog", () => {
  beforeEach(() => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) =>
        jsonResponse(
          String(input).endsWith("/knowledge/documents/5")
            ? {
                ...knowledgeDocument,
                body: "## Overview\n\nPostgreSQL is a relational database.\n\n| Term | Meaning |\n| --- | --- |\n| WAL | Log |",
              }
            : { documents: [knowledgeDocument], total: 1 },
        ),
      ),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("opens the read-only library with provenance and the full document", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeLibraryDialog />);
    const trigger = screen.getByRole("button", { name: "ידע כללי" });
    expect(fetch).not.toHaveBeenCalled();

    await user.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "ידע כללי" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(await within(dialog).findByText("Technical handbook")).toBeInTheDocument();
    expect(within(dialog).getByText("https://example.test/postgresql")).toBeInTheDocument();
    expect(within(dialog).getByText("Attribution required")).toBeInTheDocument();
    expect(within(dialog).queryByRole("button", { name: /עריכה|מחיקה/ })).toBeNull();

    await user.click(within(dialog).getByRole("button", { name: /PostgreSQL/ }));
    expect(
      await within(dialog).findByText(/PostgreSQL is a relational database/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole("heading", { name: "Overview" })).toBeInTheDocument();
    expect(within(dialog).getByRole("table")).toBeInTheDocument();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("closes when the backdrop is clicked", async () => {
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeLibraryDialog />);
    await user.click(screen.getByRole("button", { name: "ידע כללי" }));
    await user.click(document.querySelector(".ai-library__overlay") as HTMLElement);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("loads every page of documents", async () => {
    vi.mocked(fetch).mockImplementation(async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      const offset = Number(url.searchParams.get("offset") ?? 0);
      return jsonResponse({
        documents: [
          { ...knowledgeDocument, id: offset + 5, title: `Document ${offset + 1}` },
        ],
        total: 2,
      });
    });
    const user = userEvent.setup();
    renderWithProviders(<KnowledgeLibraryDialog />);
    await user.click(screen.getByRole("button", { name: "ידע כללי" }));

    expect(await screen.findByText("Document 1")).toBeInTheDocument();
    expect(screen.getByText("Document 2")).toBeInTheDocument();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("offset=1"))).toBe(true);
  });
});
