import type { ReactNode } from "react";

import type { SearchPage } from "@/api/dashboards";
import { LinkIcon } from "@/features/changes/icons";
import { usePageSearchControl } from "@/features/search/pageSearchContext";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import type { TimeRangeState } from "@/features/time-range/timeRangeState";
import type { TimePreset } from "@/types/timeRange";

/**
 * The one header every Cloud Statistics page wears.
 *
 * Four dashboards had four headers. They had drifted in every way a header can:
 * Changes put its source link bare beside the title and the other three put an
 * emoji in a tinted chip; Changes carried its range control in a filter card on
 * the page and the others took it from a floating shell toolbar; three printed
 * a "הטווח שהוחל: …" sentence that restated the control sitting directly above
 * it, and Changes did not.
 *
 * So there is one component, and the differences that remain are differences in
 * the *data*, not in the chrome:
 *
 * **`sourceUrl`** renders the source-link mark. Absent - because the instance is
 * not configured - it renders nothing rather than a dead link, which is the
 * product's convention throughout: a link to nowhere is worse than no link,
 * because it looks like it should work.
 *
 * **`team`** renders the team filter. Only the Change dashboard passes one, and
 * that is a fact about the API rather than about the header: Incident and
 * Request Item expose no team parameter on any endpoint, so a team control on
 * those pages could only be decoration that changes nothing. Giving them one
 * means adding query parameters to six endpoints each, which is a data contract
 * change and not a visual standardisation.
 *
 * **Sticky, and actually sticky.** `position: sticky` on an element inside an
 * ancestor with `overflow` set is silently inert, which is how a header comes to
 * carry the class and not the behaviour - so the CSS keeps the scroll container
 * the document itself, and a browser test scrolls the real page rather than
 * asserting the class name.
 *
 * The applied-window sentence is off, which is the behaviour the Change
 * dashboard already had and the other three now inherit. On a floating toolbar
 * that sentence was the only thing saying what the preset resolved to; in a
 * header where the preset sits in its own labelled field, a sentence beneath it
 * reads as a third control saying the same thing twice - and on three of the
 * four pages it was said twice already, once by the sentence and once by a
 * "הטווח שהוחל: …" line the page printed itself.
 *
 * The timezone is **not** narrated here either, deliberately. It remains the
 * authority every date on the page resolves in - it is in the range state, it
 * decides every bucket and every rendered instant, and `TimeRangeSelector`
 * still names it wherever the applied window is shown. What it stops being is
 * chrome under a control that does not need explaining.
 */
export function StatisticsHeader({
  titleId,
  title,
  lead,
  sourceUrl,
  sourceLabel,
  rangeState,
  team,
  filters,
  compact = false,
  wide = false,
  presetLabels,
  searchPage,
  children,
}: {
  /** The id the page's landmark is labelled by. */
  titleId: string;
  title: string;
  lead: string;
  /** The ServiceNow list this page is a view of, when one is configured. */
  sourceUrl?: string | null;
  sourceLabel?: string;
  /**
   * Where the range selection is read from and written to. The Change
   * dashboard keeps its filters in the URL and must pass its own; everything
   * else uses the shared provider.
   */
  rangeState?: TimeRangeState;
  /** The team filter, for the one dashboard whose API supports one. */
  team?: ReactNode;
  /**
   * Further fields inside the same filter card, for a page whose API takes a
   * filter of its own - the DCI history scope. Same rule as `team`: a field is
   * here only when the endpoints behind the page actually accept it.
   */
  filters?: ReactNode;
  /**
   * The card holds the range and nothing else (Big Project), so it is as wide as
   * that needs - 26rem, and 43rem while a custom range adds its two date fields -
   * instead of the 44rem the pages with a team field beside the range share out.
   */
  compact?: boolean;
  /**
   * The card carries three fields (range, team, impact) and is as wide as the reference draws it,
   * instead of the 44rem the two-field pages share. A modifier on the header, so every rule that
   * widens it lives in the page's own stylesheet.
   */
  wide?: boolean;
  /** Other words for some range presets, for a page that says them differently. */
  presetLabels?: Partial<Record<TimePreset, string>>;
  /**
   * The list of records this page is about, for the pages that have one. Its title is then the way
   * into the search on that list: a click on the word opens "חיפוש <records> בServiceNow".
   */
  searchPage?: SearchPage;
  /** Anything else the page wants in the sticky region. */
  children?: ReactNode;
}) {
  const search = usePageSearchControl();
  return (
    <header className={`stats-header${wide ? " stats-header--wide" : ""}`}>
      <div className="stats-header__inner">
        <div className="stats-header__identity">
          <h1 id={titleId} className="stats-header__title">
            {search && searchPage ? (
              <span className="stats-header__search-pair">
                <button
                  type="button"
                  className="stats-header__title-button"
                  title={search.label(searchPage)}
                  aria-haspopup="dialog"
                  onClick={() => search.open(searchPage)}
                >
                  {title}
                </button>
                {/* The same way into the search, drawn: a magnifier beside the word. The word is the
                    control for the keyboard and for a screen reader, so this one is for the pointer
                    only; the two light up together, because they are one thing. */}
                <button
                  type="button"
                  className="stats-header__search-button"
                  title={search.label(searchPage)}
                  tabIndex={-1}
                  aria-hidden="true"
                  onClick={() => search.open(searchPage)}
                >
                  <svg
                    className="stats-header__search-icon"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2.2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    focusable="false"
                  >
                    <circle cx="10.5" cy="10.5" r="6.5" />
                    <path d="m15.4 15.4 5 5" />
                  </svg>
                </button>
              </span>
            ) : (
              title
            )}
            {sourceUrl ? (
              <a
                className="stats-header__mark-link"
                href={sourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={sourceLabel}
              >
                <LinkIcon className="stats-header__mark" />
              </a>
            ) : null}
          </h1>
          <p className="stats-header__lead">{lead}</p>
        </div>

        <div
          className={`stats-header__controls${compact ? " stats-header__controls--compact" : ""}`}
        >
          <div className="stats-filters" data-testid="stats-filters">
            {/* The shared selector, not a copy. Four dashboards mount it and
                must agree on what "last month" means; a second implementation
                written to match a card's appearance is exactly where they would
                start to differ. */}
            <TimeRangeSelector state={rangeState} showAppliedWindow={false} labels={presetLabels} />
            {team}
            {filters}
          </div>
          {children}
        </div>
      </div>
    </header>
  );
}
