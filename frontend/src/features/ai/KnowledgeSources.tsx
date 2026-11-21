import { useEffect, useId, useRef, useState } from "react";

import grafanaLogo from "@/assets/logos/grafana.svg";
import postgresLogo from "@/assets/logos/postgres.svg";
import serviceNowLogo from "@/assets/logos/servicenow.svg";
import whatsappLogo from "@/assets/logos/whatsapp.svg";

import { ApiError } from "@/api/client";
import { FALLBACK_TIMEZONE, useUiConfig } from "@/api/uiConfig";
import { LinkIcon } from "@/features/changes/icons";
import { shortVersion, sizeText } from "./postgresWords";
import { SourceButton, SourcesDialog } from "./SourcesDialog";
import type { SourceKind } from "./sourcesCatalog";
import {
  useConfirmWhatsAppExport,
  useKnowledgeSources,
  useValidateWhatsAppExport,
} from "@/api/sessions";
import type {
  GrafanaDciSourceState,
  KnowledgeSources,
  PostgresSourceState,
  ServiceNowSourceState,
  SourceStatus,
  WhatsAppSourceState,
} from "@/types/sessions";

/**
 * What CloudVision knows, and how current each source of it is.
 *
 * Every line here is read from the backend's own import and synchronisation
 * records. Nothing is asserted: a source is described as active only when
 * something was actually loaded, and the honest answers - never imported, not
 * configured, not connected - are rendered as plainly as the good ones.
 *
 * That matters most for the DCI dashboard: a green card for a Grafana that was
 * never read would be the one kind of error a reader cannot detect from the
 * screen - they would trust a number that was never loaded. So it says
 * `לא מחובר` until a sync has actually read it - and, when there is an address
 * and a token but no reading yet, says that plainly under it, never `פעיל`.
 *
 * Below the sources, under its own heading, is where the information is kept:
 * CloudVision's own Postgres database. It is not a source of anything - it is
 * the place every source ends up - so it is its own section, with its own mark
 * that opens the category of the window that lists its tables and what they weigh.
 */

export const POPUP_TITLE = "מקורות הידע של CloudVision";

/**
 * The trigger's mark: a database cylinder, as in the reference.
 *
 * Inline SVG rather than `🗄`, which renders as a filing cabinet on Windows, a
 * card index on some Linux fonts, and in the platform's own colours on all of
 * them - none of which is the white-on-navy cylinder the header is meant to
 * show.
 */
function DatabaseIcon() {
  return (
    <svg
      className="knowledge__mark-icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <ellipse cx="12" cy="5.6" rx="7.4" ry="2.9" />
      <path d="M4.6 5.6v12.8c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9V5.6" />
      <path d="M4.6 12c0 1.6 3.3 2.9 7.4 2.9s7.4-1.3 7.4-2.9" />
    </svg>
  );
}

const STATUS_LABELS: Record<SourceStatus, string> = {
  ready: "פעיל",
  empty: "לא יובא עדיין",
  not_configured: "לא מוגדר",
  not_connected: "לא מחובר",
};

/** Day-month-year and a clock, the way the rest of the product writes a time, in `timeZone`. */
function formatMoment(value: string | null, timeZone: string): string | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  const date = when.toLocaleDateString("he-IL", {
    timeZone,
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  const time = when.toLocaleTimeString("he-IL", { timeZone, hour: "2-digit", minute: "2-digit" });
  return `${date} ${time}`;
}

function whatsappDetail(state: WhatsAppSourceState, timeZone: string): string[] {
  if (state.status !== "ready") {
    return ["לא יובא קובץ ייצוא"];
  }
  const lines: string[] = [];
  const through = formatMoment(state.export_contains_through, timeZone);
  const imported = formatMoment(state.imported_at, timeZone);
  // Two dates, because they answer different questions. An export taken on
  // Monday and imported on Friday is stale data freshly loaded, and one line
  // cannot say that.
  lines.push(through ? `מעודכן עד: ${through}` : "היקף ההודעות בייצוא אינו ידוע");
  if (imported) {
    lines.push(`יובא: ${imported}`);
  }
  return lines;
}

function serviceNowDetail(state: ServiceNowSourceState, timeZone: string): string[] {
  if (state.status === "not_configured") {
    return ["לא הוגדר חיבור"];
  }
  const synced = formatMoment(state.last_successful_sync_at, timeZone);
  return synced ? [`סונכרן לאחרונה: ${synced}`] : ["טרם בוצע סנכרון מוצלח"];
}

function grafanaDetail(state: GrafanaDciSourceState, timeZone: string): string[] {
  if (state.status === "ready") {
    const synced = formatMoment(state.last_successful_sync_at, timeZone);
    return synced ? [`סונכרן לאחרונה: ${synced}`] : ["מחובר"];
  }
  // An address and a token, and nothing read yet: the category of the window can already show what
  // Grafana answers, and the card says so rather than "not connected".
  return state.configured ? ["הכתובת והטוקן מוגדרים", "עוד לא נקרא לוח ה-DCI"] : ["לא הוגדר חיבור"];
}

function count(value: number): string {
  return value.toLocaleString("he-IL");
}

function postgresDetail(state: PostgresSourceState): string[] {
  if (state.status !== "ready") {
    return ["לא ניתן לקרוא את מסד הנתונים"];
  }
  // Three short lines, each of one kind of thing: a line that mixes a name, a version, a size and a
  // count wraps in the middle of a figure on a card this narrow, and reads in a jumbled order.
  const lines: string[] = [];
  if (state.database) {
    lines.push(state.database);
  }
  const engine = [
    state.server_version ? `PostgreSQL ${shortVersion(state.server_version)}` : null,
    state.size_bytes !== null ? sizeText(state.size_bytes) : null,
  ].filter((part): part is string => part !== null);
  if (engine.length > 0) {
    lines.push(engine.join(" · "));
  }
  const facts: string[] = [];
  if (state.tables !== null) {
    facts.push(state.tables === 1 ? "טבלה אחת" : `${count(state.tables)} טבלאות`);
  }
  if (state.rows_estimate !== null) {
    facts.push(`כ-${count(state.rows_estimate)} רשומות`);
  }
  if (facts.length > 0) {
    lines.push(facts.join(" · "));
  }
  return lines;
}

interface CardProps {
  name: string;
  /** The source's own brand mark, as a bundled local asset URL. */
  logo: string;
  status: SourceStatus;
  lines: string[];
  /**
   * Where a person can open the source itself, when there is somewhere to open.
   *
   * Absent - the instance is not configured, or the source has no web address,
   * as with a WhatsApp export - the card shows no mark at all. A link to nowhere
   * looks like it should work, which is worse than no link.
   */
  href?: string | null;
  /** What the link says to a screen reader; the icon carries no text. */
  linkLabel?: string;
  /** Another mark beside the name, after the link. ServiceNow's: the requests it was last asked. */
  action?: React.ReactNode;
  /** Rendered under the card. The WhatsApp card's import control. */
  children?: React.ReactNode;
}

function SourceCardRow({
  name,
  logo,
  status,
  lines,
  href,
  linkLabel,
  action,
  children,
}: CardProps) {
  return (
    <li className={`knowledge__card knowledge__card--${status}`}>
      {/*
        The source's own brand mark, from a local file.

        `alt=""` and `aria-hidden`: the source is already named in the text
        beside it, and a screen reader announcing "WhatsApp logo, WhatsApp"
        says it twice. The logo identifies the source visually and makes no
        claim about it - whether it is connected is the dot's job, and the two
        are deliberately separate elements.
      */}
      <img className="knowledge__logo" src={logo} alt="" aria-hidden="true" />
      <span className="knowledge__body">
        <span className="knowledge__name">
          {name}
          {href ? (
            <a
              className="knowledge__link"
              href={href}
              target="_blank"
              // `noopener`: without it the opened tab gets a handle back to this one.
              rel="noopener noreferrer"
              aria-label={linkLabel ?? `פתיחת ${name} בלשונית חדשה`}
              title={linkLabel ?? `פתיחת ${name} בלשונית חדשה`}
            >
              <LinkIcon className="knowledge__link-icon" />
            </a>
          ) : null}
          {action}
        </span>
        {lines.map((line) => (
          <span key={line} className="knowledge__line">
            {line}
          </span>
        ))}
        {children}
      </span>
      <span className={`knowledge__status knowledge__status--${status}`}>
        <span className="knowledge__dot" aria-hidden="true" />
        {STATUS_LABELS[status]}
      </span>
    </li>
  );
}

/**
 * Replacing the WhatsApp export from the browser.
 *
 * The same act as dropping a new `_chat.txt` into `input-export/`, which is
 * what the owner did before this existed - so it replaces exactly that file and
 * the automatic pipeline needs no special case for it.
 *
 * Two things are deliberate in what it reports back. It states how much of the
 * upload was *new*, because a person who has just uploaded a year of
 * conversation needs to see that CloudVision recognised the history rather than
 * re-reading it. And a refusal repeats that nothing changed: the fear when an
 * upload is rejected is that it half-happened.
 *
 * The file input is hidden behind its label rather than styled, because a
 * styled `<input type="file">` is unreliable across browsers while a label
 * pointing at a hidden one is exactly as accessible - it is still the input
 * that receives focus and announces itself.
 */
function WhatsAppImportControl() {
  const inputId = useId();
  const validation = useValidateWhatsAppExport();
  const confirmation = useConfirmWhatsAppExport();
  const input = useRef<HTMLInputElement | null>(null);

  function onChoose(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    // Reset immediately, so choosing the *same* file again still fires a
    // change event. Without it, a retry after a failure silently does nothing.
    event.target.value = "";
    if (file) {
      confirmation.reset();
      validation.mutate(file);
    }
  }

  const candidate = validation.data;
  const result = confirmation.data;
  const busy = validation.isPending || confirmation.isPending;

  // The candidate is spent once it has been confirmed, so the confirmation
  // panel disappears rather than inviting a second identical import.
  const awaiting = candidate && !result && !confirmation.isPending && !candidate.semantics_drift;

  function label() {
    if (validation.isPending) return "בודק את הקובץ…";
    if (confirmation.isPending) return "מייבא…";
    return "ייבוא קובץ ייצוא חדש";
  }

  return (
    <span className="knowledge__import">
      <input
        ref={input}
        id={inputId}
        className="visually-hidden"
        type="file"
        accept=".txt,text/plain"
        onChange={onChoose}
        disabled={busy}
      />
      <label className="knowledge__import-button" htmlFor={inputId}>
        {label()}
      </label>

      {validation.isError || confirmation.isError ? (
        <span className="knowledge__import-note knowledge__import-note--error" role="alert">
          {/* The server's own sentence where there is one, and otherwise a
              message that depends on which half failed - because the two
              halves differ in what a silence can mean. */}
          {validation.isError
            ? stagingFailure(validation.error)
            : promotionFailure(confirmation.error)}
        </span>
      ) : null}

      {/* The interpretation guard. Not a confirmable state: importing under
          changed rules would store the new reading beside the old one rather
          than replacing it, so there is deliberately no button here. */}
      {candidate?.semantics_drift ? (
        <span className="knowledge__import-note knowledge__import-note--error" role="alert">
          {`ההודעות השמורות פוענחו לפי הגדרות אחרות (${candidate.semantics_changed_fields.join(", ")}). ` +
            "הייבוא נעצר ולא שונה דבר."}
        </span>
      ) : null}

      {/* The confirmation step. What the file holds, what would change, and an
          explicit yes - the previous version imported the moment a file was
          chosen, so picking the wrong one in a file dialog replaced the live
          export before anybody could read a word. */}
      {awaiting ? (
        <span className="knowledge__import-confirm" role="status">
          <span className="knowledge__import-note">
            {candidate.already_imported
              ? `הקובץ כבר יובא במלואו (${candidate.messages_in_file} הודעות). אין הודעות חדשות.`
              : `נמצאו ${candidate.messages_new} הודעות חדשות מתוך ${candidate.messages_in_file} בקובץ.`}
          </span>
          <button
            type="button"
            className="knowledge__import-button"
            onClick={() => confirmation.mutate(candidate.token)}
          >
            אישור וייבוא
          </button>
          <button
            type="button"
            className="knowledge__import-cancel"
            onClick={() => validation.reset()}
          >
            ביטול
          </button>
        </span>
      ) : null}

      {result ? (
        <span className="knowledge__import-note" role="status">
          {result.already_imported
            ? "הקובץ כבר יובא במלואו; לא נוספו הודעות."
            : `נוספו ${result.messages_new} הודעות חדשות מתוך ${result.messages_in_file} בקובץ.`}
          {/* Said plainly rather than left to be discovered: the pages that
              read the projection are still showing the previous one, and a
              reader who is not told that concludes the upload lost data. */}
          {result.projected === false ? " העמודים יתעדכנו בהמשך." : null}
          {/* And the truth about the file itself. "The previous file is
              unchanged" must never be printed when it has in fact been
              replaced, nor the reverse. */}
          {result.canonical_replaced === false ? " הקובץ הקודם עדיין הקובץ הפעיל." : null}
        </span>
      ) : null}
    </span>
  );
}

/**
 * The server's own explanation of what happened, or `null` if it sent none.
 *
 * This is the only thing allowed to settle what state the export is in. Every
 * refusal the import route raises says so itself - the file is too large, the
 * interpretation drifted, the candidate is no longer staged, the import
 * succeeded but replacing the canonical file did not - and each of those
 * sentences was written by the code that knows which of them is true.
 *
 * A reply with no JSON body is not evidence of anything. A gateway timing out
 * in front of the application, a proxy returning an HTML error page, a dropped
 * connection: all of those arrive here as an error with nothing in it, and none
 * of them says whether the request ran.
 */
function serverDetail(error: unknown): string | null {
  const body = error instanceof ApiError ? error.body : undefined;
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
  }
  return null;
}

/**
 * Validation failed. Nothing can have been replaced, so say so.
 *
 * Validation writes the uploaded bytes to a staging file named after their own
 * digest and reads them back. It never touches the canonical export, and it
 * never imports - which is what makes "nothing changed" safe to print here even
 * when the response was lost entirely.
 */
function stagingFailure(error: unknown): string {
  return serverDetail(error) ?? "בדיקת הקובץ נכשלה. הקובץ הקודם לא שונה.";
}

/**
 * Confirmation failed, or its answer never arrived - which are not the same.
 *
 * Confirmation is the mutating half: it imports, publishes and replaces the
 * canonical export. When the reply is lost, the browser knows the request was
 * sent and nothing more. The server may have promoted the new file and died on
 * the way back; it may equally never have started.
 *
 * The previous wording printed "the previous file was not changed" for every
 * failure, which in exactly that case is a false statement about a replacement
 * that already happened - and the reader, told their upload did nothing, uploads
 * again or goes looking for data they believe was lost. An independent review
 * reproduced it. So an unconfirmed outcome is reported as unconfirmed, with the
 * two things a reader can actually do about it.
 */
function promotionFailure(error: unknown): string {
  return (
    serverDetail(error) ??
    "הבקשה נשלחה אך לא התקבל אישור על מצב הייבוא הסופי. ייתכן שהקובץ כבר הוחלף " +
      "וייתכן שלא. רעננו את העמוד ובדקו את מצב מקורות הידע לפני ניסיון נוסף."
  );
}

/**
 * The source cards, and under them the place the information is kept.
 *
 * Its own component so that where a source *lives* is read only while the popup
 * is open. The button is on every page and asks for nothing until it is used -
 * a status panel nobody looked at should not be a request on every page load -
 * and the address is the one thing here that is not part of the status. In the
 * running application it costs nothing either way: the shell has already asked
 * for the configuration, and the answer is cached.
 */
function SourceCards({
  data,
  onOpenQueries,
}: {
  data: KnowledgeSources;
  onOpenQueries: (source: SourceKind) => void;
}) {
  const { data: config } = useUiConfig();
  const timeZone = config?.timezone ?? FALLBACK_TIMEZONE;
  const storageId = useId();

  return (
    <>
      <ul className="knowledge__cards">
        <SourceCardRow
          name="WhatsApp"
          logo={whatsappLogo}
          status={data.whatsapp.status}
          lines={whatsappDetail(data.whatsapp, timeZone)}
        >
          <WhatsAppImportControl />
        </SourceCardRow>
        <SourceCardRow
          name="ServiceNow"
          logo={serviceNowLogo}
          status={data.servicenow.status}
          lines={serviceNowDetail(data.servicenow, timeZone)}
          href={config?.servicenow_base_url}
          linkLabel="פתיחת ServiceNow בלשונית חדשה"
          // Not offered where nothing is configured: there is no request to show, and a mark that
          // opens an empty window looks like it should have worked.
          action={
            data.servicenow.status === "not_configured" ? null : (
              <SourceButton source="servicenow" onOpen={() => onOpenQueries("servicenow")} />
            )
          }
        />
        <SourceCardRow
          name="Grafana DCI Dashboard"
          logo={grafanaLogo}
          status={data.grafana_dci.status}
          lines={grafanaDetail(data.grafana_dci, timeZone)}
          href={config?.grafana_dashboard_url}
          linkLabel="פתיחת לוח ה-DCI ב-Grafana בלשונית חדשה"
          // Always offered, unlike ServiceNow's: where Grafana is not set up the category is the
          // place that says what to write and where, and what has been recorded so far.
          action={<SourceButton source="grafana" onOpen={() => onOpenQueries("grafana")} />}
        />
      </ul>

      {/* Not drawn by a backend that does not report its database: a card that says "not connected"
          about a database the page is itself running on would be the one false thing on it. */}
      {data.postgres ? (
        <>
          <h3 className="knowledge__subtitle" id={storageId}>
            שמירת המידע של CloudVision
          </h3>
          <ul className="knowledge__cards" aria-labelledby={storageId}>
            <SourceCardRow
              name="Postgres DB"
              logo={postgresLogo}
              status={data.postgres.status}
              lines={postgresDetail(data.postgres)}
              action={<SourceButton source="postgres" onOpen={() => onOpenQueries("postgres")} />}
            />
          </ul>
        </>
      ) : null}
    </>
  );
}

/**
 * The database icon in the header, and the popup it opens.
 *
 * Escape closes it and focus returns to the button, so a keyboard user is not
 * left somewhere they cannot see.
 */
export function KnowledgeSourcesButton() {
  const [open, setOpen] = useState(false);
  // The category of the sources window that is open, if the window is.
  const [queriesOpen, setQueriesOpen] = useState<SourceKind | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const titleId = useId();

  // Fetched only once it has been opened. A status panel nobody looked at
  // should not be a request on every page load.
  const sources = useKnowledgeSources(open);

  useEffect(() => {
    // While the requests window is open the popup leaves its listeners alone: that window is a
    // modal drawn outside the popup, so a click in it would read as "outside" and close the popup
    // - and the window with it, since it belongs to this component - and Escape, which the modal
    // owns, would close both instead of just the window.
    if (!open || queriesOpen !== null) {
      return;
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        trigger.current?.focus();
      }
    }
    function onPointerDown(event: MouseEvent) {
      const target = event.target as Node;
      if (panel.current?.contains(target) || trigger.current?.contains(target)) {
        return;
      }
      setOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onPointerDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onPointerDown);
    };
  }, [open, queriesOpen]);

  const data = sources.data;

  return (
    <div className="knowledge">
      <button
        ref={trigger}
        type="button"
        className="knowledge__trigger"
        aria-label={POPUP_TITLE}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((current) => !current)}
      >
        <DatabaseIcon />
      </button>

      {open ? (
        <div
          ref={panel}
          className="knowledge__panel"
          role="dialog"
          aria-modal="false"
          aria-labelledby={titleId}
        >
          <h2 id={titleId} className="knowledge__title">
            {POPUP_TITLE}
          </h2>

          {sources.isError ? (
            <p className="knowledge__note" role="status">
              לא ניתן לטעון את מצב המקורות.
            </p>
          ) : null}

          {!data && !sources.isError ? (
            <p className="knowledge__note" role="status">
              טוען…
            </p>
          ) : null}

          {data ? <SourceCards data={data} onOpenQueries={setQueriesOpen} /> : null}
        </div>
      ) : null}

      {queriesOpen !== null ? (
        <SourcesDialog initialSource={queriesOpen} onClose={() => setQueriesOpen(null)} />
      ) : null}
    </div>
  );
}
