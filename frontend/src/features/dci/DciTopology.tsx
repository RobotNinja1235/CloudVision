import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";

import { DciInconsistencyError } from "@/api/dciValidate";

import type { DciPairSummary, DciSite, DciTopologyResponse } from "@/types/dci";
import { DCI_PAIR_STATES } from "@/types/dci";

import { formatAgo, formatClockSeconds, formatDayTime, formatMeasurement } from "./formatting";
import { assignSlots, layoutTopology, readingOrder, type Rect, type Slot } from "./geometry";
import { ListIcon, MapIcon, SiteIcon, StateGlyph, TopologyIcon } from "./icons";
import { LINE_STATE_LABELS, PAIR_STATE_LABELS, PAIR_STATE_NOTES } from "./labels";
import { PairName } from "./PairName";
import {
  familyRatios,
  linesText,
  pairAccessibleName,
  pairLineCounts,
  pairsForList,
  siteNames,
  siteSummaries,
  stateTone,
  type SiteNames,
  type SiteSummary,
} from "./presentation";

/**
 * The current DCI topology: four site cards, one path and one tile per real
 * pair, and nothing for a pair the source never reported.
 *
 * **Current, never historical.** Everything here comes from the topology
 * endpoint, which describes the latest accepted publication. The page's time
 * range belongs to the history section below and does not reach this panel.
 *
 * **The backend's state, drawn as it is.** A tile's colour, glyph and word all
 * come from `pair.state`. Nothing in this file counts DOWN lines to decide what
 * a pair is; the counts it shows are the API's own, added up for reading.
 *
 * The map is HTML cards and buttons over an SVG layer of paths: the paths are
 * decoration and hidden from assistive technology, and every interactive thing
 * is a real `<button>` that a keyboard reaches in reading order. The list view
 * shows the same pairs as a table, and is the only view when the source does not
 * report exactly four sites - four slots cannot honestly hold any other number.
 */

export const DCI_DRAWER_ID = "dci-pair-drawer";
export const DCI_SITE_DRAWER_ID = "dci-site-drawer";
export const DCI_TOPOLOGY_HEADING_ID = "dci-topology-heading";

/** The width the stage lays out for before the browser has measured it. */
const UNMEASURED_WIDTH = 1000;

/** A screen this narrow (CSS pixels) is a phone: the topology opens as its list, not its map. */
const PHONE_WIDTH = 640;

function useContentWidth(): [RefObject<HTMLDivElement | null>, number] {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(UNMEASURED_WIDTH);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measured = element.clientWidth;
    if (measured > 0) setWidth(measured);
    // Absent outside a real browser. The layout then keeps its default width,
    // which is a valid arrangement rather than a broken one.
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => {
      const next = entries[0]?.contentRect.width;
      if (next && next > 0) setWidth(Math.floor(next));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

function place(rect: Rect): CSSProperties {
  return { left: rect.x, top: rect.y, width: rect.width, height: rect.height };
}

/**
 * A data centre, and the way into what is known about it.
 *
 * The card is a control: the site's name is the button, stretched over the whole
 * card by its pseudo-element, so a click anywhere on the card opens the site's
 * panel and a keyboard reaches it as one named button. The heading stays a real
 * heading around it.
 */
function SiteCard({
  site,
  summary,
  rect,
  selected,
  onSelect,
}: {
  site: DciSite;
  summary: SiteSummary | undefined;
  rect: Rect;
  selected: boolean;
  onSelect: (siteKey: string) => void;
}) {
  const peers = summary?.peers ?? 0;
  const name = site.display_name || site.key;
  return (
    <div
      className={`dci-site${summary?.worst ? ` dci-site--${stateTone(summary.worst)}` : ""}${selected ? " dci-site--selected" : ""}`}
      style={place(rect)}
      data-dci-site={site.key}
    >
      <SiteIcon className="dci-site__icon" />
      <div className="dci-site__body">
        <h3 className="dci-site__name" title={name}>
          <button
            type="button"
            className="dci-site__open"
            aria-expanded={selected}
            aria-controls={selected ? DCI_SITE_DRAWER_ID : undefined}
            onClick={() => onSelect(site.key)}
          >
            <bdi>{name}</bdi>
          </button>
        </h3>
        <p className="dci-site__meta">
          {peers === 0
            ? "אין קישורים"
            : `${peers === 1 ? "קישור אחד" : `${peers} קישורים`} · ${linesText(summary?.lines ?? 0)}`}
        </p>
        {summary && summary.lines > 0 ? (
          <p className="dci-site__counts">
            <span className="dci-count dci-count--up">
              <StateGlyph state="UP" className="dci-count__glyph" />
              {summary.up} {LINE_STATE_LABELS.UP}
            </span>
            {summary.down > 0 ? (
              <span className="dci-count dci-count--down">
                <StateGlyph state="DOWN" className="dci-count__glyph" />
                {summary.down} {LINE_STATE_LABELS.DOWN}
              </span>
            ) : null}
            {summary.unknown > 0 ? (
              <span className="dci-count dci-count--unknown">
                <StateGlyph state="UNKNOWN" className="dci-count__glyph" />
                {summary.unknown} {LINE_STATE_LABELS.UNKNOWN}
              </span>
            ) : null}
          </p>
        ) : null}
      </div>
    </div>
  );
}

/**
 * The tile's second line: how many lines of each family are up, out of how many
 * it has - "2/3" is the redundancy story, and each is toned by the state the
 * backend gave that family. A measurement the source reports takes the line
 * instead; none does today.
 */
function TileDetail({ pair }: { pair: DciPairSummary }) {
  const measured = [pair.throughput, pair.latency]
    .filter((measurement) => measurement !== null)
    .map(formatMeasurement);
  if (measured.length > 0) {
    return <span className="dci-tile__detail">{measured.join(" | ")}</span>;
  }
  return (
    <span className="dci-tile__detail dci-tile__ratios">
      {familyRatios(pair).map((ratio) => (
        <span
          key={ratio.family}
          className={`dci-ratio dci-ratio--${stateTone(ratio.state)}`}
          title={`${ratio.up} מתוך ${ratio.total} קווי ${ratio.family} פעילים`}
        >
          <bdi>{`${ratio.family} ${ratio.up}/${ratio.total}`}</bdi>
        </span>
      ))}
    </span>
  );
}

function PairTile({
  pair,
  names,
  rect,
  selected,
  onSelect,
}: {
  pair: DciPairSummary;
  names: SiteNames;
  rect: Rect;
  selected: boolean;
  onSelect: (pairId: string) => void;
}) {
  return (
    <button
      type="button"
      className={`dci-tile dci-tile--${stateTone(pair.state)}${selected ? " dci-tile--selected" : ""}`}
      style={place(rect)}
      aria-label={pairAccessibleName(pair, names)}
      aria-expanded={selected}
      aria-controls={selected ? DCI_DRAWER_ID : undefined}
      data-dci-pair={pair.id}
      onClick={() => onSelect(pair.id)}
    >
      <span className="dci-tile__top">
        <StateGlyph state={pair.state} className="dci-tile__glyph" />
        <span className="dci-tile__state">{PAIR_STATE_LABELS[pair.state]}</span>
        <span className="dci-tile__sep" aria-hidden="true">
          ·
        </span>
        <span className="dci-tile__count">{linesText(pair.line_count)}</span>
      </span>
      <TileDetail pair={pair} />
    </button>
  );
}

function TopologyMap({
  topology,
  slots,
  names,
  selectedPairId,
  selectedSiteKey,
  onSelect,
  onSelectSite,
}: {
  topology: DciTopologyResponse;
  slots: ReadonlyMap<string, Slot>;
  names: SiteNames;
  selectedPairId: string | null;
  selectedSiteKey: string | null;
  onSelect: (pairId: string) => void;
  onSelectSite: (siteKey: string) => void;
}) {
  const [containerRef, width] = useContentWidth();
  const layout = useMemo(
    () => layoutTopology(width, slots, topology.pairs),
    [width, slots, topology.pairs],
  );
  const summaries = useMemo(
    () => siteSummaries(topology.sites, topology.pairs),
    [topology.sites, topology.pairs],
  );
  const pairsById = useMemo(
    () => new Map(topology.pairs.map((pair) => [pair.id, pair])),
    [topology.pairs],
  );

  return (
    <div className="dci-canvas" ref={containerRef}>
      <div
        className="dci-stage"
        style={{ width: layout.width, height: layout.height }}
        role="group"
        aria-label="מפת קישורי DCI"
      >
        <svg
          className="dci-stage__links"
          width={layout.width}
          height={layout.height}
          viewBox={`0 0 ${layout.width} ${layout.height}`}
          aria-hidden="true"
          focusable="false"
        >
          {layout.pairs.map((item) => {
            // The line is drawn in the colour of the tile that sits on it, because
            // it is the same connection: a red tile on a blue line made the picture
            // say two things about one circuit. The state is the pair's, as the
            // backend gave it; nothing here derives one.
            const state = pairsById.get(item.pairId)?.state;
            return (
              <g
                key={item.pairId}
                className={`dci-link${state ? ` dci-link--${stateTone(state)}` : ""}${item.pairId === selectedPairId ? " dci-link--selected" : ""}`}
                data-dci-link={item.pairId}
                data-dci-state={state}
              >
                <line
                  className="dci-link__path"
                  x1={item.from.x}
                  y1={item.from.y}
                  x2={item.to.x}
                  y2={item.to.y}
                />
                <circle className="dci-link__end" cx={item.from.x} cy={item.from.y} r={4} />
                <circle className="dci-link__end" cx={item.to.x} cy={item.to.y} r={4} />
              </g>
            );
          })}
        </svg>

        {topology.sites.map((site) => {
          const rect = layout.cards.get(site.key);
          return rect ? (
            <SiteCard
              key={site.key}
              site={site}
              summary={summaries.get(site.key)}
              rect={rect}
              selected={site.key === selectedSiteKey}
              onSelect={onSelectSite}
            />
          ) : null;
        })}

        {readingOrder(layout.pairs).map((item) => {
          const pair = pairsById.get(item.pairId);
          return pair ? (
            <PairTile
              key={item.pairId}
              pair={pair}
              names={names}
              rect={item.tile}
              selected={item.pairId === selectedPairId}
              onSelect={onSelect}
            />
          ) : null;
        })}

        {topology.pairs.length === 0 ? (
          <p className="dci-stage__empty" role="note">
            המקור אינו מדווח אף קו DCI בין האתרים, ולכן לא מוצג אף קישור.
          </p>
        ) : null}
      </div>
    </div>
  );
}

/** `2/3`, or a dash for a family the pair does not have - which is not a failure. */
function ratioCell(pair: DciPairSummary, family: "DATA" | "OOB"): string {
  const summary = pair.families[family];
  return summary.line_count === 0 ? "—" : `${summary.up}/${summary.line_count}`;
}

function TopologyList({
  topology,
  names,
  timezone,
  selectedPairId,
  selectedSiteKey,
  onSelect,
  onSelectSite,
}: {
  topology: DciTopologyResponse;
  names: SiteNames;
  timezone: string;
  selectedPairId: string | null;
  selectedSiteKey: string | null;
  onSelect: (pairId: string) => void;
  onSelectSite: (siteKey: string) => void;
}) {
  const summaries = siteSummaries(topology.sites, topology.pairs);
  const pairs = pairsForList(topology.pairs, names);
  return (
    <div className="dci-list">
      <ul className="dci-list__sites" aria-label="אתרים">
        {topology.sites.map((site) => {
          const summary = summaries.get(site.key);
          return (
            <li
              key={site.key}
              className={`dci-list__site${site.key === selectedSiteKey ? " dci-list__site--selected" : ""}`}
            >
              <SiteIcon className="dci-list__site-icon" />
              <button
                type="button"
                className="dci-list__site-open"
                aria-expanded={site.key === selectedSiteKey}
                aria-controls={site.key === selectedSiteKey ? DCI_SITE_DRAWER_ID : undefined}
                onClick={() => onSelectSite(site.key)}
              >
                <bdi className="dci-list__site-name">{site.display_name || site.key}</bdi>
              </button>
              <span className="dci-list__site-meta">
                {summary && summary.peers > 0
                  ? `${summary.peers === 1 ? "קישור אחד" : `${summary.peers} קישורים`} · ${linesText(summary.lines)}`
                  : "אין קישורים"}
              </span>
            </li>
          );
        })}
      </ul>

      {pairs.length === 0 ? (
        <p className="panel__state">המקור אינו מדווח אף קו DCI בין האתרים.</p>
      ) : (
        <div className="dashboard__table-scroll">
          <table className="dashboard__table dci-list__table">
            <caption className="visually-hidden">קישורי DCI במצב הנוכחי</caption>
            <thead>
              <tr>
                <th scope="col">קישור</th>
                <th scope="col">מצב</th>
                <th scope="col">קווים</th>
                <th scope="col">DATA פעילים</th>
                <th scope="col">OOB פעילים</th>
                <th scope="col">{LINE_STATE_LABELS.DOWN}</th>
                <th scope="col">{LINE_STATE_LABELS.UNKNOWN}</th>
                <th scope="col">תצפית אחרונה</th>
              </tr>
            </thead>
            <tbody>
              {pairs.map((pair) => {
                const counts = pairLineCounts(pair);
                const selected = pair.id === selectedPairId;
                return (
                  <tr key={pair.id} className={selected ? "dci-list__row--selected" : undefined}>
                    <th scope="row">
                      <button
                        type="button"
                        className="dci-list__open"
                        aria-label={pairAccessibleName(pair, names)}
                        aria-expanded={selected}
                        aria-controls={selected ? DCI_DRAWER_ID : undefined}
                        data-dci-pair={pair.id}
                        onClick={() => onSelect(pair.id)}
                      >
                        <PairName pair={pair} names={names} />
                      </button>
                    </th>
                    <td>
                      <span className={`dci-pill dci-pill--${stateTone(pair.state)}`}>
                        <StateGlyph state={pair.state} className="dci-pill__glyph" />
                        {PAIR_STATE_LABELS[pair.state]}
                      </span>
                    </td>
                    <td>{pair.line_count}</td>
                    <td>{ratioCell(pair, "DATA")}</td>
                    <td>{ratioCell(pair, "OOB")}</td>
                    <td>{counts.down}</td>
                    <td>{counts.unknown}</td>
                    <td>{formatDayTime(pair.newest_observed_at, timezone)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function DciTopologyPanel({
  topology,
  isPending,
  error,
  refreshFailed,
  onRetry,
  selectedPairId,
  selectedSiteKey,
  onSelect,
  onSelectSite,
  timezone,
  notice,
  onDismissNotice,
}: {
  topology: DciTopologyResponse | undefined;
  isPending: boolean;
  error: unknown;
  /** The last refetch failed while earlier data is still on screen. */
  refreshFailed: boolean;
  onRetry: () => void;
  selectedPairId: string | null;
  selectedSiteKey: string | null;
  onSelect: (pairId: string) => void;
  onSelectSite: (siteKey: string) => void;
  timezone: string;
  notice: string | null;
  onDismissNotice: () => void;
}) {
  // The map is a picture of the whole estate and wants a wide screen; on a phone the list of the same
  // links is what can be read, so that is where it opens (one press brings the map back).
  const [preferred, setPreferred] = useState<"map" | "list">(() =>
    typeof window !== "undefined" && window.innerWidth <= PHONE_WIDTH ? "list" : "map",
  );
  const slots = useMemo(() => (topology ? assignSlots(topology.sites) : null), [topology]);
  const names = useMemo(() => siteNames(topology?.sites ?? []), [topology]);
  const view = slots ? preferred : "list";

  return (
    <section
      className={`panel dci-topology${refreshFailed ? " dci-topology--outdated" : ""}`}
      aria-labelledby={DCI_TOPOLOGY_HEADING_ID}
    >
      <header className="dci-topology__header">
        <div className="dci-topology__title-row">
          <TopologyIcon className="dci-topology__mark" />
          <h2 id={DCI_TOPOLOGY_HEADING_ID} className="panel__title" tabIndex={-1}>
            טופולוגיית DCI
          </h2>
          <span className="dci-chip">מצב נוכחי</span>
        </div>
        {topology ? (
          <p className="dci-topology__meta">
            {topology.source.published_at ? (
              <>
                {"פרסום אחרון מהמקור: "}
                <time dateTime={topology.source.published_at}>
                  {formatClockSeconds(topology.source.published_at, timezone)}
                </time>
                {` (${formatAgo(topology.source.published_at, topology.as_of)})`}
              </>
            ) : (
              "טרם התקבל פרסום מהמקור"
            )}
          </p>
        ) : null}
        <div className="dci-view-toggle" role="group" aria-label="תצוגת הטופולוגיה">
          <button
            type="button"
            className="dci-view-toggle__button"
            aria-pressed={view === "map"}
            disabled={!slots}
            onClick={() => setPreferred("map")}
          >
            <MapIcon className="dci-view-toggle__icon" />
            מפה
          </button>
          <button
            type="button"
            className="dci-view-toggle__button"
            aria-pressed={view === "list"}
            onClick={() => setPreferred("list")}
          >
            <ListIcon className="dci-view-toggle__icon" />
            רשימה
          </button>
        </div>
      </header>

      {notice ? (
        <div className="dci-notice" role="status">
          <span>{notice}</span>
          <button type="button" className="dci-notice__dismiss" onClick={onDismissNotice}>
            הבנתי
          </button>
        </div>
      ) : null}

      {refreshFailed && topology ? (
        <p className="dci-notice dci-notice--warn" role="status">
          {`הרענון האחרון נכשל. מוצג המצב כפי שהתקבל ב-${formatClockSeconds(topology.as_of, timezone)}, והוא עשוי שלא להיות עדכני.`}
        </p>
      ) : null}

      {isPending ? (
        <div className="dci-topology__loading" role="status" aria-label="טוען את הטופולוגיה…">
          <span className="skeleton dci-topology__skeleton" />
          <span className="visually-hidden">טוען את הטופולוגיה…</span>
        </div>
      ) : !topology ? (
        <div className="panel__state panel__state--error" role="alert">
          <p>
            {error instanceof DciInconsistencyError
              ? "נתוני הטופולוגיה שהתקבלו סותרים את עצמם, ולכן אינם מוצגים."
              : "לא ניתן לטעון את טופולוגיית ה-DCI."}
          </p>
          <button type="button" className="panel__retry" onClick={onRetry}>
            נסה שוב
          </button>
        </div>
      ) : view === "map" && slots ? (
        <TopologyMap
          topology={topology}
          slots={slots}
          names={names}
          selectedPairId={selectedPairId}
          selectedSiteKey={selectedSiteKey}
          onSelect={onSelect}
          onSelectSite={onSelectSite}
        />
      ) : (
        <TopologyList
          topology={topology}
          names={names}
          timezone={timezone}
          selectedPairId={selectedPairId}
          selectedSiteKey={selectedSiteKey}
          onSelect={onSelect}
          onSelectSite={onSelectSite}
        />
      )}

      {topology && topology.pairs.length > 0 ? (
        <ul className="dci-legend" aria-label="מקרא מצבי הקישורים">
          {DCI_PAIR_STATES.map((state) => (
            <li key={state} className={`dci-legend__item dci-legend__item--${stateTone(state)}`}>
              <StateGlyph state={state} className="dci-legend__glyph" />
              <strong>{PAIR_STATE_LABELS[state]}</strong>
              <span>{PAIR_STATE_NOTES[state]}</span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
