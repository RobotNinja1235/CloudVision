import { Fragment, useId, useState } from "react";

import { bidiDir } from "@/components/bidi";
import { useRelatedMore } from "@/api/coordination";
import type { RecordSection } from "@/types/coordination";

import { columnShape, mergeRows } from "./relatedRows";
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
 *
 * **A section can carry another inside its card.** The rollback steps and their total are
 * two tables of the instance but one thing to read: the total is drawn under the steps,
 * after a dashed divider, so it reads as the sum of what is above it. Collapsing the card
 * collapses both.
 *
 * **Columns are set by what they hold** (`columnShape`): a figure is centred, a word or two
 * stays on one line, and a sentence gets room and wraps at word boundaries. Which is which
 * is read from the values, because the labels and the data are the company's own.
 */

const SECTION_MESSAGES: Record<Exclude<RecordSection["state"], "loaded">, string> = {
  unavailable: "הטבלה אינה קיימת במופע ServiceNow המחובר",
  unmapped: "הקשר בין הטבלה לרשומת הפעילות לא אומת במטא-דאטה של ServiceNow, ולכן לא נקראו שורות",
  forbidden: "אין הרשאה להצגת המידע",
  not_configured: "חיבור ל-ServiceNow לא הוגדר",
  error: "לא ניתן לטעון כעת",
  not_synced: "הנתונים של פעילות זו טרם סונכרנו מ-ServiceNow ל-CloudVision",
  changed: "מבנה הטבלה ב-ServiceNow השתנה, והצגתה מושהית עד לאישור מפעיל",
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

/**
 * A column's label, which may break after a `*` ("חומרה*סבירות"): a header that cannot
 * is as wide as its longest word and pushes the columns that hold the text off the card.
 */
function Label({ text }: { text: string }) {
  const parts = text.split("*");
  return (
    <>
      {parts.map((part, index) => (
        <Fragment key={index}>
          {index > 0 ? (
            <>
              {"*"}
              <wbr />
            </>
          ) : null}
          {part}
        </Fragment>
      ))}
    </>
  );
}

/** What one section shows inside its card: its table, or - plainly - why it has none. */
function SectionBody({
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
  onRetry: () => void;
}) {
  const more = useRelatedMore(sysId, section.key, section.rows.length);
  const pages = more.data?.pages ?? [];
  const rows = mergeRows(section.rows, pages);
  const canLoadMore = pages.length === 0 ? section.has_more : more.hasNextPage;

  if (section.state !== "loaded") {
    return (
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
  }
  if (rows.length === 0) return <p className="coord-related__state">אין רשומות קשורות</p>;

  const texts = rows.map((row) => row.cells.map((cell) => displayValue(cell, timeZone)));
  const shapes = section.columns.map((_, index) =>
    columnShape(texts.map((row) => row[index] ?? null)),
  );

  return (
    <>
      <div className="coord-related__table-wrap" tabIndex={0} aria-label={`טבלת ${section.label}`}>
        <table className="coord-related__table">
          <thead>
            <tr>
              {section.columns.map((column, index) => (
                <th
                  key={column.name}
                  scope="col"
                  dir={bidiDir(column.label)}
                  className={`coord-related__col--${shapes[index]}`}
                >
                  <span>
                    <Label text={column.label} />
                  </span>
                  {showNames ? <TechName name={column.name} /> : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, rowIndex) => (
              <tr key={row.sys_id}>
                {row.cells.map((cell, index) => (
                  <td key={cell.name} className={`coord-related__col--${shapes[index]}`}>
                    <Value text={texts[rowIndex]?.[index] ?? null} />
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

/** "3 of 3" costs no extra row, and "50 of 140" says plainly that more exists. */
function countText(section: RecordSection, loadedRows: number, total: number | null) {
  if (section.state !== "loaded" || loadedRows === 0) return null;
  return total !== null && total !== loadedRows
    ? `מוצגות ${loadedRows} מתוך ${total} שורות`
    : `${loadedRows} ${loadedRows === 1 ? "שורה" : "שורות"}`;
}

export function RelatedPanel({
  sysId,
  section,
  attached = [],
  timeZone,
  showNames,
  onRetry,
}: {
  sysId: string;
  section: RecordSection;
  /** Sections drawn inside this one's card, under a dashed divider (see the header). */
  attached?: readonly RecordSection[];
  timeZone: string;
  showNames: boolean;
  /** Reads the whole record again: what a failed section's "try again" asks for. */
  onRetry: () => void;
}) {
  const [open, setOpen] = useState(true);
  const bodyId = useId();
  const more = useRelatedMore(sysId, section.key, section.rows.length);
  const pages = more.data?.pages ?? [];
  const loadedRows = mergeRows(section.rows, pages).length;
  const total = pages.at(-1)?.total ?? section.total;
  const count = countText(section, loadedRows, total);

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
            {showNames ? `${section.technical_label} | ${section.table}` : null}
          </span>
          <Chevron open={open} />
        </button>
      </h3>
      <div id={bodyId} hidden={!open} className="coord-related__body">
        <SectionBody
          sysId={sysId}
          section={section}
          timeZone={timeZone}
          showNames={showNames}
          onRetry={onRetry}
        />
        {attached.map((extra) => (
          <Fragment key={extra.key}>
            <hr className="coord-related__divider" />
            <section className="coord-related__attached" aria-label={extra.label}>
              {showNames ? (
                <p
                  className="coord-related__technical coord-related__technical--attached"
                  dir="ltr"
                >
                  {`${extra.technical_label} | ${extra.table}`}
                </p>
              ) : null}
              <SectionBody
                sysId={sysId}
                section={extra}
                timeZone={timeZone}
                showNames={showNames}
                onRetry={onRetry}
              />
            </section>
          </Fragment>
        ))}
      </div>
    </section>
  );
}
