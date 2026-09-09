import {
  AverageDelayChart,
  AverageOverrunChart,
  ChangeTypeByTeamChart,
} from "@/features/changes/ChangeCharts";
import { ChangeDashboardFilters } from "@/features/changes/ChangeDashboardFilters";
import { ChangeLifecycleFlow } from "@/features/changes/ChangeLifecycleFlow";
import { LinkIcon } from "@/features/changes/icons";
import { buildServiceNowTableUrl } from "@/features/changes/serviceNowLinks";
import { useChangeFilters } from "@/features/changes/useChangeFilters";
import { useUiConfig } from "@/api/uiConfig";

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
/** The mark's own label; the icon carries no text of its own. */
export const ALL_ACTIVITIES_LABEL = "פתח את כל הפעילויות ב-ServiceNow";

export function ChangeActivityPage() {
  const filters = useChangeFilters();
  const { data: config } = useUiConfig();
  const allActivities = buildServiceNowTableUrl(config?.servicenow_base_url ?? null);

  return (
    <section className="page change-dashboard" aria-labelledby="change-dashboard-title">
      <div className="change-dashboard__top">
        <div className="page-head">
          <h1 id="change-dashboard-title" className="page__title">
            פעילויות
            {/* After the text, so the mark sits at the far edge of the line as
                it does in the reference - and bare, not in the tinted chip the
                other dashboards give their emoji, because the reference draws
                a plain blue glyph.

                It is a link to the whole `change_request` list, unfiltered.
                Without a configured instance it stays what it was, a mark:
                the product's convention throughout is that a link to nowhere
                is worse than no link, because it looks like it should work. */}
            {allActivities ? (
              <a
                className="change-dashboard__mark-link"
                href={allActivities}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={ALL_ACTIVITIES_LABEL}
              >
                <LinkIcon className="change-dashboard__mark" />
              </a>
            ) : (
              <LinkIcon className="change-dashboard__mark" />
            )}
          </h1>
          <p className="page-head__lead">מעקב וניהול פעילויות הענן של הארגון</p>
        </div>
        <ChangeDashboardFilters filters={filters} />
      </div>

      {/* The unresolvable-range message is the selector's, not the page's.
          Both used to render it and a reader saw the same sentence twice; it
          belongs beside the control that is wrong. */}

      <ChangeLifecycleFlow filters={filters} />

      <div className="change-dashboard__analytics">
        <AverageOverrunChart filters={filters} />
        <AverageDelayChart filters={filters} />
      </div>

      <ChangeTypeByTeamChart filters={filters} />
    </section>
  );
}
