import { useEffect, useId, useRef, useState } from "react";

import grafanaLogo from "@/assets/logos/grafana.svg";
import serviceNowLogo from "@/assets/logos/servicenow.svg";
import whatsappLogo from "@/assets/logos/whatsapp.svg";

import { useKnowledgeSources } from "@/api/sessions";
import type {
  GrafanaDciSourceState,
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
 * That matters most for the DCI dashboard. CloudVision has no ingestion path
 * for it yet, so it says `לא מחובר`. A green card there would be the one kind
 * of error a reader cannot detect from the screen: they would trust a number
 * that was never loaded.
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

/** Day-month-year and a clock, the way the rest of the product writes a time. */
function formatMoment(value: string | null): string | null {
  if (!value) {
    return null;
  }
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) {
    return null;
  }
  const date = when.toLocaleDateString("he-IL", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
  const time = when.toLocaleTimeString("he-IL", { hour: "2-digit", minute: "2-digit" });
  return `${date} ${time}`;
}

function whatsappDetail(state: WhatsAppSourceState): string[] {
  if (state.status !== "ready") {
    return ["לא יובא קובץ ייצוא"];
  }
  const lines: string[] = [];
  const through = formatMoment(state.export_contains_through);
  const imported = formatMoment(state.imported_at);
  // Two dates, because they answer different questions. An export taken on
  // Monday and imported on Friday is stale data freshly loaded, and one line
  // cannot say that.
  lines.push(through ? `מעודכן עד: ${through}` : "היקף ההודעות בייצוא אינו ידוע");
  if (imported) {
    lines.push(`יובא: ${imported}`);
  }
  return lines;
}

function serviceNowDetail(state: ServiceNowSourceState): string[] {
  if (state.status === "not_configured") {
    return ["לא הוגדר חיבור"];
  }
  const synced = formatMoment(state.last_successful_sync_at);
  return synced ? [`סונכרן לאחרונה: ${synced}`] : ["טרם בוצע סנכרון מוצלח"];
}

function grafanaDetail(state: GrafanaDciSourceState): string[] {
  if (state.status === "ready") {
    const synced = formatMoment(state.last_successful_sync_at);
    return synced ? [`סונכרן לאחרונה: ${synced}`] : ["מחובר"];
  }
  return ["טרם הוטמע כמקור נתונים"];
}

interface CardProps {
  name: string;
  /** The source's own brand mark, as a bundled local asset URL. */
  logo: string;
  status: SourceStatus;
  lines: string[];
}

function SourceCardRow({ name, logo, status, lines }: CardProps) {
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
        <span className="knowledge__name">{name}</span>
        {lines.map((line) => (
          <span key={line} className="knowledge__line">
            {line}
          </span>
        ))}
      </span>
      <span className={`knowledge__status knowledge__status--${status}`}>
        <span className="knowledge__dot" aria-hidden="true" />
        {STATUS_LABELS[status]}
      </span>
    </li>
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
  const trigger = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const titleId = useId();

  // Fetched only once it has been opened. A status panel nobody looked at
  // should not be a request on every page load.
  const sources = useKnowledgeSources(open);

  useEffect(() => {
    if (!open) {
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
  }, [open]);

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
              לא הצלחתי לטעון את מצב המקורות.
            </p>
          ) : null}

          {!data && !sources.isError ? (
            <p className="knowledge__note" role="status">
              טוען…
            </p>
          ) : null}

          {data ? (
            <ul className="knowledge__cards">
              <SourceCardRow
                name="Whatsapp"
                logo={whatsappLogo}
                status={data.whatsapp.status}
                lines={whatsappDetail(data.whatsapp)}
              />
              <SourceCardRow
                name="ServiceNow"
                logo={serviceNowLogo}
                status={data.servicenow.status}
                lines={serviceNowDetail(data.servicenow)}
              />
              <SourceCardRow
                name="Grafana DCI Dashboard"
                logo={grafanaLogo}
                status={data.grafana_dci.status}
                lines={grafanaDetail(data.grafana_dci)}
              />
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
