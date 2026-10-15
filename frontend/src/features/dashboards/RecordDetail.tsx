import { useId, type ReactNode } from "react";

import { useRecordDetail, type DashboardPage } from "@/api/dashboards";
import { ModalDialog } from "@/components/ModalDialog";
import { AiMark } from "@/features/coordination/AiMark";
import { RecordNumber } from "@/features/statistics/panels";
import { resolveTeamLabel } from "@/features/teams/identity";
import type { RecordDetail as RecordDetailData, ResourceValue, StageKey } from "@/types/dashboards";

import { formatQuantity, formatStamp } from "./format";
import { ImpactPill, StatusPill } from "./Pills";

/**
 * One ticket, request or problem in full: the dialog a table row opens.
 *
 * The tables say who and when; this says everything the mirror holds about the one record, read by
 * its identity from the same columns the charts read. Nothing is filled in: a time the instance
 * did not record reads "לא נרשם", a resource the request did not ask for reads "לא התבקש" (and one
 * it asked for with zero reads 0), and an urgent-production-issue answer that is missing reads
 * "לא ידוע" - it is never shown as "לא".
 *
 * Times are the stored instants, moved to the application's timezone here and nowhere else.
 */

const NOT_RECORDED = "לא נרשם";

const RESOURCE_NAMES: Record<ResourceValue["key"], string> = {
  object_storage: "Object Storage",
  block_storage: "Block Storage",
  memory: "זיכרון",
  cpu: "CPU",
};

const KIND_NOUN: Record<RecordDetailData["kind"], string> = {
  incident: "טיקט",
  request: "בקשה",
  problem: "תקלה",
};

function urgentText(urgent: boolean | null): string {
  if (urgent === null) return "לא ידוע";
  return urgent ? "כן" : "לא";
}

function minutesText(minutes: number): string {
  if (minutes < 60) return `${Number(minutes.toFixed(1))} דק'`;
  const hours = Math.floor(minutes / 60);
  const rest = Math.round(minutes - hours * 60);
  return rest > 0 ? `${hours} ש' ${rest} דק'` : `${hours} ש'`;
}

function Field({
  label,
  children,
  wide = false,
}: {
  label: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <div className={wide ? "ops-detail__field ops-detail__field--wide" : "ops-detail__field"}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function when(iso: string | null, timezone: string): ReactNode {
  return iso ? <bdi>{formatStamp(iso, timezone)}</bdi> : NOT_RECORDED;
}

/** The fields of one record, as a definition list. */
export function RecordDetailFields({
  detail,
  timezone,
  recordUrl,
}: {
  detail: RecordDetailData;
  timezone: string;
  recordUrl: string | null;
}) {
  const { kind } = detail;
  return (
    <dl className="ops-detail__fields">
      <Field label="מספר">
        <RecordNumber number={detail.number ?? detail.sys_id} href={recordUrl} />
      </Field>
      <Field label="סטטוס">
        <StatusPill
          statusKey={detail.status_key as StageKey | null}
          label={detail.status_label}
          value={detail.status_value}
        />
      </Field>
      <Field label={kind === "request" ? "שם הבקשה" : "נושא"} wide>
        <span dir="auto">{detail.short_description ?? "—"}</span>
      </Field>
      <Field label="תיאור" wide>
        {detail.description ? (
          <span className="ops-detail__text" dir="auto">
            {detail.description}
          </span>
        ) : (
          NOT_RECORDED
        )}
      </Field>
      <Field label="צוות">{resolveTeamLabel(detail)}</Field>
      {kind !== "problem" ? (
        <Field label={kind === "incident" ? "SLA" : "Impact"}>
          {detail.impact ? (
            <ImpactPill impact={detail.impact} label={detail.impact_label} />
          ) : (
            "לא ידוע"
          )}
        </Field>
      ) : null}
      {kind === "request" ? (
        <Field label="קריאה דחופה לפרודקשן">{urgentText(detail.urgent)}</Field>
      ) : null}
      {kind === "problem" ? (
        // The nature is a model's reading of the title and description, never a ServiceNow field:
        // so it is never shown without the mark that says so.
        <Field label="מהות התקלה">
          {detail.nature_label ? (
            <span className="ops-detail__nature">
              <span>{detail.nature_label}</span>
              <AiMark />
            </span>
          ) : (
            "טרם סווגה"
          )}
        </Field>
      ) : null}
      {kind !== "request" ? <Field label="שירות">{detail.service ?? "—"}</Field> : null}
      {kind !== "problem" ? <Field label="פרויקט">{detail.project ?? "—"}</Field> : null}

      <Field label="נפתח">{when(detail.opened_at, timezone)}</Field>
      {kind === "incident" ? (
        <Field label="תגובה ראשונה">
          {detail.first_response_at ? (
            <>
              {when(detail.first_response_at, timezone)}
              {detail.first_response_minutes !== null ? (
                <span
                  className="ops-sla-value ops-detail__sla"
                  data-state={detail.first_response_state ?? "none"}
                >
                  {`${minutesText(detail.first_response_minutes)} מהפתיחה`}
                </span>
              ) : null}
            </>
          ) : (
            NOT_RECORDED
          )}
        </Field>
      ) : null}
      {kind === "problem" ? <Field label="נפתר">{when(detail.resolved_at, timezone)}</Field> : null}
      {kind !== "request" ? <Field label="נסגר">{when(detail.closed_at, timezone)}</Field> : null}

      {kind === "request"
        ? detail.resources.map((resource) => (
            <Field key={resource.key} label={RESOURCE_NAMES[resource.key]}>
              {resource.value === null ? (
                "לא התבקש"
              ) : (
                <bdi>{formatQuantity(resource.value, resource.unit)}</bdi>
              )}
            </Field>
          ))
        : null}
    </dl>
  );
}

/** The body of the dialog: loading, failure, or the fields. */
export function RecordDetailBody({
  page,
  sysId,
  timezone,
  recordUrl,
}: {
  page: DashboardPage;
  sysId: string;
  timezone: string;
  recordUrl: (sysId: string) => string | null;
}) {
  const query = useRecordDetail(page, sysId);
  if (query.isPending) {
    return (
      <div role="status" className="ops-records__state">
        <span className="visually-hidden">טוען את הרשומה…</span>
        {Array.from({ length: 6 }, (_, index) => (
          <span key={index} className="skeleton ops-records__skeleton" />
        ))}
      </div>
    );
  }
  if (query.isError || !query.data) {
    return (
      <div role="alert" className="ops-records__state">
        <p>טעינת הרשומה נכשלה.</p>
        <button type="button" className="panel__retry" onClick={() => void query.refetch()}>
          נסה שוב
        </button>
      </div>
    );
  }
  return (
    <RecordDetailFields
      detail={query.data}
      timezone={timezone}
      recordUrl={recordUrl(query.data.sys_id)}
    />
  );
}

function CloseIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d="M6 6l12 12M18 6L6 18" />
    </svg>
  );
}

/** The record as its own dialog, over the page. */
export function RecordDetailDialog({
  page,
  sysId,
  number,
  onClose,
  timezone,
  recordUrl,
}: {
  page: DashboardPage;
  sysId: string;
  /** The record's number, for the title while it loads. */
  number: string | null;
  onClose: () => void;
  timezone: string;
  recordUrl: (sysId: string) => string | null;
}) {
  const titleId = useId();
  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="ops-records ops-detail">
      <header className="ops-records__header">
        <h2 id={titleId} className="ops-records__title" tabIndex={-1}>
          {number ?? sysId}
        </h2>
        <button type="button" className="ops-records__close" aria-label="סגירה" onClick={onClose}>
          <CloseIcon />
        </button>
      </header>
      <div className="ops-records__body">
        <RecordDetailBody page={page} sysId={sysId} timezone={timezone} recordUrl={recordUrl} />
      </div>
    </ModalDialog>
  );
}

export { KIND_NOUN };
