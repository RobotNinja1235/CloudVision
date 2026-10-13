/**
 * A record's files, as the page draws them from what CloudVision stores.
 *
 * A file's bytes are in PostgreSQL and opened from there. What is stored is not always the
 * file's current version, and a file may have no stored bytes at all - so each file says
 * which it is, in words, and offers nothing it cannot deliver:
 *
 * - a stored, current file is a link and a download;
 * - a file whose newer version is still on its way is the earlier version, named as such,
 *   with the reason the newer one is not here (waiting, failed, too large);
 * - a file with no stored bytes is a name and a reason - never a link that leads to an
 *   error, and never anywhere near ServiceNow;
 * - the address carries the stored version, so a replaced file is a new address and a
 *   cached preview of the old one is not what is shown.
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { parseRecord } from "@/api/coordination";
import { RecordFiles } from "@/features/coordination/RecordFiles";
import { fileNote, isOpenable, versionTitle } from "@/features/coordination/fileState";
import type { AttachmentFile, RecordAttachments } from "@/types/coordination";

import { FILE_VERSION, SYS, file, recordPayload } from "./coordinationFixtures";

/** A file as the page holds it: parsed from the server's answer, as in the application. */
function parsed(sysId: string, name: string, extra: Record<string, unknown> = {}): AttachmentFile {
  const record = parseRecord({
    ...recordPayload(SYS(1), "Upgrade"),
    attachments: {
      state: "loaded",
      groups: [{ field: null, label: "קבצים מצורפים", files: [file(sysId, name, extra)] }],
    },
  });
  return record.attachments.groups[0]!.files[0]!;
}

function files(...entries: AttachmentFile[]): RecordAttachments {
  return {
    state: "loaded",
    groups: [{ field: null, label: "קבצים מצורפים", files: entries }],
  };
}

function draw(attachments: RecordAttachments) {
  return render(
    <RecordFiles attachments={attachments} timeZone="Asia/Jerusalem" showNames={false} />,
  );
}

const A = SYS(10);
const B = SYS(11);
const C = SYS(12);
const D = SYS(13);

describe("what is said about a file", () => {
  it("says nothing about a stored, current file", () => {
    expect(fileNote(parsed(A, "a.txt"))).toBeNull();
  });

  it.each([
    ["pending", null, "ממתין לסנכרון הקובץ"],
    ["failed", null, "סנכרון הקובץ נכשל"],
    ["too_large", null, "הקובץ גדול מהמגבלה הנתמכת"],
    ["outdated", "pending", "הקובץ המקומי הוא מגרסה קודמת"],
    ["outdated", "failed", "עדכון הקובץ נכשל; מוצגת הגרסה האחרונה שנשמרה"],
    ["outdated", "too_large", "גדולה מהמגבלה הנתמכת"],
  ])("says what is true of a %s file (update: %s)", (state, update, words) => {
    const note = fileNote(parsed(A, "a.txt", { content_state: state, update_state: update }));

    expect(note?.text).toContain(words);
  });

  it("names the supported limit, so a person is not left to wonder how large is too large", () => {
    expect(fileNote(parsed(A, "a.txt", { content_state: "too_large" }))?.text).toContain("25MB");
  });

  it("opens only what has stored bytes - the current version or an earlier one", () => {
    const stored = (state: string, version: string | null) =>
      isOpenable(parsed(A, "a.txt", { content_state: state, version }));

    expect(stored("available", FILE_VERSION)).toBe(true);
    expect(stored("outdated", FILE_VERSION)).toBe(true);
    expect(stored("pending", null)).toBe(false);
    expect(stored("failed", null)).toBe(false);
    expect(stored("too_large", null)).toBe(false);
    // "Available" with no version is not something the server says; nothing is invented.
    expect(stored("available", null)).toBe(false);
  });

  it("keeps three different moments apart for a person who asks", () => {
    const title = versionTitle(
      parsed(A, "a.txt", {
        source_updated_at: "2026-09-05T09:30:00+00:00",
        stored_updated_at: "2026-09-02T08:15:00+00:00",
        stored_published_at: "2026-09-02T08:25:00+00:00",
      }),
      "Asia/Jerusalem",
    );

    expect(title).toMatch(/עודכן במקור: 05\.09\.2026/);
    expect(title).toMatch(/הגרסה השמורה: 02\.09\.2026 11:15/);
    expect(title).toMatch(/נשמר במערכת: 02\.09\.2026 11:25/);
  });
});

describe("the list of files", () => {
  it("offers a link, a download and the version in the address for a stored, current file", () => {
    draw(files(parsed(A, "notes.docx")));

    const name = screen.getByRole("link", { name: "notes.docx" });
    expect(name.getAttribute("href")).toMatch(new RegExp(`/${A}/file\\?v=${FILE_VERSION}$`));
    expect(screen.getByRole("link", { name: "הורדת notes.docx" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("serves an earlier version while the newer one is on its way, and says so", () => {
    draw(
      files(
        parsed(A, "plan.pdf", {
          content_state: "outdated",
          update_state: "failed",
          source_updated_at: "2026-09-05T09:30:00+00:00",
        }),
      ),
    );

    // Still openable - it is the last good copy - and honest about being one.
    expect(screen.getByRole("link", { name: "plan.pdf" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(
      "עדכון הקובץ נכשל; מוצגת הגרסה האחרונה שנשמרה",
    );
  });

  it.each([
    ["pending", "ממתין לסנכרון הקובץ"],
    ["failed", "סנכרון הקובץ נכשל"],
    ["too_large", "הקובץ גדול מהמגבלה הנתמכת (25MB)"],
  ])("offers no link and no download for a %s file, only the reason", (state, reason) => {
    draw(
      files(
        parsed(A, "later.bin", {
          content_state: state,
          version: null,
          stored_updated_at: null,
          stored_published_at: null,
        }),
      ),
    );

    expect(screen.getByText("later.bin")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent(reason);
  });

  it("never offers a way to ServiceNow, whatever state the files are in", () => {
    const { container } = draw(
      files(
        parsed(A, "a.txt"),
        parsed(B, "b.png", { is_image: true, content_type: "image/png" }),
        parsed(C, "c.bin", { content_state: "too_large", version: null }),
        parsed(D, "d.pdf", { content_state: "outdated", update_state: "pending" }),
      ),
    );

    const hrefs = [...container.querySelectorAll("a")].map((link) => link.getAttribute("href"));
    expect(hrefs.length).toBeGreaterThan(0);
    for (const href of hrefs) {
      expect(href).toMatch(/\/activity-coordination\/attachments\/[0-9a-f]{32}\/file\?/);
      expect(href).not.toMatch(/service-?now|\/api\/now\//i);
    }
    expect(container.innerHTML).not.toMatch(/service-?now/i);
  });

  it("marks each file with what is stored, for anything that styles or inspects it", () => {
    const { container } = draw(
      files(
        parsed(A, "a.txt"),
        parsed(B, "b.txt", { content_state: "pending", version: null }),
        parsed(C, "c.txt", { content_state: "outdated", update_state: "pending" }),
      ),
    );

    expect(
      [...container.querySelectorAll("li")].map((item) => item.getAttribute("data-content-state")),
    ).toEqual(["available", "pending", "outdated"]);
  });
});

describe("a picture, and the version it is shown from", () => {
  const picture = (version: string) =>
    parsed(B, "diagram.png", { is_image: true, content_type: "image/png", version });

  it("is shown from an address that carries the stored version", () => {
    draw(files(picture("1790000000-aaaaaaaaaaaa")));

    expect(screen.getByRole("img", { name: "diagram.png" }).getAttribute("src")).toMatch(
      new RegExp(`/${B}/file\\?inline=true&v=1790000000-aaaaaaaaaaaa$`),
    );
  });

  it("is shown from a new address when the file is replaced, so the old picture is not kept", () => {
    const { rerender } = draw(files(picture("1790000000-aaaaaaaaaaaa")));
    const before = screen.getByRole("img", { name: "diagram.png" }).getAttribute("src");

    rerender(
      <RecordFiles
        attachments={files(picture("1790009999-bbbbbbbbbbbb"))}
        timeZone="Asia/Jerusalem"
        showNames={false}
      />,
    );

    const after = screen.getByRole("img", { name: "diagram.png" }).getAttribute("src");
    expect(after).not.toBe(before);
    expect(after).toContain("v=1790009999-bbbbbbbbbbbb");
  });

  it("gets a fresh chance when the file is replaced after its preview failed", () => {
    const { rerender } = draw(files(picture("1790000000-aaaaaaaaaaaa")));
    fireEvent.error(screen.getByRole("img", { name: "diagram.png" }));
    expect(screen.queryByRole("img", { name: "diagram.png" })).not.toBeInTheDocument();

    rerender(
      <RecordFiles
        attachments={files(picture("1790009999-bbbbbbbbbbbb"))}
        timeZone="Asia/Jerusalem"
        showNames={false}
      />,
    );

    expect(screen.getByRole("img", { name: "diagram.png" })).toBeInTheDocument();
  });

  it("is not previewed when it has no stored bytes - nothing is asked for that cannot be served", () => {
    draw(
      files(parsed(B, "diagram.png", { is_image: true, content_state: "pending", version: null })),
    );

    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});

describe("a file that is deleted at the source", () => {
  it("is gone from the list once the record is read again without it", () => {
    const { rerender } = draw(files(parsed(A, "keep.txt"), parsed(B, "delete-me.txt")));
    expect(screen.getByText("delete-me.txt")).toBeInTheDocument();

    rerender(
      <RecordFiles
        attachments={files(parsed(A, "keep.txt"))}
        timeZone="Asia/Jerusalem"
        showNames={false}
      />,
    );

    expect(screen.queryByText("delete-me.txt")).not.toBeInTheDocument();
    const list = screen.getByRole("list");
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
  });
});
