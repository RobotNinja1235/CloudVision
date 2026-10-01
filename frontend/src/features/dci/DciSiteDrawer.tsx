import { useEffect, useRef } from "react";

import type { DciPairSummary, DciSite } from "@/types/dci";

import { DCI_SITE_DRAWER_ID, DCI_TOPOLOGY_HEADING_ID } from "./DciTopology";
import { FellAt } from "./DciPairDrawer";
import { formatAgo, formatClock } from "./formatting";
import { CloseIcon, SiteIcon, StateGlyph } from "./icons";
import { PAIR_STATE_LABELS, PAIR_STATE_NOTES } from "./labels";
import {
  familyRatios,
  linesText,
  pairsOfSite,
  siteName,
  stateTone,
  worseOf,
  type SiteNames,
} from "./presentation";

/**
 * One data centre, and what is known about it right now.
 *
 * A site is not a thing the source reports state for - it reports circuits, and a
 * site is where some of them end - so everything here is read off the pairs the
 * topology already returned: how many connections end here, how healthy the worst
 * of them is, how many lines are left in each family, and which lines are down
 * and since when. Nothing is computed that the backend did not already say, and a
 * site with no connection says so rather than being called healthy.
 *
 * It is the same kind of surface as the pair drawer - non-modal, on the physical
 * right, Escape closes it and focus returns to the card that opened it - and only
 * one of the two is open at a time. Each connection in it is a button that opens
 * that pair's drawer, where its lines are.
 */

const TITLE_ID = "dci-site-drawer-title";

function ConnectionRow({
  pair,
  peer,
  names,
  asOf,
  timeZone,
  onOpenPair,
}: {
  pair: DciPairSummary;
  peer: string;
  names: SiteNames;
  asOf: string;
  timeZone: string;
  onOpenPair: (pairId: string) => void;
}) {
  return (
    <li className={`dci-connection dci-connection--${stateTone(pair.state)}`}>
      <button
        type="button"
        className="dci-connection__open"
        data-dci-pair-open={pair.id}
        onClick={() => onOpenPair(pair.id)}
      >
        <span className="dci-connection__head">
          <bdi className="dci-connection__peer">{siteName(names, peer)}</bdi>
          <span className={`dci-pill dci-pill--${stateTone(pair.state)}`}>
            <StateGlyph state={pair.state} className="dci-pill__glyph" />
            {PAIR_STATE_LABELS[pair.state]}
          </span>
        </span>
        <span className="dci-connection__ratios">
          {familyRatios(pair).map((ratio) => (
            <span
              key={ratio.family}
              className={`dci-ratio dci-ratio--${stateTone(ratio.state)}`}
              title={`${ratio.up} מתוך ${ratio.total} קווי ${ratio.family} פעילים`}
            >
              <bdi>{`${ratio.family} ${ratio.up}/${ratio.total}`}</bdi>
            </span>
          ))}
          <span className="dci-connection__lines">{linesText(pair.line_count)}</span>
        </span>
      </button>
      {pair.down_lines.length > 0 ? (
        <ul className="dci-connection__down" aria-label="קווים שלמטה">
          {pair.down_lines.map((line) => (
            <li key={line.key}>
              <span className="dci-connection__down-name">
                <bdi>{line.display_name || line.key}</bdi>
                {` · ${line.family}`}
              </span>
              <FellAt fell={line} asOf={asOf} timeZone={timeZone} />
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

export function DciSiteDrawer({
  site,
  pairs,
  names,
  asOf,
  publishedAt,
  timeZone,
  onClose,
  onOpenPair,
}: {
  site: DciSite;
  /** Every pair in the topology; the drawer keeps the ones that end at this site. */
  pairs: readonly DciPairSummary[];
  names: SiteNames;
  asOf: string;
  publishedAt: string | null;
  timeZone: string;
  onClose: () => void;
  onOpenPair: (pairId: string) => void;
}) {
  const headingRef = useRef<HTMLHeadingElement>(null);
  const openedFor = useRef(site.key);
  openedFor.current = site.key;
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // Focus follows a new selection into the drawer.
  useEffect(() => {
    headingRef.current?.focus();
  }, [site.key]);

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

  // On close, focus goes back to the card that opened the drawer - when focus
  // was in the drawer. A reader who had moved elsewhere keeps their place.
  useEffect(
    () => () => {
      const active = document.activeElement;
      if (active && active !== document.body) return;
      const card = Array.from(document.querySelectorAll<HTMLElement>("[data-dci-site]")).find(
        (element) => element.dataset.dciSite === openedFor.current,
      );
      (
        card?.querySelector<HTMLElement>("button") ??
        document.getElementById(DCI_TOPOLOGY_HEADING_ID)
      )?.focus();
    },
    [],
  );

  const mine = pairsOfSite(site.key, pairs, names);
  const lines = mine.reduce((total, { pair }) => total + pair.line_count, 0);
  const down = mine.reduce((total, { pair }) => total + pair.down_lines.length, 0);
  const worst = mine.length > 0 ? mine.map(({ pair }) => pair.state).reduce(worseOf) : null;
  const name = site.display_name || site.key;

  return (
    <aside
      id={DCI_SITE_DRAWER_ID}
      className="dci-drawer dci-site-drawer"
      role="dialog"
      aria-modal="false"
      aria-labelledby={TITLE_ID}
    >
      <header className="dci-drawer__header">
        <h2 id={TITLE_ID} ref={headingRef} className="dci-drawer__title" tabIndex={-1}>
          <SiteIcon className="dci-site-drawer__icon" />
          <bdi className="dci-drawer__site" title={name}>
            {name}
          </bdi>
        </h2>
        <button
          type="button"
          className="dci-drawer__close"
          aria-label="סגירת פרטי האתר"
          onClick={onClose}
        >
          <CloseIcon className="dci-drawer__close-icon" />
        </button>
      </header>

      <div className="dci-drawer__body">
        {worst === null ? (
          <p className="dci-drawer__note">
            אין כרגע אף קו DCI שמסתיים באתר הזה, ולכן אין לו מצב להציג. אתר ללא קווים אינו מסומן
            כתקין.
          </p>
        ) : (
          <div className={`dci-drawer__summary dci-drawer__summary--${stateTone(worst)}`}>
            <p className="dci-drawer__state">
              <StateGlyph state={worst} className="dci-drawer__state-glyph" />
              <strong>{PAIR_STATE_LABELS[worst]}</strong>
              <span>{`המצב של הקישור הגרוע ביותר: ${PAIR_STATE_NOTES[worst]}`}</span>
            </p>
            <dl className="dci-drawer__facts">
              <div>
                <dt>קישורים</dt>
                <dd>{mine.length}</dd>
              </div>
              <div>
                <dt>קווים</dt>
                <dd>{lines}</dd>
              </div>
              <div>
                <dt>קווים שלמטה</dt>
                <dd>{down}</dd>
              </div>
            </dl>
            <p className="dci-drawer__freshness">
              {publishedAt
                ? `פרסום אחרון מהמקור: ${formatClock(publishedAt, timeZone)} (${formatAgo(publishedAt, asOf)})`
                : "טרם התקבל פרסום מהמקור"}
            </p>
          </div>
        )}

        {mine.length > 0 ? (
          <section className="dci-family" aria-labelledby="dci-site-connections">
            <header className="dci-family__header">
              <h3 id="dci-site-connections" className="dci-family__title">
                קישורים של האתר
              </h3>
            </header>
            <ul className="dci-connections">
              {mine.map(({ pair, peer }) => (
                <ConnectionRow
                  key={pair.id}
                  pair={pair}
                  peer={peer}
                  names={names}
                  asOf={asOf}
                  timeZone={timeZone}
                  onOpenPair={onOpenPair}
                />
              ))}
            </ul>
          </section>
        ) : null}
      </div>
    </aside>
  );
}
