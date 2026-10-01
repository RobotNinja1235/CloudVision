import { useEffect, useRef } from "react";

import { isNotFound } from "@/api/dci";
import { DciInconsistencyError } from "@/api/dciValidate";
import type {
  DciDownLine,
  DciFamily,
  DciLineDetail,
  DciPairDetailResponse,
  DciPairSummary,
} from "@/types/dci";
import { DCI_FAMILIES } from "@/types/dci";

import { DCI_DRAWER_ID, DCI_TOPOLOGY_HEADING_ID } from "./DciTopology";
import {
  formatAgo,
  formatClock,
  formatDayTime,
  formatFullDateTime,
  formatMeasurement,
} from "./formatting";
import { ChartIcon, CloseIcon, StateGlyph } from "./icons";
import {
  FAMILY_STATE_LABELS,
  LINE_STATE_LABELS,
  PAIR_REASON_LABELS,
  PAIR_STATE_LABELS,
  UNKNOWN_REASON_LABELS,
  metricLabel,
} from "./labels";
import { familyRatios, linesText, siteName, stateTone, type SiteNames } from "./presentation";

/**
 * The selected pair, circuit by circuit, on the physical right of the page.
 *
 * **Non-modal, on purpose.** The topology stays visible and usable beside it -
 * an operator comparing two pairs clicks the next tile rather than closing and
 * reopening - so nothing behind the drawer is made inert. It still behaves like
 * a dialog where that helps: focus moves to its heading when a pair opens,
 * Escape closes it, and focus returns to the tile that opened it.
 *
 * **Every line the backend returned, grouped by the family the backend gave
 * it.** Nothing here reads a line's name to decide whether it is DATA or OOB,
 * and nothing turns a missing measurement into a number.
 *
 * **Which pair is shown is decided by the caller's selection, not by whichever
 * response arrived last.** The detail query is keyed by pair id, so a slow
 * answer for the previous pair lands in that pair's cache entry and never here.
 */

const TITLE_ID = "dci-drawer-title";

function familyTitle(family: DciFamily): string {
  return `קווי ${family}`;
}

/**
 * When a line fell - and nothing else about its past.
 *
 * Lines flap, and a drawer that listed every change of every line would be a
 * wall of up and down that nobody can read. A line that is down shows the one
 * thing an operator acts on: since when. The first report of its *current* run
 * of DOWN reports, with how long ago that was; the flaps before it are history,
 * and the history section is where history lives. When no earlier report had the
 * line up, the time is only when it was first seen down, and says so.
 */
export function FellAt({
  fell,
  asOf,
  timeZone,
}: {
  fell: DciDownLine;
  asOf: string;
  timeZone: string;
}) {
  return (
    <p
      className="dci-line__fell"
      title={
        fell.since_confirmed
          ? `הקו נצפה למעלה לפני כן, ולמטה לראשונה ב-${formatFullDateTime(fell.since, timeZone)}`
          : `הקו נצפה לראשונה למטה ב-${formatFullDateTime(fell.since, timeZone)}; אין תצפית קודמת שבה היה למעלה`
      }
    >
      <strong>{`ירד ב-${formatDayTime(fell.since, timeZone)}`}</strong>
      {` · ${formatAgo(fell.since, asOf)}`}
      {fell.since_confirmed ? "" : " · נצפה לראשונה למטה"}
    </p>
  );
}

function LineRow({
  line,
  fell,
  asOf,
  timeZone,
  availableMetrics,
}: {
  line: DciLineDetail;
  /** Present exactly when the line is down; the summary made it from the same readings. */
  fell: DciDownLine | undefined;
  asOf: string;
  timeZone: string;
  availableMetrics: readonly string[];
}) {
  const measurements = (
    [
      ["capacity", line.capacity],
      ["throughput", line.throughput],
      ["utilization", line.utilization],
      ["latency", line.latency],
    ] as const
  ).filter(([key, value]) => value !== null || availableMetrics.includes(key));

  return (
    <li className={`dci-line dci-line--${stateTone(line.state)}`} data-dci-line={line.key}>
      <div className="dci-line__head">
        <span className="dci-line__name">
          <bdi>{line.display_name || line.key}</bdi>
        </span>
        <span className="dci-line__state">
          <StateGlyph state={line.state} className="dci-line__glyph" />
          {LINE_STATE_LABELS[line.state]}
        </span>
      </div>
      {fell ? <FellAt fell={fell} asOf={asOf} timeZone={timeZone} /> : null}
      {line.state === "UNKNOWN" && line.unknown_reason ? (
        <p className="dci-line__reason">
          {UNKNOWN_REASON_LABELS[line.unknown_reason]}
          {/* What the source last said, when that was a definite state the page
              is not vouching for - a stale UP, an unlisted DOWN. */}
          {line.reported_state && line.reported_state !== "UNKNOWN"
            ? ` (דיווח אחרון: ${LINE_STATE_LABELS[line.reported_state]})`
            : ""}
        </p>
      ) : null}
      {measurements.length > 0 ? (
        <p className="dci-line__measurements">
          {measurements.map(([key, value]) => (
            <span key={key}>
              {metricLabel(key)}: {formatMeasurement(value)}
            </span>
          ))}
        </p>
      ) : null}
      {line.state === "UNKNOWN" ? (
        <p className="dci-line__meta">
          <span title={formatFullDateTime(line.observed_at, timeZone)}>
            {line.observed_at
              ? `תצפית אחרונה: ${formatDayTime(line.observed_at, timeZone)} (${formatAgo(line.observed_at, asOf)})`
              : "אין תצפית על הקו"}
          </span>
        </p>
      ) : null}
    </li>
  );
}

function FamilySection({
  family,
  detail,
  timeZone,
  availableMetrics,
}: {
  family: DciFamily;
  detail: DciPairDetailResponse;
  timeZone: string;
  availableMetrics: readonly string[];
}) {
  const summary = detail.pair.families[family];
  const lines = detail.lines.filter((line) => line.family === family);
  const headingId = `dci-family-${family}`;
  const fell = new Map(detail.pair.down_lines.map((line) => [line.key, line]));

  if (summary.line_count === 0) {
    // An absent family is a fact about the pair, not a fault in it.
    return (
      <section className="dci-family dci-family--absent" aria-labelledby={headingId}>
        <h3 id={headingId} className="dci-family__title">
          {familyTitle(family)}
        </h3>
        <p className="dci-family__absent">
          אין לזוג הזה קווי {family}. סוג שאין בו קווים אינו נחשב נפילה.
        </p>
      </section>
    );
  }

  return (
    <section className="dci-family" aria-labelledby={headingId}>
      <header className="dci-family__header">
        <h3 id={headingId} className="dci-family__title">
          {familyTitle(family)}
        </h3>
        <span className={`dci-family__chip dci-family__chip--${stateTone(summary.state)}`}>
          {FAMILY_STATE_LABELS[summary.state]}
          {" · "}
          {`${summary.up} ${LINE_STATE_LABELS.UP}`}
          {summary.down > 0 ? ` · ${summary.down} ${LINE_STATE_LABELS.DOWN}` : ""}
          {summary.unknown > 0 ? ` · ${summary.unknown} ${LINE_STATE_LABELS.UNKNOWN}` : ""}
        </span>
      </header>
      <ul className="dci-family__lines">
        {lines.map((line) => (
          <LineRow
            key={line.key}
            line={line}
            fell={fell.get(line.key)}
            asOf={detail.as_of}
            timeZone={timeZone}
            availableMetrics={availableMetrics}
          />
        ))}
      </ul>
    </section>
  );
}

function Summary({
  pair,
  timeZone,
  asOf,
}: {
  pair: DciPairSummary;
  timeZone: string;
  asOf: string;
}) {
  return (
    <div className={`dci-drawer__summary dci-drawer__summary--${stateTone(pair.state)}`}>
      <p className="dci-drawer__state">
        <StateGlyph state={pair.state} className="dci-drawer__state-glyph" />
        <strong>{PAIR_STATE_LABELS[pair.state]}</strong>
        <span>{PAIR_REASON_LABELS[pair.reason]}</span>
      </p>
      <dl className="dci-drawer__facts">
        <div>
          <dt>קווים</dt>
          <dd>{pair.line_count}</dd>
        </div>
        {familyRatios(pair).map((ratio) => (
          <div key={ratio.family}>
            <dt>{`${ratio.family} פעילים`}</dt>
            <dd>
              <bdi>{`${ratio.up}/${ratio.total}`}</bdi>
            </dd>
          </div>
        ))}
        {pair.throughput ? (
          <div>
            <dt>{metricLabel("throughput")}</dt>
            <dd>{formatMeasurement(pair.throughput)}</dd>
          </div>
        ) : null}
        {pair.latency ? (
          <div>
            <dt>{metricLabel("latency")}</dt>
            <dd>{formatMeasurement(pair.latency)}</dd>
          </div>
        ) : null}
      </dl>
      <p className="dci-drawer__freshness">
        {pair.newest_observed_at
          ? `תצפית אחרונה: ${formatClock(pair.newest_observed_at, timeZone)} (${formatAgo(pair.newest_observed_at, asOf)})`
          : "אין תצפית על קווי הזוג"}
        {pair.is_stale ? " · חלק מהתצפיות ישנות מסף העדכניות" : ""}
      </p>
    </div>
  );
}

export function DciPairDrawer({
  pairId,
  summary,
  names,
  detail,
  isPending,
  error,
  contradiction,
  onRetry,
  onClose,
  onShowHistory,
  timeZone,
  topologyAsOf,
  availableMetrics,
}: {
  pairId: string;
  /** The tile's summary, for the heading while the detail loads. */
  summary: DciPairSummary | undefined;
  names: SiteNames;
  detail: DciPairDetailResponse | undefined;
  isPending: boolean;
  error: unknown;
  contradiction: boolean;
  onRetry: () => void;
  onClose: () => void;
  onShowHistory: () => void;
  timeZone: string;
  /** When the topology behind `summary` was read, for its ages. */
  topologyAsOf: string;
  availableMetrics: readonly string[];
}) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const openedFor = useRef(pairId);
  openedFor.current = pairId;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // Focus follows a new selection into the drawer.
  useEffect(() => {
    headingRef.current?.focus();
  }, [pairId]);

  // Escape closes, from anywhere on the page while the drawer is open.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !event.defaultPrevented) {
        event.preventDefault();
        onCloseRef.current();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, []);

  // On close, focus goes back to the tile that opened the drawer - or, if that
  // pair has left the topology, to the topology heading. Only when focus was in
  // the drawer: a reader who had moved elsewhere keeps their place.
  useEffect(
    () => () => {
      const active = document.activeElement;
      if (active && active !== document.body) return;
      const tile = Array.from(document.querySelectorAll<HTMLElement>("[data-dci-pair]")).find(
        (element) => element.dataset.dciPair === openedFor.current,
      );
      (tile ?? document.getElementById(DCI_TOPOLOGY_HEADING_ID))?.focus();
    },
    [],
  );

  const pair = detail?.pair ?? summary;
  const siteA = pair ? siteName(names, pair.site_a) : "";
  const siteB = pair ? siteName(names, pair.site_b) : "";

  return (
    <aside
      id={DCI_DRAWER_ID}
      className="dci-drawer"
      role="dialog"
      aria-modal="false"
      aria-labelledby={TITLE_ID}
    >
      <header className="dci-drawer__header">
        <h2 id={TITLE_ID} ref={headingRef} className="dci-drawer__title" tabIndex={-1}>
          {pair ? (
            <>
              {"קווי DCI בין "}
              {/* Each name is kept whole: a line break after the hyphen in
                  "DC East-01" split one name over two lines. A name too long
                  for the drawer is shortened visually and stays whole in the
                  text and the title. */}
              <bdi className="dci-drawer__site" title={siteA}>
                {siteA}
              </bdi>
              {" ל-"}
              <bdi className="dci-drawer__site" title={siteB}>
                {siteB}
              </bdi>
            </>
          ) : (
            "פרטי קישור DCI"
          )}
        </h2>
        <button
          type="button"
          className="dci-drawer__close"
          aria-label="סגירת פרטי הקישור"
          onClick={onClose}
        >
          <CloseIcon className="dci-drawer__close-icon" />
        </button>
      </header>

      <div className="dci-drawer__body">
        {pair ? (
          <Summary pair={pair} timeZone={timeZone} asOf={detail?.as_of ?? topologyAsOf} />
        ) : null}

        <button type="button" className="dci-drawer__history" onClick={onShowHistory}>
          <ChartIcon className="dci-drawer__history-icon" />
          הצגת ההיסטוריה של הקישור הזה
        </button>

        {isPending ? (
          <div className="dci-drawer__loading" role="status" aria-label="טוען את קווי הקישור…">
            <span className="skeleton panel__loading-bar" />
            <span className="skeleton panel__loading-bar panel__loading-bar--short" />
            <span className="skeleton panel__loading-bar" />
            <span className="visually-hidden">טוען את קווי הקישור…</span>
          </div>
        ) : !detail ? (
          <div className="panel__state panel__state--error" role="alert">
            <p>
              {isNotFound(error)
                ? "הקישור הזה אינו קיים עוד בטופולוגיה הנוכחית."
                : error instanceof DciInconsistencyError
                  ? "פרטי הקישור שהתקבלו סותרים את עצמם, ולכן אינם מוצגים."
                  : "לא הצלחתי לטעון את קווי הקישור."}
            </p>
            {isNotFound(error) ? null : (
              <button type="button" className="panel__retry" onClick={onRetry}>
                נסה שוב
              </button>
            )}
          </div>
        ) : contradiction ? (
          <div className="panel__state panel__state--error" role="alert">
            <p>
              פרטי הקישור אינם תואמים את הטופולוגיה של אותו פרסום, ולכן אינם מוצגים. זה מצב שאסור
              שיקרה, והוא אינו מתוקן כאן.
            </p>
            <button type="button" className="panel__retry" onClick={onRetry}>
              נסה שוב
            </button>
          </div>
        ) : (
          <>
            {DCI_FAMILIES.map((family) => (
              <FamilySection
                key={family}
                family={family}
                detail={detail}
                timeZone={timeZone}
                availableMetrics={availableMetrics}
              />
            ))}
            {availableMetrics.length === 0 ? (
              <p className="dci-drawer__note">
                המקור המוגדר אינו מדווח קיבולת, תעבורה, ניצול או השהייה לקווים, ולכן אלה אינם
                מוצגים.
              </p>
            ) : null}
            <p className="dci-drawer__note">
              {`סך הכול ${linesText(detail.pair.line_count)} בזוג, לפי הפרסום האחרון מהמקור${
                detail.source.published_at
                  ? ` (${formatClock(detail.source.published_at, timeZone)})`
                  : ""
              }.`}
            </p>
          </>
        )}
      </div>
    </aside>
  );
}
