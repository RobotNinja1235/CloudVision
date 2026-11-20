import {
  AverageDelayChart,
  AverageOverrunChart,
  ChangeTypeByTeamChart,
} from "@/features/changes/ChangeCharts";
import { ChangeTeamFilter } from "@/features/changes/ChangeDashboardFilters";
import { ChangeLifecycleFlow } from "@/features/changes/ChangeLifecycleFlow";
import { OpenRecordDialog } from "@/features/dashboards/OpenRecordDialog";
import { buildServiceNowTableUrl } from "@/features/changes/serviceNowLinks";
import { useChangeFilters } from "@/features/changes/useChangeFilters";
import { StatisticsHeader } from "@/features/statistics/StatisticsHeader";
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
    <section
      className="page all-dashboards-and-big-project changes-page"
      aria-labelledby="all-dashboards-and-big-project-title"
    >
      {/* The shared header, which this page's own design became. The mark is a
          link to the whole `change_request` list, unfiltered; without a
          configured instance the header renders no mark at all, because the
          product's convention throughout is that a link to nowhere is worse
          than no link - it looks like it should work. */}
      <StatisticsHeader
        titleId="all-dashboards-and-big-project-title"
        title="פעילויות"
        lead="ניתוח ומעקב אחר פעילויות הענן"
        sourceUrl={allActivities}
        sourceLabel={ALL_ACTIVITIES_LABEL}
        searchPage="changes"
        rangeState={filters}
        team={<ChangeTeamFilter filters={filters} />}
      />

      {/* The unresolvable-range message is the selector's, not the page's.
          Both used to render it and a reader saw the same sentence twice; it
          belongs beside the control that is wrong. For a range that does not
          resolve nothing below the header is shown, as on Tickets, Requests and
          Problems: the header keeps the filter, the one control that can fix it. */}
      {filters.error ? null : (
        <>
          <ChangeLifecycleFlow filters={filters} />

          {/* This page's own row, under this page's own class. The shared
              `all-dashboards-and-big-project` layer it sits inside is the frame and
              the background that five routes share; the two timing cards are the
              Changes dashboard's alone. */}
          <div className="changes-analytics">
            <AverageOverrunChart filters={filters} />
            <AverageDelayChart filters={filters} />
          </div>

          <ChangeTypeByTeamChart filters={filters} />
        </>
      )}

      {/* The activity the address names (`?activity=<sys_id>`), whatever the range: the same record
          dialog the coordination page has, without the meeting's approval, which is decided there. */}
      <OpenRecordDialog kinds={["activity"]} />
    </section>
  );
}
