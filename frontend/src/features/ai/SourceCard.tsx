import { useState } from "react";

import type { AssistantSource } from "@/types/assistant";
import { EVIDENCE_EXACT_RECORD, EVIDENCE_STRUCTURED } from "@/types/assistant";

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

const TABLE_LABELS: Record<string, string> = {
  change_request: "שינוי",
  incident: "תקלה",
  problem: "בעיה",
  sc_req_item: "בקשה",
};

function formatTimestamp(value?: string | null): string | null {
  if (!value) {
    return null;
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString("he-IL", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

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

export function SourceCard({ source }: { source: AssistantSource }) {
  const [expanded, setExpanded] = useState(false);
  const structured = source.evidence_type === EVIDENCE_STRUCTURED;
  const kindLabel = ROLE_LABELS[source.evidence_type] ?? "מקור";
  const table = source.source_table
    ? (TABLE_LABELS[source.source_table] ?? source.source_table)
    : null;
  const timestamp = formatTimestamp(source.source_timestamp);
  const team = teamLabel(source);
  const detailId = `source-detail-${source.evidence_id}`;

  return (
    <li className="source-card">
      <button
        type="button"
        className="source-card__summary"
        onClick={() => setExpanded((open) => !open)}
        aria-expanded={expanded}
        aria-controls={detailId}
      >
        <span className="source-card__id">{source.evidence_id}</span>
        <span className="source-card__kind">{kindLabel}</span>
        {table ? <span className="source-card__table">{table}</span> : null}
        {source.source_reference ? (
          // Technical identifiers stay left-to-right inside the RTL line.
          <span className="technical" dir="ltr">
            {source.source_reference}
          </span>
        ) : null}
        {structured && source.value !== undefined && source.value !== null ? (
          <span className="source-card__value">{String(source.value)}</span>
        ) : null}
        <span className="source-card__chevron" aria-hidden="true">
          {expanded ? "▾" : "◂"}
        </span>
      </button>

      {source.title ? <p className="source-card__title">{source.title}</p> : null}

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
          {structured ? (
            <>
              <dt>נספרו</dt>
              <dd>{source.contributing_count ?? 0}</dd>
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
        </dl>
      </div>
    </li>
  );
}
