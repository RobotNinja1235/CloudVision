import type { UseQueryResult } from "@tanstack/react-query";
import { useId, useState } from "react";

import { useGrafanaOverview, usePostgresOverview, useServiceNowQueries } from "@/api/sessions";
import { ModalDialog } from "@/components/ModalDialog";

import { GrafanaPanel } from "./GrafanaPanel";
import { PostgresPanel } from "./PostgresPanel";
import { QueryIcon, RefreshIcon, TablesIcon } from "./queriesKit";
import { ServiceNowPane, type ServiceNowCategory } from "./ServiceNowQueries";
import { SOURCE_ORDER, SOURCES, type SourceKind } from "./sourcesCatalog";

/**
 * The window behind the marks of the knowledge-sources popup (the owner, 2026-11-21): one window with
 * a category for each place CloudVision's information passes through - ServiceNow, Grafana, and the
 * Postgres database it is kept in.
 *
 * Every category answers the same question - *what is in this, and is it what I think it is?* - from
 * what CloudVision itself recorded: nothing here sends a request to ServiceNow or to Grafana, and the
 * database is only counted. A category asks for its data only while it is the one on show, so opening
 * the window costs what its first category costs.
 */

/**
 * The mark beside a source's name in the popup: opens this window on that source.
 *
 * The same size and manner as the link to the source itself, so the two read as a pair; a button, not
 * a link, because it opens something here rather than going somewhere. ServiceNow's and Grafana's draw
 * a console (the request, the thing typed and sent); the database's draws a table, which is what is in
 * it.
 */
export function SourceButton({ source, onOpen }: { source: SourceKind; onOpen: () => void }) {
  const { title } = SOURCES[source];
  return (
    <button
      type="button"
      className="knowledge__link knowledge__link--button"
      data-source={source}
      aria-label={title}
      title={title}
      aria-haspopup="dialog"
      onClick={onOpen}
    >
      {source === "postgres" ? (
        <TablesIcon className="knowledge__link-icon" />
      ) : (
        <QueryIcon className="knowledge__link-icon" />
      )}
    </button>
  );
}

/** A category waiting for its answer, or not getting one: the same two states for all three. */
function Waiting({ what }: { what: string }) {
  return (
    <div role="status" className="sn-queries__state">
      <span className="visually-hidden">{what}</span>
      {[0, 1, 2].map((index) => (
        <span key={index} className="skeleton sn-queries__skeleton" />
      ))}
    </div>
  );
}

function Failed({ what, retry }: { what: string; retry: () => void }) {
  return (
    <div role="alert" className="sn-queries__state">
      {what}
      <button type="button" className="panel__retry" onClick={retry}>
        ניסיון נוסף
      </button>
    </div>
  );
}

function Pane<T>({
  query,
  waiting,
  failed,
  children,
  label,
}: {
  query: UseQueryResult<T>;
  waiting: string;
  failed: string;
  label: string;
  children: (data: T) => React.ReactNode;
}) {
  return (
    <div
      className="sn-queries__body"
      data-pane={label}
      aria-busy={query.isFetching ? true : undefined}
    >
      {query.isPending ? (
        <Waiting what={waiting} />
      ) : query.isError || query.data === undefined ? (
        <Failed what={failed} retry={() => void query.refetch()} />
      ) : (
        children(query.data)
      )}
    </div>
  );
}

export function SourcesDialog({
  onClose,
  initialSource = "servicenow",
}: {
  onClose: () => void;
  initialSource?: SourceKind;
}) {
  const titleId = useId();
  const [source, setSource] = useState<SourceKind>(initialSource);
  // Kept here and not in the ServiceNow category: the list the reader chose is still the one on show
  // when they look at another source and come back.
  const [category, setCategory] = useState<ServiceNowCategory>("hourly");
  const servicenow = useServiceNowQueries(source === "servicenow");
  const grafana = useGrafanaOverview(source === "grafana");
  const postgres = usePostgresOverview(source === "postgres");
  const active = source === "servicenow" ? servicenow : source === "grafana" ? grafana : postgres;
  const info = SOURCES[source];

  return (
    <ModalDialog titleId={titleId} onClose={onClose} className="sn-queries">
      <header className="sn-queries__header">
        {/* First, so on a page that reads right to left it is the rightmost thing in the header. */}
        <button type="button" className="sn-queries__close" aria-label="סגירה" onClick={onClose}>
          <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </button>
        <div className="sn-queries__heading">
          <div className="sn-queries__headline">
            <h2 id={titleId} className="sn-queries__title" tabIndex={-1}>
              {info.title}
            </h2>
            <p className="sn-queries__lede">{info.lede}</p>
          </div>
        </div>
        <button
          type="button"
          className="sn-queries__refresh"
          disabled={active.isFetching}
          onClick={() => void active.refetch()}
        >
          <RefreshIcon className="sn-queries__refresh-icon" />
          {active.isFetching ? "מרענן…" : "רענון"}
        </button>
      </header>

      <div className="sn-sources" role="tablist" aria-label="מקורות המידע">
        {SOURCE_ORDER.map((name, index) => {
          const selected = source === name;
          return (
            <button
              key={name}
              type="button"
              role="tab"
              id={`${titleId}-source-${name}`}
              aria-selected={selected}
              aria-controls={`${titleId}-source-panel`}
              tabIndex={selected ? 0 : -1}
              className="sn-sources__tab"
              data-source={name}
              onClick={() => setSource(name)}
              onKeyDown={(event) => {
                // The page runs right to left: the left arrow goes on, the right one goes back.
                const step = event.key === "ArrowLeft" ? 1 : event.key === "ArrowRight" ? -1 : 0;
                if (step === 0) {
                  return;
                }
                event.preventDefault();
                const next =
                  SOURCE_ORDER[(index + step + SOURCE_ORDER.length) % SOURCE_ORDER.length];
                if (next) {
                  setSource(next);
                  document.getElementById(`${titleId}-source-${next}`)?.focus();
                }
              }}
            >
              <img
                className="sn-sources__logo"
                src={SOURCES[name].logo}
                alt=""
                aria-hidden="true"
              />
              {SOURCES[name].name}
            </button>
          );
        })}
      </div>

      <div
        className="sn-queries__pane"
        id={`${titleId}-source-panel`}
        role="tabpanel"
        aria-labelledby={`${titleId}-source-${source}`}
      >
        {source === "servicenow" ? (
          <ServiceNowPane query={servicenow} category={category} onCategory={setCategory} />
        ) : source === "grafana" ? (
          <Pane
            query={grafana}
            label="grafana"
            waiting="טוען את מה ש־Grafana החזיר…"
            failed="לא ניתן לטעון את הבקשות ל־Grafana."
          >
            {(data) => <GrafanaPanel data={data} />}
          </Pane>
        ) : (
          <Pane
            query={postgres}
            label="postgres"
            waiting="סופר את הטבלאות…"
            failed="לא ניתן לטעון את רשימת הטבלאות."
          >
            {(data) => <PostgresPanel data={data} />}
          </Pane>
        )}
      </div>
    </ModalDialog>
  );
}
