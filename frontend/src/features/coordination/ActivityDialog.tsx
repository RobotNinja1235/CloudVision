import { useId, useState } from "react";

import { useActivityDetail, useRelatedSection } from "@/api/coordination";
import { ModalDialog } from "@/components/ModalDialog";
import { buildServiceNowRecordUrl } from "@/features/changes/serviceNowLinks";
import type {
  ActivityDetail,
  FieldValue,
  LiveForm,
  RelatedSection,
  SectionDescriptor,
} from "@/types/coordination";

import { NO_TEAM_LABEL, paletteFor } from "./teamPalette";
import { displayValue, formatDuration, formatInstant } from "./text";

/**
 * The record behind a card, in a centred modal over the board.
 *
 * The board stays exactly as it was underneath - range, selection and scroll -
 * because the meeting returns to it the moment this closes.
 *
 * Three layers, each with its own state, so one failing never blanks another:
 *
 * 1. the **summary**, from CloudVision's mirror - always there, because the
 *    board already had it;
 * 2. the **form**, read live from ServiceNow and laid out as the instance lays
 *    it out: the narrative up top, everything else behind a disclosure;
 * 3. the **six related sections**, each its own request with its own loading,
 *    empty, denied, unavailable and failed states.
 *
 * Source text is rendered as text. The server reduces any markup to plain text
 * before it gets here, and nothing is inserted as HTML.
 */

const STATE_TONE: Record<number, string> = {
  [-5]: "open",
  [-2]: "waiting",
  [-3]: "waiting",
  [-1]: "active",
  3: "done",
  4: "cancelled",
};

/** Fields the summary or the narrative already shows; not repeated below. */
const PRESENTED = new Set([
  "number",
  "short_description",
  "start_date",
  "end_date",
  "assignment_group",
  "business_service",
  "u_state",
  "u_type",
  "u_duration",
  "risk",
  "impact",
  "assigned_to",
  "description",
  "implementation_plan",
  "test_plan",
  "backout_plan",
]);

const EXCLUSION_REASONS: Record<string, string> = {
  activity_stream: "זרם פעילות",
  secret: "שדה סודי",
  dot_walked: "שדה מטבלה מקושרת",
  not_in_dictionary: "לא מוגדר במילון הנתונים",
};

const EMPTY = "לא הוזן";

function Value({ text, ltr = false }: { text: string | null; ltr?: boolean }) {
  if (text === null || text === "")
    return <span className="coord-value coord-value--empty">{EMPTY}</span>;
  return (
    <span className="coord-value" dir={ltr ? "ltr" : "auto"}>
      {text}
    </span>
  );
}

// --- summary ---------------------------------------------------------------------

function SummaryGrid({ detail, timeZone }: { detail: ActivityDetail; timeZone: string }) {
  const { summary, form } = detail;
  const live = form.state === "loaded";
  const liveText = (field: FieldValue | null) =>
    live && field ? displayValue(field, timeZone) : null;
  const unavailable = live ? null : "לא ניתן לטעון כעת";
  const tone = summary.u_state === null ? "unknown" : (STATE_TONE[summary.u_state] ?? "unknown");
  const palette = paletteFor(summary.team);

  const items: { label: string; content: React.ReactNode }[] = [
    { label: "מספר הרשומה", content: <Value text={summary.number} ltr /> },
    {
      label: "תאריך התחלה",
      content: <Value text={formatInstant(summary.planned_start, timeZone)} ltr />,
    },
    {
      label: "תאריך סיום",
      content: <Value text={formatInstant(summary.planned_end, timeZone)} ltr />,
    },
    { label: "שירות", content: <Value text={summary.service} /> },
    {
      label: "צוות אחראי",
      content: (
        <span className="coord-team">
          <span
            className="coord-team__dot"
            style={{ background: palette.accent }}
            aria-hidden="true"
          />
          <Value text={summary.team ?? NO_TEAM_LABEL} />
        </span>
      ),
    },
    {
      label: "אחראי",
      content: <Value text={liveText(form.assigned_to) ?? (live ? null : unavailable)} />,
    },
    {
      label: "מצב",
      content: (
        <span className={`coord-state coord-state--${tone}`}>
          {summary.state_label ?? "מצב לא ידוע"}
        </span>
      ),
    },
    {
      label: "סיכון",
      content:
        live && form.risk?.display ? (
          <span className="coord-risk">{form.risk.display}</span>
        ) : (
          <Value text={live ? null : unavailable} />
        ),
    },
    {
      label: "השפעה",
      content: <Value text={liveText(form.impact) ?? (live ? null : unavailable)} />,
    },
    { label: "סוג פעילות", content: <Value text={summary.type_label} /> },
    {
      label: "משך מתוכנן",
      content: (
        <Value
          text={
            summary.planned_duration_seconds === null
              ? null
              : formatDuration(summary.planned_duration_seconds)
          }
        />
      ),
    },
    {
      label: "ביצוע בפועל",
      content: (
        <Value
          ltr
          text={
            summary.actual_start
              ? `${formatInstant(summary.actual_start, timeZone)} – ${formatInstant(summary.actual_end, timeZone) ?? "…"}`
              : null
          }
        />
      ),
    },
  ];

  return (
    <dl className="coord-summary">
      {items.map((item) => (
        <div key={item.label} className="coord-summary__item">
          <dt>{item.label}</dt>
          <dd>{item.content}</dd>
        </div>
      ))}
    </dl>
  );
}

// --- form ------------------------------------------------------------------------

const FORM_MESSAGES: Record<Exclude<LiveForm["state"], "loaded">, string> = {
  not_configured: "חיבור ל-ServiceNow לא הוגדר, ולכן מוצג רק הסיכום השמור ב-CloudVision.",
  forbidden: "אין הרשאה להצגת המידע",
  not_found: "הרשומה לא נמצאה ב-ServiceNow",
  error: "לא ניתן לטעון כעת את פרטי הטופס מ-ServiceNow",
};

function FormBlock({
  form,
  timeZone,
  onRetry,
}: {
  form: LiveForm;
  timeZone: string;
  onRetry: () => void;
}) {
  if (form.state !== "loaded") {
    return (
      <div className="coord-note" role={form.state === "error" ? "alert" : undefined}>
        <p>{FORM_MESSAGES[form.state]}</p>
        {form.state === "error" ? (
          <button type="button" className="coord-link-button" onClick={onRetry}>
            נסה שוב
          </button>
        ) : null}
      </div>
    );
  }

  const remaining = form.sections
    .map((section) => ({
      ...section,
      fields: section.fields.filter((f) => !PRESENTED.has(f.name)),
    }))
    .filter((section) => section.fields.length > 0);

  return (
    <>
      {form.narrative.length > 0 ? (
        <div className="coord-narrative">
          {form.narrative.map((field) => (
            <section key={field.name} className="coord-narrative__item" aria-label={field.label}>
              <h3>{field.label}</h3>
              <p dir="auto">{displayValue(field, timeZone) ?? EMPTY}</p>
            </section>
          ))}
        </div>
      ) : null}

      {remaining.length > 0 || form.excluded.length > 0 ? (
        <details className="coord-form-details">
          <summary>פרטים נוספים מטופס ServiceNow</summary>
          {remaining.map((section) => (
            <section key={section.caption || "main"} className="coord-form-section">
              <h3>{section.caption || "פרטי הפעילות"}</h3>
              <dl>
                {section.fields.map((field) => (
                  <div key={field.name}>
                    <dt dir="auto">{field.label}</dt>
                    <dd>
                      <Value text={displayValue(field, timeZone)} />
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
          {form.excluded.length > 0 ? (
            <p className="coord-form-excluded">
              {"שדות מהטופס שאינם מוצגים: "}
              {form.excluded.map((entry, index) => (
                <span key={entry.name}>
                  {index > 0 ? ", " : ""}
                  <bdi dir="ltr">{entry.name}</bdi> (
                  {EXCLUSION_REASONS[entry.reason] ?? entry.reason})
                </span>
              ))}
            </p>
          ) : null}
        </details>
      ) : null}
    </>
  );
}

// --- related sections -------------------------------------------------------------

const SECTION_MESSAGES: Record<Exclude<RelatedSection["state"], "loaded">, string> = {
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

function RelatedPanel({
  sysId,
  section,
  timeZone,
}: {
  sysId: string;
  section: SectionDescriptor;
  timeZone: string;
}) {
  const [open, setOpen] = useState(true);
  const bodyId = useId();
  const query = useRelatedSection(sysId, section.key);
  const pages = query.data?.pages ?? [];
  const first = pages[0];
  const rows = pages.flatMap((page) => page.rows);

  let body: React.ReactNode;
  if (query.isPending) {
    body = (
      <div className="coord-related__state" role="status">
        <span className="visually-hidden">טוען…</span>
        <span className="skeleton coord-skeleton-row" />
        <span className="skeleton coord-skeleton-row coord-skeleton-row--short" />
      </div>
    );
  } else if (query.isError || !first) {
    body = (
      <div className="coord-related__state coord-related__state--error" role="alert">
        <span>לא ניתן לטעון כעת</span>
        <button type="button" className="coord-link-button" onClick={() => void query.refetch()}>
          נסה שוב
        </button>
      </div>
    );
  } else if (first.state !== "loaded") {
    body = (
      <div
        className={`coord-related__state coord-related__state--${first.state}`}
        role={first.state === "error" ? "alert" : undefined}
      >
        <span>{SECTION_MESSAGES[first.state]}</span>
        {first.state === "error" ? (
          <button type="button" className="coord-link-button" onClick={() => void query.refetch()}>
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
                {first.columns.map((column) => (
                  <th key={column.name} scope="col" dir="auto">
                    {column.label}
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
        {query.hasNextPage || query.isFetchNextPageError ? (
          <div className="coord-related__footer">
            {query.hasNextPage ? (
              <button
                type="button"
                className="coord-link-button"
                disabled={query.isFetchingNextPage}
                onClick={() => void query.fetchNextPage()}
              >
                טען עוד
              </button>
            ) : null}
            {query.isFetchNextPageError ? <span role="alert">טעינת ההמשך נכשלה</span> : null}
          </div>
        ) : null}
      </>
    );
  }

  // The count lives in the header: "3 of 3" costs no extra row, and "50 of
  // 140" says plainly that more exists before anyone scrolls to the end.
  const count =
    first?.state === "loaded" && rows.length > 0
      ? first.total !== null && first.total !== rows.length
        ? `מוצגות ${rows.length} מתוך ${first.total} שורות`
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

// --- the dialog --------------------------------------------------------------------

function ExternalIcon() {
  return (
    <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
      <path
        d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

export interface ActivityDialogProps {
  sysId: string;
  timeZone: string;
  serviceNowBaseUrl: string | null;
  /** The board's summary for this record, shown while the detail loads. */
  fallbackTitle: string | null;
  onClose: () => void;
}

export function ActivityDialog({
  sysId,
  timeZone,
  serviceNowBaseUrl,
  fallbackTitle,
  onClose,
}: ActivityDialogProps) {
  const titleId = useId();
  const detail = useActivityDetail(sysId);
  // Only ever this record's data: the query is keyed by identity, so a late
  // answer for another record cannot land here.
  const data = detail.data?.summary.sys_id === sysId ? detail.data : undefined;
  const title = data?.summary.title ?? fallbackTitle ?? "פעילות";
  const link = buildServiceNowRecordUrl(serviceNowBaseUrl, sysId);
  const tone =
    data?.summary.u_state === undefined || data?.summary.u_state === null
      ? "unknown"
      : (STATE_TONE[data.summary.u_state] ?? "unknown");

  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="coord-dialog">
      <header className="coord-dialog__header">
        <h2 id={titleId} className="coord-dialog__title" tabIndex={-1} dir="auto">
          {title}
        </h2>
        <div className="coord-dialog__actions">
          {data ? (
            <span className={`coord-state coord-state--${tone}`}>
              {data.summary.state_label ?? "מצב לא ידוע"}
            </span>
          ) : null}
          <button
            type="button"
            className="coord-dialog__close"
            aria-label="סגירה"
            onClick={onClose}
          >
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">
              <path
                d="M6 6l12 12M18 6L6 18"
                stroke="currentColor"
                strokeWidth="2.2"
                strokeLinecap="round"
              />
            </svg>
          </button>
        </div>
      </header>

      <div className="coord-dialog__body">
        {detail.isPending ? (
          <div className="coord-note" role="status">
            <span className="visually-hidden">טוען את פרטי הפעילות…</span>
            <span className="skeleton coord-skeleton-row" />
            <span className="skeleton coord-skeleton-row" />
            <span className="skeleton coord-skeleton-row coord-skeleton-row--short" />
          </div>
        ) : null}
        {detail.isError ? (
          <div className="coord-note" role="alert">
            <p>
              {(detail.error as { status?: number })?.status === 404
                ? "הפעילות אינה זמינה עוד"
                : "טעינת פרטי הפעילות נכשלה"}
            </p>
            <button
              type="button"
              className="coord-link-button"
              onClick={() => void detail.refetch()}
            >
              נסה שוב
            </button>
          </div>
        ) : null}
        {data ? (
          <>
            {data.form.schedule_changed ? (
              <p className="coord-freshness" role="note">
                מועדי הפעילות עודכנו ב-ServiceNow לאחר הסנכרון האחרון; הלוח יתעדכן בסנכרון הבא.
              </p>
            ) : null}
            <SummaryGrid detail={data} timeZone={timeZone} />
            <FormBlock form={data.form} timeZone={timeZone} onRetry={() => void detail.refetch()} />
            <div className="coord-related-grid">
              {data.related_sections.map((section) => (
                <RelatedPanel
                  key={section.key}
                  sysId={sysId}
                  section={section}
                  timeZone={timeZone}
                />
              ))}
            </div>
          </>
        ) : null}
      </div>

      <footer className="coord-dialog__footer">
        {link ? (
          <a className="coord-source-link" href={link} target="_blank" rel="noopener noreferrer">
            <ExternalIcon />
            <span>פתיחת הפעילות ב־ServiceNow</span>
          </a>
        ) : (
          <span className="coord-source-link coord-source-link--unavailable">
            קישור ל-ServiceNow אינו זמין: לא הוגדר מופע ServiceNow
          </span>
        )}
      </footer>
    </ModalDialog>
  );
}
