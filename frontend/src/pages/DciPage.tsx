import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import {
  dciPairKey,
  dciTopologyKey,
  isNotFound,
  useDciHistory,
  useDciPairDetail,
  useDciTopology,
} from "@/api/dci";
import { DciHistorySection, DCI_HISTORY_HEADING_ID } from "@/features/dci/DciHistory";
import { DciPairDrawer } from "@/features/dci/DciPairDrawer";
import { DciSiteDrawer } from "@/features/dci/DciSiteDrawer";
import { DciTopologyPanel } from "@/features/dci/DciTopology";
import { compareSnapshots, compareText, pairLabel, siteNames } from "@/features/dci/presentation";
import { sourceNotices } from "@/features/dci/source";
import { useDciRange } from "@/features/dci/useDciRange";
import { TimeRangeSelector } from "@/features/time-range/TimeRangeSelector";
import { DCI_TIME_PRESETS } from "@/types/timeRange";

/**
 * The DCI lines page (Phase 20): the current topology, the selected pair's
 * circuits or the selected data centre's connections, and the history of a chosen
 * range.
 *
 * **Phase 19 is the only authority.** Which sites and pairs exist, every
 * circuit's state, the pair's health and whether any of it is fresh all arrive
 * from `/api/dci/*`. This page decides layout, words and interaction; it never
 * decides a state, never reaches Grafana, and never fills a gap with a guess.
 *
 * **Now and then are separate.** The topology and the drawers describe the
 * latest accepted publication and refresh every minute on their own. The range
 * reaches only the history section - and its controls sit there, in that
 * section's header, because they are the controls of that section and of nothing
 * above it. Changing the range does not refetch, re-key or redraw the map.
 *
 * **The range is this page's own, and it reaches down to the hour.** The question
 * here is "which line fell, and when", so the selector also offers the last hour,
 * three hours and twelve, and a custom range holds a day *and a time* in each of
 * its two fields. Those are the shared selector's options with more added
 * (`useDciRange`, `DCI_TIME_PRESETS`); they are not offered by the other
 * dashboards, whose questions are about days, and a choice made here is not
 * carried to them.
 *
 * **There is no refresh button.** The page re-reads what CloudVision stored every
 * minute, and CloudVision reads Grafana on its own schedule; a button that
 * re-read the first would imply it re-read the second, and the card that said
 * "checked at 00:55" beside a source that had last been read at 00:53 made that
 * exact mistake. How old the source's reading is, is said where it matters: under
 * the topology's heading.
 *
 * **Selection is local state.** A pair or a site is selected by its stable id,
 * one at a time. If a fresh topology no longer contains it, the drawer closes and
 * the page says why: disappearing is not going down. Deep links are out of scope.
 */
export function DciPage() {
  const dciRange = useDciRange();
  const { range, error: rangeError, timezone } = dciRange;
  const queryClient = useQueryClient();

  const topology = useDciTopology();
  const [selected, setSelected] = useState<{ id: string; label: string } | null>(null);
  const [selectedSite, setSelectedSite] = useState<string | null>(null);
  const [scope, setScope] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const detail = useDciPairDetail(selected?.id ?? null);
  const history = useDciHistory(range, scope);

  const data = topology.data;
  const names = useMemo(() => siteNames(data?.sites ?? []), [data]);
  const pairsById = useMemo(
    () => new Map((data?.pairs ?? []).map((pair) => [pair.id, pair])),
    [data],
  );
  const scopeOptions = useMemo(
    () =>
      (data?.pairs ?? [])
        .map((pair) => ({ id: pair.id, label: pairLabel(pair, names) }))
        .sort((a, b) => compareText(a.label, b.label)),
    [data, names],
  );
  const site = data?.sites.find((candidate) => candidate.key === selectedSite) ?? null;

  /*
   * Reconciled during render rather than in an effect, as the time-range
   * provider does: no frame ever shows a drawer or a filter for a pair or a site
   * the current topology does not contain. Only a *successful* topology counts -
   * a failed refresh says nothing about whether a pair still exists.
   */
  const fresh = topology.isSuccess && data !== undefined;
  if (fresh && selected && !pairsById.has(selected.id)) {
    setSelected(null);
    setNotice(`הקישור ${selected.label} אינו מופיע עוד בטופולוגיה הנוכחית, ולכן פרטיו נסגרו.`);
  }
  if (fresh && selectedSite && site === null) {
    setSelectedSite(null);
    setNotice("האתר שנבחר אינו מופיע עוד בטופולוגיה הנוכחית, ולכן פרטיו נסגרו.");
  }
  if (fresh && scope && !pairsById.has(scope)) {
    setScope(null);
    setNotice("הקישור שנבחר להיסטוריה אינו מופיע עוד בטופולוגיה, וההיסטוריה חזרה לכל הקישורים.");
  }
  if (scope && isNotFound(history.error)) {
    setScope(null);
    setNotice("הקישור שנבחר להיסטוריה לא נמצא, וההיסטוריה חזרה לכל הקישורים.");
  }

  /*
   * A publication can land between the topology request and the pair request.
   * That is not a contradiction - it is two snapshots - so the older of the two
   * is refetched until they describe the same publication. Only a disagreement
   * *within* one publication is shown as an error.
   */
  const relation = data && detail.data ? compareSnapshots(data, detail.data) : null;
  const shownRun = data?.source.published_run_id;
  const detailRun = detail.data?.source.published_run_id;
  useEffect(() => {
    if (relation === "detail-newer") {
      void queryClient.invalidateQueries({ queryKey: dciTopologyKey, exact: true });
    } else if (relation === "topology-newer" && selected) {
      void queryClient.invalidateQueries({ queryKey: dciPairKey(selected.id), exact: true });
    }
    // Keyed on the two publication ids, so each mismatch triggers one refetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [relation, shownRun, detailRun]);

  /** One drawer at a time: opening a pair closes the site, and the other way round. */
  const select = (pairId: string) => {
    setNotice(null);
    setSelectedSite(null);
    if (selected?.id === pairId) {
      setSelected(null);
      return;
    }
    const pair = pairsById.get(pairId);
    setSelected({ id: pairId, label: pair ? pairLabel(pair, names) : pairId });
  };

  const selectSite = (siteKey: string) => {
    setNotice(null);
    setSelected(null);
    setSelectedSite((current) => (current === siteKey ? null : siteKey));
  };

  const showHistoryFor = (pairId: string) => {
    setScope(pairId);
    document.getElementById(DCI_HISTORY_HEADING_ID)?.focus();
  };

  const notices = data ? sourceNotices(data, timezone) : [];
  const scopeLabel = scope
    ? (scopeOptions.find((option) => option.id === scope)?.label ?? "קישור נבחר")
    : "כל הקישורים";

  return (
    <main
      className={`page all-dashboards-and-big-project dci-page${selected || site ? " dci-page--drawer-open" : ""}`}
      aria-labelledby="dci-title"
    >
      {/* A plain title, not the statistics header: this page has no filter for
          the picture above - the picture is always now - so there is no band to
          carry one. Its range and scope are the history's, and live there. */}
      <header className="dci-intro">
        <h1 id="dci-title" className="dci-intro__title">
          קווי הDCI
        </h1>
        <p className="dci-intro__lead">ניטור קווי הDCI בין חוות השרתים</p>
      </header>

      {notices.length > 0 ? (
        <div className="dci-banners">
          {notices.map((item) => (
            <p key={item.key} className={`dci-banner dci-banner--${item.tone}`} role="status">
              {item.text}
            </p>
          ))}
        </div>
      ) : null}

      <DciTopologyPanel
        topology={data}
        isPending={topology.isPending}
        error={topology.error}
        refreshFailed={topology.isError && data !== undefined}
        onRetry={() => void topology.refetch()}
        selectedPairId={selected?.id ?? null}
        selectedSiteKey={site?.key ?? null}
        onSelect={select}
        onSelectSite={selectSite}
        timezone={timezone}
        notice={notice}
        onDismissNotice={() => setNotice(null)}
      />

      <DciHistorySection
        query={history}
        range={range}
        rangeError={rangeError}
        scopeLabel={scopeLabel}
        names={names}
        pairsById={pairsById}
        zone={timezone}
        filters={
          <div className="stats-filters dci-history__filters" data-testid="stats-filters">
            {/* The shared selector, not a copy: every dashboard mounts it and
                must agree on what "last month" means. This page hands it its own
                state and its own options - the hour presets, and a date and a
                time in each custom field. */}
            <TimeRangeSelector
              state={dciRange}
              presets={DCI_TIME_PRESETS}
              customInput="datetime-local"
              showAppliedWindow={false}
            />
            <div className="stats-filters__field">
              <label className="stats-filters__label" htmlFor="dci-history-scope">
                היקף ההיסטוריה
              </label>
              <select
                id="dci-history-scope"
                className="stats-filters__select stats-filters__select--dci-scope"
                value={scope ?? ""}
                onChange={(event) => {
                  setNotice(null);
                  setScope(event.target.value || null);
                }}
              >
                <option value="">כל הקישורים</option>
                {scopeOptions.map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
        }
      />

      {selected ? (
        <DciPairDrawer
          pairId={selected.id}
          summary={pairsById.get(selected.id)}
          names={names}
          detail={detail.data}
          isPending={detail.isPending}
          error={detail.error}
          contradiction={relation === "contradiction"}
          onRetry={() => void detail.refetch()}
          onClose={() => setSelected(null)}
          onShowHistory={() => showHistoryFor(selected.id)}
          timeZone={timezone}
          topologyAsOf={data?.as_of ?? ""}
          availableMetrics={data?.available_metrics ?? []}
        />
      ) : null}

      {site && data ? (
        <DciSiteDrawer
          site={site}
          pairs={data.pairs}
          names={names}
          asOf={data.as_of}
          publishedAt={data.source.published_at}
          timeZone={timezone}
          onClose={() => setSelectedSite(null)}
          onOpenPair={select}
        />
      ) : null}
    </main>
  );
}
