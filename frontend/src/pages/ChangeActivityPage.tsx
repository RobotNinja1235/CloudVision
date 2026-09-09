import {
  AverageDelayChart,
  AverageOverrunChart,
  ChangeTypeByTeamChart,
} from "@/features/changes/ChangeCharts";
import { ChangeDashboardFilters } from "@/features/changes/ChangeDashboardFilters";
import { ChangeLifecycleFlow } from "@/features/changes/ChangeLifecycleFlow";
import { LinkIcon } from "@/features/changes/icons";
import { useChangeFilters } from "@/features/changes/useChangeFilters";

/**
 * The Change activity dashboard.
 *
 * One filter state, held in the URL, read once here and passed down. Every
 * widget below receives the same `filters` object, so the lifecycle counts,
 * the three charts, both Top-10 tables and every ServiceNow link describe the
 * same population by construction rather than by each deriving it correctly.
 *
 * The page is a composition and nothing else: no fetching, no date arithmetic,
 * no filtering. Each of those belongs to something that can be tested on its
 * own, and a page that did all three would be the only place they could be
 * tested at all.
 *
 * The arrangement is the binding one from `visual-references/page-changes.png`:
 * a shallow title/filter row, a full-width lifecycle card, the two timing cards
 * side by side, and the composition card across the bottom. Overrun leads the
 * analytics row because the page is RTL and the reference puts it on the right.
 */
export function ChangeActivityPage() {
  const filters = useChangeFilters();

  return (
    <section className="page change-dashboard" aria-labelledby="change-dashboard-title">
      <div className="change-dashboard__top">
        <div className="page-head">
          <h1 id="change-dashboard-title" className="page__title">
            פעילויות
            {/* After the text, so the mark sits at the far edge of the line as
                it does in the reference - and bare, not in the tinted chip the
                other dashboards give their emoji, because the reference draws
                a plain blue glyph. */}
            <LinkIcon className="change-dashboard__mark" />
          </h1>
          <p className="page-head__lead">מעקב וניהול פעילויות הענן של הארגון</p>
        </div>
        <ChangeDashboardFilters filters={filters} />
      </div>

      {filters.error ? (
        <p className="panel__state panel__state--error" role="alert">
          {filters.error}
        </p>
      ) : null}

      <ChangeLifecycleFlow filters={filters} />

      <div className="change-dashboard__analytics">
        <AverageOverrunChart filters={filters} />
        <AverageDelayChart filters={filters} />
      </div>

      <ChangeTypeByTeamChart filters={filters} />
    </section>
  );
}
