/**
 * The imported reference library. Read, and only read.
 *
 * This section exists to be visibly *not* the rest of the page. Everything
 * above it describes this company's cloud; this describes technologies, and
 * once a paragraph is excerpted the two read almost identically. So every card
 * carries the words `ידע כללי`, the section says plainly that nothing here
 * describes this deployment, and there is no edit control anywhere in it.
 *
 * That absence is the point rather than an omission. An editor here would let
 * somebody correct a reference page to match how this company runs the
 * technology; the row would still say `general_knowledge`; and the assistant's
 * precedence rule - company evidence wins on company facts - would be resting
 * on a distinction that had quietly stopped being true. New material arrives
 * by importing a pack, which keeps its provenance attached to it.
 *
 * Provenance is shown rather than tucked away: licence, author, organisation
 * and version state. Carried-in material is only usable if a reader can see
 * where it came from and whether it is still the current version.
 */

import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

import { useKnowledgeDocument, useKnowledgeDocuments } from "@/api/knowledge";
import type { DocumentState } from "@/types/knowledge";

import { useDebounced } from "./useDebounced";

const STATE_LABELS: Record<DocumentState, string> = {
  current: "נוכחי",
  superseded: "הוחלף",
  retired: "הוסר",
};

function formatDate(value?: string | null): string {
  if (!value) {
    return "—";
  }
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleDateString("he-IL", { year: "numeric", month: "2-digit", day: "2-digit" });
}

export function LibraryPanel({ headingId = "library-heading" }: { headingId?: string } = {}) {
  const [query, setQuery] = useState("");
  const [opened, setOpened] = useState<number | null>(null);
  const documents = useKnowledgeDocuments(useDebounced(query));
  const detail = useKnowledgeDocument(opened);

  const rows = documents.data?.documents ?? [];

  return (
    <section className="knowledge-panel" aria-labelledby={headingId}>
      <h3 id={headingId} className="knowledge-panel__title">
        ידע כללי
      </h3>

      <p className="knowledge-note knowledge-note--general">
        חומר עזר טכני שיובא מחבילות ידע. מתאר טכנולוגיות באופן כללי ולא את הענן של הארגון, ואינו
        ניתן לעריכה כאן.
      </p>

      <label className="knowledge-field">
        <span className="knowledge-field__label">חיפוש</span>
        <input
          type="search"
          className="knowledge-input"
          value={query}
          placeholder="כותרת, טכנולוגיה או נושא"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>

      {documents.isError ? (
        <p className="knowledge-note knowledge-note--error" role="status">
          לא ניתן לטעון את ספריית הידע.
        </p>
      ) : null}

      {documents.isLoading ? (
        <p className="knowledge-note" role="status">
          טוען…
        </p>
      ) : null}

      {!documents.isLoading && !documents.isError && rows.length === 0 ? (
        <p className="knowledge-note" role="status">
          {query.trim().length > 0 ? "אין מסמך שתואם את החיפוש." : "עדיין לא יובאו חבילות ידע."}
        </p>
      ) : null}

      <ul className="knowledge-list">
        {rows.map((document) => (
          <li key={document.id} className="knowledge-list__item knowledge-list__item--block">
            <button
              type="button"
              className="knowledge-list__main"
              aria-expanded={opened === document.id}
              onClick={() => setOpened(opened === document.id ? null : document.id)}
            >
              <span className="knowledge-badge knowledge-badge--general">ידע כללי</span>
              <span className="knowledge-list__name">{document.title}</span>
              {document.technology ? (
                <span className="knowledge-list__count">{document.technology}</span>
              ) : null}
              <span className={`knowledge-state knowledge-state--${document.state}`}>
                {STATE_LABELS[document.state]}
              </span>
            </button>

            <dl className="knowledge-provenance">
              <dt>נושא</dt>
              <dd>{document.topic ?? "—"}</dd>
              <dt>מקור</dt>
              <dd>{document.source_title ?? "—"}</dd>
              {document.source_reference ? (
                <>
                  <dt>הפניה למקור</dt>
                  <dd dir="auto">
                    {/^https?:\/\//i.test(document.source_reference) ? (
                      <a href={document.source_reference} target="_blank" rel="noopener noreferrer">
                        {document.source_reference}
                      </a>
                    ) : (
                      document.source_reference
                    )}
                  </dd>
                </>
              ) : null}
              <dt>נכתב על ידי</dt>
              <dd>{document.author ?? "—"}</dd>
              <dt>ארגון</dt>
              <dd>{document.organization ?? "—"}</dd>
              <dt>רישיון</dt>
              <dd>{document.license ?? "—"}</dd>
              {document.license_note ? (
                <>
                  <dt>הערת רישיון</dt>
                  <dd>{document.license_note}</dd>
                </>
              ) : null}
              <dt>גרסה</dt>
              <dd className="technical" dir="ltr">
                {document.version}
              </dd>
              <dt>יובא בתאריך</dt>
              <dd>{formatDate(document.imported_at)}</dd>
            </dl>

            {opened === document.id ? (
              <div className="knowledge-body">
                <p className="knowledge-note knowledge-note--general">
                  חומר עזר כללי — לא תיאור של הענן של הארגון.
                </p>
                {detail.isLoading ? (
                  <p className="knowledge-note" role="status">
                    טוען…
                  </p>
                ) : null}
                {detail.isError ? (
                  <p className="knowledge-note knowledge-note--error" role="status">
                    לא ניתן לטעון את תוכן המסמך.
                  </p>
                ) : null}
                {detail.data ? (
                  <div className="knowledge-body__text" dir="auto">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{detail.data.body}</ReactMarkdown>
                  </div>
                ) : null}
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
