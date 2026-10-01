import { useId, useState } from "react";

import { useRelatedMore } from "@/api/coordination";
import type { RecordSection } from "@/types/coordination";

import { mergeRows } from "./relatedRows";
import { displayValue } from "./text";
import { TechName, Value } from "./Value";

/**
 * One of a record's related tables, as the instance holds it.
 *
 * Its first rows arrive with the record - the table is already on screen when the
 * record opens. When the activity has more than that, "load more" asks the
 * section's own endpoint for the rows after them; a section that fits in the first
 * rows costs no further request at all.
 *
 * Each section keeps its own state, so one that could not be read says so beside
 * the ones that could: unavailable on this instance, denied, or failed.
 */

const SECTION_MESSAGES: Record<Exclude<RecordSection["state"], "loaded">, string> = {
  unavailable: "הטבלה אינה קיימת במופע ServiceNow המחובר",
  unmapped: "הקשר בין הטבלה לרשומת השינוי לא אומת במטא-דאטה של ServiceNow, ולכן לא נקראו שורות",
  forbidden: "אין הרשאה להצגת המידע",
  not_configured: "חיבור ל-ServiceNow לא הוגדר",
  error: "לא ניתן לטעון כעת",
};

function Chevron({ open }: { open: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="16"
      height="16"
      aria-hidden="true"
      className={open ? "is-open" : ""}
    >
      <path
        d="M6 9l6 6 6-6"
        fill="none"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  );
}

export function RelatedPanel({
  sysId,
  section,
  timeZone,
  showNames,
  onRetry,
}: {
  sysId: string;
  section: RecordSection;
  timeZone: string;
  showNames: boolean;
  /** Reads the whole record again: what a failed section's "try again" asks for. */
  onRetry: () => void;
}) {
  const [open, setOpen] = useState(true);
  const bodyId = useId();
  const more = useRelatedMore(sysId, section.key, section.rows.length);
  const pages = more.data?.pages ?? [];
  const rows = mergeRows(section.rows, pages);
  const total = pages.at(-1)?.total ?? section.total;
  const canLoadMore = pages.length === 0 ? section.has_more : more.hasNextPage;

  let body: React.ReactNode;
  if (section.state !== "loaded") {
    body = (
      <div
        className={`coord-related__state coord-related__state--${section.state}`}
        role={section.state === "error" ? "alert" : undefined}
      >
        <span>{SECTION_MESSAGES[section.state]}</span>
        {section.state === "error" ? (
          <button type="button" className="coord-link-button" onClick={onRetry}>
            נסה שוב
          </button>
        ) : null}
      </div>
    );
  } else if (rows.length === 0) {
    body = <p className="coord-related__state">אין רשומות קשורות</p>;
  } else {
    body = (
      <>
        <div
          className="coord-related__table-wrap"
          tabIndex={0}
          aria-label={`טבלת ${section.label}`}
        >
          <table className="coord-related__table">
            <thead>
              <tr>
                {section.columns.map((column) => (
                  <th key={column.name} scope="col" dir="auto">
                    <span>{column.label}</span>
                    {showNames ? <TechName name={column.name} /> : null}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.sys_id}>
                  {row.cells.map((cell) => (
                    <td key={cell.name}>
                      <Value text={displayValue(cell, timeZone)} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {canLoadMore || more.isFetchNextPageError ? (
          <div className="coord-related__footer">
            {canLoadMore ? (
              <button
                type="button"
                className="coord-link-button"
                disabled={more.isFetchingNextPage}
                onClick={() => void more.fetchNextPage()}
              >
                {more.isFetchingNextPage ? "טוען…" : "טען עוד"}
              </button>
            ) : null}
            {more.isFetchNextPageError ? <span role="alert">טעינת ההמשך נכשלה</span> : null}
          </div>
        ) : null}
      </>
    );
  }

  // The count lives in the header: "3 of 3" costs no extra row, and "50 of
  // 140" says plainly that more exists before anyone scrolls to the end.
  const count =
    section.state === "loaded" && rows.length > 0
      ? total !== null && total !== rows.length
        ? `מוצגות ${rows.length} מתוך ${total} שורות`
        : `${rows.length} ${rows.length === 1 ? "שורה" : "שורות"}`
      : null;

  return (
    <section
      className={`coord-related coord-related--${section.layout}`}
      aria-labelledby={`${bodyId}-title`}
    >
      <h3 className="coord-related__head" id={`${bodyId}-title`}>
        <button
          type="button"
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => setOpen((v) => !v)}
        >
          <span className="coord-related__label">{section.label}</span>
          {count ? <span className="coord-related__count">{count}</span> : null}
          <span className="coord-related__technical" dir="ltr">
            {section.technical_label} | {section.table}
          </span>
          <Chevron open={open} />
        </button>
      </h3>
      <div id={bodyId} hidden={!open} className="coord-related__body">
        {body}
      </div>
    </section>
  );
}
