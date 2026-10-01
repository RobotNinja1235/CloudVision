import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { DCI_MAX_HISTORY_DAYS, isNotFound, isRangeTooLong } from "@/api/dci";
import { DciInconsistencyError } from "@/api/dciValidate";
import type { DciBucketSize, DciHistoryResponse, DciOutage, DciPairSummary } from "@/types/dci";
import type { ResolvedTimeRange } from "@/types/timeRange";

import { DciLinesDownChart, DciOutageStartsChart } from "./DciHistoryCharts";
import { formatDayTime, formatDurationBounds, formatFullDateTime, formatSpan } from "./formatting";
import { chartPoints, summarizeHistory, type DciHistorySummary } from "./history";
import { ChartIcon, ClockIcon, EyeIcon, LockIcon, PulseIcon, StateGlyph } from "./icons";
import { OUTAGE_END_LABELS, metricLabel } from "./labels";
import { PairName } from "./PairName";
import type { SiteNames } from "./presentation";

/**
 * DCI history over the page's selected range.
 *
 * The one section the page's time range reaches. It says so in its heading, and
 * the topology above says the opposite, because "last week" silently turning
 * the current map into last week's map is the confusion the two exist apart to
 * prevent.
 *
 * All of it comes from one response, so it loads, fails and succeeds together and
 * is rendered from one set of states rather than several panels each pretending to
 * be independent. In reading order: what happened in numbers (a summary strip), how
 * it was spread over time (two charts), what the source cannot tell us (a single
 * line, because it is a limit and not a result), and then every outage with the
 * evidence for it.
 */

export const DCI_HISTORY_HEADING_ID = "dci-history-heading";

/** The buckets, as the heading and the chart axis say them. */
const BUCKET_WORDS: Record<DciBucketSize, string> = {
  five_minutes: "לפי 5 דקות",
  fifteen_minutes: "לפי רבע שעה",
  hour: "לפי שעה",
  day: "לפי יום",
};

/** How many periods, in the words of the bucket they are. */
function periodsText(count: number, size: DciBucketSize): string {
  switch (size) {
    case "five_minutes":
      return count === 1 ? "פרק של 5 דקות" : `${count} פרקים של 5 דקות`;
    case "fifteen_minutes":
      return count === 1 ? "רבע שעה" : `${count} רבעי שעה`;
    case "hour":
      return count === 1 ? "שעה אחת" : `${count} שעות`;
    case "day":
      return count === 1 ? "יום אחד" : `${count} ימים`;
  }
}

function startCell(outage: DciOutage, zone: string) {
  if (outage.started_before_range) {
    return <span className="dci-outage__when">לפני תחילת הטווח</span>;
  }
  if (outage.start_confirmed) {
    return (
      <span
        className="dci-outage__when"
        title={`הקו נצפה למעלה ב-${formatFullDateTime(outage.start_not_before, zone)} ולמטה ב-${formatFullDateTime(outage.started_at, zone)}`}
      >
        {formatDayTime(outage.started_at, zone)}
        <span className="dci-outage__tag dci-outage__tag--confirmed">מאומת</span>
      </span>
    );
  }
  return (
    <span
      className="dci-outage__when"
      title="מועד תחילת הנפילה אינו ידוע: זו התצפית הראשונה שבה הקו נצפה למטה, אחרי פער או ללא תצפית קודמת."
    >
      {formatDayTime(outage.started_at, zone)}
      <span className="dci-outage__tag">נצפה לראשונה</span>
    </span>
  );
}

function endCell(outage: DciOutage, zone: string) {
  if (outage.end === "recovered") {
    return (
      <span
        className="dci-outage__when"
        title={`הקו נצפה למטה ב-${formatFullDateTime(outage.recovery_not_before, zone)} ולמעלה ב-${formatFullDateTime(outage.recovered_at, zone)}`}
      >
        {formatDayTime(outage.recovered_at, zone)}
        <span className="dci-outage__tag dci-outage__tag--confirmed">
          {OUTAGE_END_LABELS.recovered}
        </span>
      </span>
    );
  }
  if (outage.end === "evidence_lost") {
    return (
      <span className="dci-outage__when">
        {`${OUTAGE_END_LABELS.evidence_lost} אחרי ${formatDayTime(outage.last_down_observed_at, zone)}`}
      </span>
    );
  }
  return (
    <span className="dci-outage__when dci-outage__when--ongoing">
      <StateGlyph state="DOWN" className="dci-outage__glyph" />
      {OUTAGE_END_LABELS.down_at_range_end}
    </span>
  );
}

function durationText(outage: DciOutage): string {
  if (outage.duration_seconds_at_least !== null && outage.duration_seconds_at_most !== null) {
    return formatDurationBounds(outage.duration_seconds_at_least, outage.duration_seconds_at_most);
  }
  return "לא ידוע";
}

function OutageTable({
  outages,
  truncated,
  names,
  pairsById,
  zone,
}: {
  outages: DciOutage[];
  truncated: boolean;
  names: SiteNames;
  pairsById: ReadonlyMap<string, DciPairSummary>;
  zone: string;
}) {
  return (
    <>
      <div className="dashboard__table-scroll">
        <table className="dashboard__table dci-outages">
          <caption className="visually-hidden">נפילות קווים בטווח שנבחר</caption>
          <thead>
            <tr>
              <th scope="col">קו</th>
              <th scope="col">קישור</th>
              <th scope="col">סוג</th>
              <th scope="col">התחלה</th>
              <th scope="col">סיום</th>
              <th scope="col">משך</th>
              <th scope="col">רציפות התצפית</th>
            </tr>
          </thead>
          <tbody>
            {outages.map((outage) => {
              const pair = pairsById.get(outage.pair_id);
              return (
                <tr
                  key={`${outage.link_key}|${outage.started_at ?? "before"}|${outage.last_down_observed_at}`}
                  className={
                    outage.end === "down_at_range_end" ? "dci-outages__row--ongoing" : undefined
                  }
                >
                  <th scope="row">
                    <bdi className="dci-outage__line">{outage.line}</bdi>
                  </th>
                  <td>
                    {pair ? (
                      <PairName pair={pair} names={names} />
                    ) : (
                      <span className="dci-outage__muted">קישור שאינו בטופולוגיה הנוכחית</span>
                    )}
                  </td>
                  <td>
                    <span className={`dci-type dci-type--${outage.family.toLowerCase()}`}>
                      {outage.family}
                    </span>
                  </td>
                  <td>{startCell(outage, zone)}</td>
                  <td>{endCell(outage, zone)}</td>
                  <td>
                    <span className="dci-outage__duration">{durationText(outage)}</span>
                  </td>
                  <td>
                    {outage.evidence_gaps > 0 ? (
                      <span className="dci-continuity dci-continuity--gap">
                        {`${outage.evidence_gaps === 1 ? "פער אחד" : `${outage.evidence_gaps} פערים`} בתצפית`}
                      </span>
                    ) : (
                      <span className="dci-continuity dci-continuity--whole">רציפה</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="panel__note">
        משך מוצג רק כששתי הקצוות נצפו ישירות ואין פער בתצפית ביניהם. פער בתצפית אינו נספר כזמן
        נפילה.
      </p>
      {truncated ? (
        <p className="panel__note dci-outages__truncated" role="note">
          {`הרשימה חלקית: מוצגות ${outages.length} נפילות. הספירות בגרפים מלאות גם כשהרשימה חלקית.`}
        </p>
      ) : null}
    </>
  );
}

/**
 * A card of the history: a mark, a title and what it counts, then the thing.
 *
 * One frame for every block below the topology, so they read as one family. It
 * handles only the empty case; loading and failure belong to the section, which
 * has one response for all of them.
 */
function HistoryCard({
  title,
  subtitle,
  icon,
  isEmpty = false,
  emptyMessage = "אין נתונים בטווח שנבחר.",
  className,
  children,
}: {
  title: string;
  subtitle?: string;
  icon: ReactNode;
  isEmpty?: boolean;
  emptyMessage?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <section className={`panel dci-card${className ? ` ${className}` : ""}`} aria-label={title}>
      <header className="dci-card__header">
        <span className="dci-card__icon" aria-hidden="true">
          {icon}
        </span>
        <div className="dci-card__heading">
          <h2 className="dci-card__title">{title}</h2>
          {subtitle ? <p className="dci-card__subtitle">{subtitle}</p> : null}
        </div>
      </header>
      {isEmpty ? <p className="panel__state">{emptyMessage}</p> : children}
    </section>
  );
}

function Kpi({
  tone,
  icon,
  label,
  value,
  note,
}: {
  tone: "good" | "bad" | "warn" | "neutral";
  icon: ReactNode;
  label: string;
  value: string;
  note: string;
}) {
  return (
    <li className={`dci-kpi dci-kpi--${tone}`}>
      <span className="dci-kpi__icon" aria-hidden="true">
        {icon}
      </span>
      <div className="dci-kpi__body">
        <span className="dci-kpi__label">{label}</span>
        <strong className="dci-kpi__value">{value}</strong>
        <span className="dci-kpi__note">{note}</span>
      </div>
    </li>
  );
}

/**
 * What happened, in four numbers.
 *
 * Each is added up from what the API returned, and each says what it is a count
 * of. Nothing is a percentage of something unseen: the coverage is how much of the
 * range anybody was watching, the duration is a floor ("at least") because only an
 * outage seen at both ends has one, and a quiet range is a measured zero only where
 * somebody was looking.
 */
function HistorySummary({ summary, size }: { summary: DciHistorySummary; size: DciBucketSize }) {
  const coverage = summary.periods === 0 ? 0 : (summary.observedPeriods / summary.periods) * 100;
  return (
    <ul className="dci-kpis" aria-label="סיכום ההיסטוריה">
      <Kpi
        tone={summary.starts > 0 || summary.stillDown > 0 ? "bad" : "good"}
        icon={
          <StateGlyph
            state={summary.starts > 0 || summary.stillDown > 0 ? "DOWN" : "UP"}
            className="dci-kpi__glyph"
          />
        }
        label="נפילות שהתחילו"
        value={String(summary.starts)}
        // Lines still down are said whether or not they fell inside the range: a
        // zero here with four lines down at the end would read as good news, and
        // the ones that began before the range are not "starts" - they are still
        // the reader's problem.
        note={
          summary.stillDown > 0
            ? summary.stillDown === 1
              ? "קו אחד עדיין למטה בסוף הטווח"
              : `${summary.stillDown} קווים עדיין למטה בסוף הטווח`
            : summary.starts > 0
              ? "כל הנפילות שנצפו חזרו לפעולה או שנעלמה עדותן"
              : "לא נצפתה נפילה בטווח"
        }
      />
      <Kpi
        tone={summary.peakLinesDown > 0 ? "warn" : "good"}
        icon={<PulseIcon className="dci-kpi__glyph" />}
        label="שיא קווים שנצפו למטה"
        value={String(summary.peakLinesDown)}
        note={`${BUCKET_WORDS[size]}, מתוך עד ${summary.mostObserved} קווים שנצפו`}
      />
      <Kpi
        tone="neutral"
        icon={<ClockIcon className="dci-kpi__glyph" />}
        label="משך נפילות מאומת"
        value={
          summary.confirmedSecondsAtLeast === null
            ? "—"
            : `לפחות ${formatSpan(summary.confirmedSecondsAtLeast)}`
        }
        note={
          summary.measuredOutages === 0
            ? "אין נפילה שנצפו שני קצותיה"
            : summary.measuredOutages === 1
              ? "נפילה אחת שנצפו שני קצותיה"
              : `${summary.measuredOutages} נפילות שנצפו שני קצותיהן`
        }
      />
      <Kpi
        tone={coverage >= 90 ? "good" : "warn"}
        icon={<EyeIcon className="dci-kpi__glyph" />}
        label="כיסוי התצפית"
        value={`${Math.round(coverage)}%`}
        note={`${summary.observedPeriods} מתוך ${summary.periods} פרקי זמן נצפו`}
      />
    </ul>
  );
}

/**
 * The measurements the source does not report, as one quiet line.
 *
 * It is a limit, not a result, so it is not a card of four rows each saying "not
 * available": that gave an absence the weight of a finding. The four names are
 * still here, each marked unavailable, and the sentence says why - a missing value
 * is never shown as zero.
 */
function UnavailableMetrics({ metrics }: { metrics: readonly string[] }) {
  return (
    <section className="dci-metrics" aria-labelledby="dci-metrics-title">
      <span className="dci-metrics__icon" aria-hidden="true">
        <LockIcon className="dci-metrics__glyph" />
      </span>
      <div className="dci-metrics__body">
        <h2 id="dci-metrics-title" className="dci-metrics__title">
          מדדים שהמקור אינו מדווח
        </h2>
        <ul className="dci-metrics__list">
          {metrics.map((key) => (
            <li key={key} className="dci-metrics__item">
              <strong>{metricLabel(key)}</strong>
              <span>לא זמין</span>
            </li>
          ))}
        </ul>
        <p className="dci-metrics__note">
          מקור ה-Grafana המוגדר מדווח רק אם כל קו למעלה או למטה. גרף למדד יתווסף רק כשמקור יספק אותו
          עם יחידות ומשמעות מאומתות; ערך חסר לעולם אינו מוצג כאפס.
        </p>
      </div>
    </section>
  );
}

export function DciHistorySection({
  query,
  range,
  rangeError,
  scopeLabel,
  names,
  pairsById,
  zone,
  filters,
}: {
  query: UseQueryResult<DciHistoryResponse, unknown>;
  range: ResolvedTimeRange | null;
  rangeError: string;
  /** `כל הקישורים`, or the one pair the history is scoped to. */
  scopeLabel: string;
  names: SiteNames;
  pairsById: ReadonlyMap<string, DciPairSummary>;
  zone: string;
  /** The section's own controls: the range and the scope it is read over. */
  filters?: ReactNode;
}) {
  const history = query.data;
  const bucketWord = history ? BUCKET_WORDS[history.bucket] : "";

  let content;
  if (rangeError) {
    content = (
      <p className="panel__state panel__state--error" role="alert">
        {rangeError}
      </p>
    );
  } else if (!range) {
    content = null;
  } else if (query.isPending) {
    content = (
      <div className="panel dci-history__loading" role="status" aria-label="טוען את ההיסטוריה…">
        <span className="skeleton panel__loading-bar" />
        <span className="skeleton panel__loading-bar panel__loading-bar--short" />
        <span className="skeleton panel__loading-bar" />
        <span className="visually-hidden">טוען את ההיסטוריה…</span>
      </div>
    );
  } else if (!history) {
    const error = query.error;
    content = isRangeTooLong(error) ? (
      <div className="panel dci-history__refusal" role="status">
        <p className="panel__state">
          {`היסטוריית ה-DCI מוגשת לטווח של עד ${DCI_MAX_HISTORY_DAYS} ימים. בחרו טווח קצר יותר, למשל "שלושה חודשים אחרונים".`}
        </p>
      </div>
    ) : (
      <div className="panel__state panel__state--error" role="alert">
        <p>
          {isNotFound(error)
            ? "הקישור שנבחר להיסטוריה אינו קיים."
            : error instanceof DciInconsistencyError
              ? "נתוני ההיסטוריה שהתקבלו סותרים את עצמם, ולכן אינם מוצגים."
              : "לא הצלחתי לטעון את היסטוריית ה-DCI."}
        </p>
        <button type="button" className="panel__retry" onClick={() => void query.refetch()}>
          נסה שוב
        </button>
      </div>
    );
  } else {
    const points = chartPoints(history, zone);
    const summary = summarizeHistory(history);
    const unobserved = summary.periods - summary.observedPeriods;
    const observedAny = summary.observedPeriods > 0;
    content = (
      <>
        {query.isError ? (
          <p className="dci-notice dci-notice--warn" role="status">
            הרענון האחרון של ההיסטוריה נכשל. מוצגת התשובה הקודמת לאותו טווח.
          </p>
        ) : null}

        {observedAny ? <HistorySummary summary={summary} size={history.bucket} /> : null}

        <div className="dci-history__grid">
          <HistoryCard
            title="קווים שנצפו למטה"
            subtitle={`מספר הקווים שנצפו למטה לפחות פעם אחת, ${bucketWord}, מתוך עד ${summary.mostObserved} קווים שנצפו`}
            icon={<ChartIcon className="dci-card__glyph" />}
            isEmpty={!observedAny}
            emptyMessage="אין תצפיות DCI בטווח שנבחר."
          >
            <DciLinesDownChart points={points} caption="קווים שנצפו למטה" />
          </HistoryCard>
          <HistoryCard
            title="נפילות שהתחילו"
            subtitle={`מעברים למצב למטה, ${bucketWord}`}
            icon={<PulseIcon className="dci-card__glyph" />}
            isEmpty={!observedAny}
            emptyMessage="אין תצפיות DCI בטווח שנבחר."
          >
            <DciOutageStartsChart points={points} caption="נפילות שהתחילו" />
          </HistoryCard>
        </div>

        {observedAny && unobserved > 0 ? (
          <p className="dci-history__coverage" role="note">
            {`${periodsText(unobserved, history.bucket)} בטווח ללא אף תצפית. אין עליהם מידע, והם אינם נספרים כזמן תקין או כנפילה.`}
          </p>
        ) : null}

        {history.unavailable_metrics.length > 0 ? (
          <UnavailableMetrics metrics={history.unavailable_metrics} />
        ) : null}

        <HistoryCard
          title="נפילות קווים בטווח"
          subtitle="כל נפילה עם העדות לתחילתה ולסיומה"
          icon={<StateGlyph state="DOWN" className="dci-card__glyph" />}
          isEmpty={history.outages.length === 0}
          emptyMessage={
            observedAny ? "לא נצפתה אף נפילת קו בטווח שנבחר." : "אין תצפיות DCI בטווח שנבחר."
          }
          className="dci-card--table"
        >
          <OutageTable
            outages={history.outages}
            truncated={history.outages_truncated}
            names={names}
            pairsById={pairsById}
            zone={zone}
          />
        </HistoryCard>
      </>
    );
  }

  return (
    <section className="dci-history" aria-labelledby={DCI_HISTORY_HEADING_ID}>
      <header className="dci-history__header">
        <div className="dci-history__title">
          <h2 id={DCI_HISTORY_HEADING_ID} className="dashboard__section-title" tabIndex={-1}>
            היסטוריה בטווח שנבחר
          </h2>
          <p className="dashboard__section-note">
            <span className="dci-chip">{scopeLabel}</span>
            {range ? <span className="dci-chip dci-chip--range">{range.label}</span> : null}
            {bucketWord ? <span className="dci-chip dci-chip--bucket">{bucketWord}</span> : null}
          </p>
        </div>
        {filters}
      </header>
      {content}
    </section>
  );
}
