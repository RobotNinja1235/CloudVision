import { useState } from "react";

import { FALLBACK_TIMEZONE } from "@/api/uiConfig";
import { bidiDir } from "@/components/bidi";
import type { AssistantSource } from "@/types/assistant";
import { EVIDENCE_EXACT_RECORD, EVIDENCE_STRUCTURED } from "@/types/assistant";

import { BookIcon, ChevronIcon, DatabaseIcon, DocumentIcon } from "./icons";

/**
 * One piece of evidence, presented so the answer can be checked.
 *
 * The card is collapsed by default and expands to the detail underneath. That
 * split matters: an operator reading an answer wants the record number, and an
 * operator *doubting* an answer wants the generation and the excerpt. Showing
 * both at once makes the common case noisy and the rare case no easier.
 *
 * Nothing here is written by the model. Every field comes from the backend's
 * own evidence package, which is the property that makes a citation worth
 * anything.
 */

const ROLE_LABELS: Record<string, string> = {
  [EVIDENCE_STRUCTURED]: "תוצאת מסד נתונים",
  [EVIDENCE_EXACT_RECORD]: "רשומה מזוהה",
  semantic: "רשומה",
};

/**
 * What each dataset is called.
 *
 * Match the current dashboard vocabulary: incident = טיקט, problem = תקלה.
 * The assistant must route the same words to the same tables.
 */
const TABLE_LABELS: Record<string, string> = {
  change_request: "פעילות",
  incident: "טיקט",
  problem: "תקלה",
  sc_req_item: "בקשה",
  conversation_groups: "שיחה",
  cloud_service_profile: "שירות",
  customer_profile: "לקוח",
  customer_system_profile: "מערכת לקוח",
  knowledge_document: "מסמך ידע",
};

/**
 * Where the evidence came from, which is a different question from what it is.
 *
 * A reader deciding how much weight a citation carries needs to know whether
 * they are looking at this company's own records or at a reference page about a
 * technology. The two read almost identically once excerpted - both are prose
 * about PostgreSQL - and only this label separates them.
 *
 * `general_knowledge` is deliberately the odd one out: it explains how a
 * technology works and says nothing about this deployment. The retrieval layer
 * already orders it behind company evidence; the badge is what makes that
 * visible to whoever is reading.
 */
const ORIGIN_LABELS: Record<string, string> = {
  servicenow: "ServiceNow",
  whatsapp: "וואטסאפ",
  company_knowledge: "ידע ארגוני",
  general_knowledge: "ידע כללי",
};

const GENERAL_KNOWLEDGE = "general_knowledge";

function formatTimestamp(value: string | null | undefined, timeZone: string): string | null {
  if (!value) {
    return null;
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString("he-IL", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

/**
 * The headline value, when a structured result has one that is a value.
 *
 * `String(source.value)` was applied to everything, and a listing's value is an
 * array of row objects — so a question that returned records displayed the
 * string `[object Object]` where its answer should have been. A count has a
 * headline; a list and a lookup have rows, and those are rendered as rows.
 */
function scalarOf(source: AssistantSource): string | null {
  const value = source.value;
  if (value === undefined || value === null) {
    return null;
  }
  if (typeof value === "number" || typeof value === "string" || typeof value === "boolean") {
    return String(value);
  }
  return null;
}

/** The rows a listing or a lookup returned, when it returned any. */
function rowsOf(source: AssistantSource): Record<string, unknown>[] {
  const value = source.value;
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(
    (row): row is Record<string, unknown> => typeof row === "object" && row !== null,
  );
}

/** A grouped breakdown, which arrives as a plain key-to-count object. */
function groupsOf(source: AssistantSource): [string, number][] {
  const value = source.value;
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return [];
  }
  return Object.entries(value as Record<string, unknown>)
    .filter((entry): entry is [string, number] => typeof entry[1] === "number")
    .sort((left, right) => right[1] - left[1]);
}

/** How many rows a card shows before it stops. A card is not a report. */
const MAX_CARD_ROWS = 10;

function teamLabel(source: AssistantSource): string | null {
  const metadata = source.metadata ?? {};
  for (const key of ["team", "assignment_group", "team_name"]) {
    const value = metadata[key];
    if (typeof value === "string" && value.trim().length > 0) {
      return value;
    }
  }
  return null;
}

export function SourceCard({
  source,
  timeZone = FALLBACK_TIMEZONE,
}: {
  source: AssistantSource;
  /** The zone the source's instant is written in: the application's, never the reader's. */
  timeZone?: string;
}) {
  const [expanded, setExpanded] = useState(false);
  const structured = source.evidence_type === EVIDENCE_STRUCTURED;
  const kindLabel = ROLE_LABELS[source.evidence_type] ?? "מקור";
  const table = source.source_table
    ? (TABLE_LABELS[source.source_table] ?? source.source_table)
    : null;
  const origin = source.source_kind ? (ORIGIN_LABELS[source.source_kind] ?? null) : null;
  const reference = source.source_reference?.trim() || null;
  const referenceUrl =
    source.source_kind === GENERAL_KNOWLEDGE &&
    typeof source.metadata?.reference_url === "string" &&
    /^https:\/\/[^\s@]+$/i.test(source.metadata.reference_url)
      ? source.metadata.reference_url
      : null;
  // Built from the parts rather than printed as one string, so the record
  // number can carry its own direction: "CHG0012345" inside an RTL line is
  // reordered by the bidirectional algorithm into something meaningless.
  //
  // The backend's label is the fallback, for a card that has no parts to build
  // from - a structured fact has no origin and no number, and its label names
  // the query that produced it. An evidence token is never a human heading.
  const fallbackHeading =
    source.display_label?.trim() || (structured ? "חישוב מהמסד" : "מקור מידע");
  const timestamp = formatTimestamp(source.source_timestamp, timeZone);
  const team = teamLabel(source);
  const detailId = `source-detail-${source.evidence_id}`;
  const scalarValue = structured ? scalarOf(source) : null;
  const rows = structured ? rowsOf(source) : [];
  const groups = structured ? groupsOf(source) : [];

  return (
    <li className="source-card">
      <button
        type="button"
        className="source-card__summary"
        onClick={() => setExpanded((open) => !open)}
        aria-expanded={expanded}
        aria-controls={detailId}
      >
        <span className="source-card__icon" aria-hidden="true">
          {structured ? (
            <DatabaseIcon />
          ) : source.source_kind === GENERAL_KNOWLEDGE ? (
            <BookIcon />
          ) : (
            <DocumentIcon />
          )}
        </span>
        <span
          className={
            source.source_kind === GENERAL_KNOWLEDGE
              ? "source-card__origin source-card__origin--general"
              : "source-card__origin"
          }
        >
          {origin || reference ? (
            <>
              {origin}
              {origin && reference ? " · " : null}
              {reference ? (
                // Technical identifiers stay left-to-right inside the RTL line. A reference
                // written in Hebrew - the title of a library article - is a phrase, not an
                // identifier, and is read like the rest of the line.
                /[א-ת]/.test(reference) ? (
                  <span>{reference}</span>
                ) : (
                  <span className="technical" dir="ltr">
                    {reference}
                  </span>
                )
              ) : null}
            </>
          ) : (
            fallbackHeading
          )}
        </span>
        <span className="source-card__kind">{kindLabel}</span>
        {table ? <span className="source-card__table">{table}</span> : null}
        {structured && scalarValue !== null ? (
          <span className="source-card__value">{scalarValue}</span>
        ) : null}
        <span
          className={
            expanded ? "source-card__chevron source-card__chevron--open" : "source-card__chevron"
          }
          aria-hidden="true"
        >
          <ChevronIcon />
        </span>
      </button>

      {source.title ? <p className="source-card__title">{source.title}</p> : null}

      {/* Records and breakdowns, rendered as what they are. These used to be
          stringified into `[object Object]`, which told a reader nothing and
          hid the answer they had asked for. Bounded, because a source card is
          a check on the answer rather than a report. */}
      {rows.length > 0 ? (
        <ul className="source-card__rows">
          {rows.slice(0, MAX_CARD_ROWS).map((row, index) => (
            <li key={String(row.sys_id ?? row.number ?? index)} className="source-card__row">
              <span className="technical" dir="ltr">
                {String(row.number ?? row.name ?? row.sys_id ?? "")}
              </span>
              {typeof row.short_description === "string" && row.short_description ? (
                <span className="source-card__row-text" dir={bidiDir(row.short_description)}>
                  {row.short_description}
                </span>
              ) : null}
            </li>
          ))}
          {rows.length > MAX_CARD_ROWS ? (
            <li className="source-card__row source-card__row--more">
              ועוד {rows.length - MAX_CARD_ROWS} רשומות
            </li>
          ) : null}
        </ul>
      ) : null}

      {rows.length === 0 && groups.length > 0 ? (
        <ul className="source-card__rows">
          {groups.slice(0, MAX_CARD_ROWS).map(([key, count]) => (
            <li key={key} className="source-card__row">
              <span className="source-card__row-text">{key || "(ללא ערך)"}</span>
              <span className="source-card__value">{count}</span>
            </li>
          ))}
        </ul>
      ) : null}

      <div id={detailId} className="source-card__detail" hidden={!expanded}>
        <dl className="source-card__facts">
          {timestamp ? (
            <>
              <dt>עודכן</dt>
              <dd>{timestamp}</dd>
            </>
          ) : null}
          {team ? (
            <>
              <dt>צוות</dt>
              <dd>{team}</dd>
            </>
          ) : null}
          {/* Only when the number is actually there. A historical citation
              written before the full payload was persisted has no contributing
              count, and rendering `0` for it would turn "not recorded" into
              "none found" - a different claim, and a wrong one. */}
          {structured && source.contributing_count != null ? (
            <>
              <dt>נספרו</dt>
              <dd>{source.contributing_count}</dd>
            </>
          ) : null}
          {structured && source.time_range?.label ? (
            <>
              <dt>טווח זמן</dt>
              <dd>{source.time_range.label}</dd>
            </>
          ) : null}
          {source.source_identity ? (
            <>
              <dt>מזהה מקור</dt>
              <dd className="technical" dir="ltr">
                {source.source_identity}
              </dd>
            </>
          ) : null}
          {source.search_generation_id != null ? (
            <>
              <dt>דור אינדקס</dt>
              <dd className="technical" dir="ltr">
                {source.search_generation_id}
              </dd>
            </>
          ) : null}
          {referenceUrl ? (
            <>
              <dt>מקור טכני</dt>
              <dd>
                <a href={referenceUrl} target="_blank" rel="noopener noreferrer">
                  {typeof source.metadata?.reference_title === "string"
                    ? source.metadata.reference_title
                    : "מסמך המקור"}
                </a>
              </dd>
            </>
          ) : null}
        </dl>
      </div>
    </li>
  );
}
