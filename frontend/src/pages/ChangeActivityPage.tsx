import {
  AverageDelayChart,
  AverageOverrunChart,
  ChangeTypeByTeamChart,
} from "@/features/changes/ChangeCharts";
import { ChangeDashboardFilters } from "@/features/changes/ChangeDashboardFilters";
import { ChangeLifecycleFlow } from "@/features/changes/ChangeLifecycleFlow";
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
 * The previous KPI-card layout is gone rather than kept above this. Two
 * dashboards on one page, filtered differently - the old cards had no team
 * filter and were not completed-only - would put two answers to the same
 * question in front of the reader with nothing to say which was meant.
 */
export function ChangeActivityPage() {
  const filters = useChangeFilters();

  return (
    <section className="page change-dashboard" aria-labelledby="change-dashboard-title">
      <div className="change-dashboard__sticky">
        <div className="page-head">
          <h1 id="change-dashboard-title" className="page__title">
            <span className="page-head__mark" aria-hidden="true">
              🔗
            </span>
            פעילויות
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

      <div className="change-dashboard__charts">
        <AverageDelayChart filters={filters} />
        <AverageOverrunChart filters={filters} />
        <ChangeTypeByTeamChart filters={filters} />
      </div>
    </section>
  );
}
