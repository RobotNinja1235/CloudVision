import { useId, useMemo, useRef, useState } from "react";

import { useGrafanaOutput } from "@/api/sessions";
import { useAppTimeZone } from "@/api/uiConfig";
import type {
  GrafanaCapture,
  GrafanaContractRow,
  GrafanaOverview,
  GrafanaPhase,
} from "@/types/sessions";

import { SummaryView } from "./GrafanaSummaryView";
import {
  errorWords,
  everyWords,
  outcome,
  purposeInfo,
  schemaReport,
  type Tone,
} from "./grafanaWords";
import { formatBytes, indentJson } from "./jsonText";
import { CheckIcon, ChevronIcon, CopyIcon, DownloadIcon, Json } from "./queriesKit";
import { formatWhen } from "./queriesFormat";
import { useCopy } from "./useCopy";

/**
 * The "Grafana" category of the sources window (the owner, 2026-11-21).
 *
 * The company's Grafana answers differently from the one the DCI source was written against, and the
 * first step to working with it is seeing what it returns. So this shows, in order: what the
 * deployment is told and what the DCI sync last did; which of the fields the source needs were found
 * in what Grafana returned (and every field it returned, which is the list a mapping is made from);
 * and every request that left for Grafana - the DCI sync's own and the wider reading of the whole
 * dashboard - each with a summary of its answer, the request that was sent, and the answer itself as
 * Grafana wrote it, to read, copy or save.
 *
 * Everything is read from the database: opening this sends nothing to Grafana. The token is never
 * here - it was never kept.
 */

const ROLE_WORDS: Record<string, string> = {
  site: "אתר",
  peer: "אתר מקביל",
  line: "קו",
  type: "סוג הקו",
  status: "סטטוס",
  time: "זמן",
};

const STATE_WORDS = {
  configured: "מוגדר",
  inspect_only: "מספיק לצפייה",
  not_configured: "לא מוגדר",
} as const;

function Chip({ tone, children }: { tone: Tone | "accent" | "plain"; children: React.ReactNode }) {
  return <span className={`gf-chip gf-chip--${tone}`}>{children}</span>;
}

function Code({ children }: { children: React.ReactNode }) {
  return (
    <code className="gf-code" dir="ltr">
      {children}
    </code>
  );
}

// --- the connection ----------------------------------------------------------------------------

function RunLine({ data, timeZone }: { data: GrafanaOverview; timeZone: string }) {
  const run = data.sync.last_run;
  if (run === null) {
    return <span>עוד לא רץ</span>;
  }
  const when = formatWhen(run.finished_at ?? run.started_at, timeZone);
  const tone: Tone = run.status === "succeeded" ? "ok" : run.status === "failed" ? "bad" : "warn";
  const words =
    run.status === "succeeded" ? "הצליח" : run.status === "failed" ? "נכשל" : "מתבצע כעת";
  return (
    <span className="gf-run">
      <Chip tone={tone}>{words}</Chip>
      {when ? <bdi dir="ltr">{when.short}</bdi> : null}
      {run.status === "succeeded" ? (
        <span className="gf-muted">
          {run.records_seen === 1 ? "שורה אחת" : `${run.records_seen} שורות`}
        </span>
      ) : null}
    </span>
  );
}

function Connection({ data, timeZone }: { data: GrafanaOverview; timeZone: string }) {
  const { config, sync, inventory, inspection } = data;
  const copy = useCopy();
  const run = sync.last_run;
  const success = formatWhen(sync.last_success_at, timeZone)?.short;
  const observed = formatWhen(inventory.last_observation_at, timeZone)?.short;
  const inspected = formatWhen(inspection.last_at, timeZone)?.short;
  const next = formatWhen(inspection.next_at, timeZone)?.short;
  const dashboard = data.captures.find(
    (capture) => capture.purpose === "dashboard" && capture.summary.kind === "dashboard",
  )?.summary;
  const title = dashboard?.kind === "dashboard" ? dashboard.title : null;
  const link = config.dashboard_url ?? config.url;

  return (
    <div className="gf-card gf-connection" data-state={config.state}>
      <div className="gf-connection__head">
        <Chip
          tone={
            config.state === "configured"
              ? "ok"
              : config.state === "inspect_only"
                ? "warn"
                : "quiet"
          }
        >
          {STATE_WORDS[config.state]}
        </Chip>
        {config.host ? (
          <bdi dir="ltr" className="gf-host">
            {config.host}
          </bdi>
        ) : null}
        <span className="gf-connection__actions">
          {link ? (
            <a className="gf-button" href={link} target="_blank" rel="noopener noreferrer">
              פתיחה ב־Grafana
            </a>
          ) : null}
          {data.captures.length > 0 ? (
            <button
              type="button"
              className="gf-button"
              onClick={() => void copy.copy(schemaReport(data))}
            >
              {copy.state === "done" ? <CheckIcon /> : <CopyIcon />}
              {copy.state === "done"
                ? "הועתק"
                : copy.state === "failed"
                  ? "ההעתקה נחסמה"
                  : "העתקת מבנה הנתונים"}
            </button>
          ) : null}
        </span>
      </div>

      <dl className="gf-grid">
        <div>
          <dt>הסנכרון האחרון</dt>
          <dd>
            <RunLine data={data} timeZone={timeZone} />
          </dd>
        </div>
        <div>
          <dt>הצלחה אחרונה</dt>
          <dd>{success ? <bdi dir="ltr">{success}</bdi> : "עוד לא הייתה"}</dd>
        </div>
        <div>
          <dt>תדירות</dt>
          <dd>{everyWords(config.sync_interval_minutes)}</dd>
        </div>
        <div>
          <dt>הלוח</dt>
          <dd>
            {config.dashboard_uid ? (
              <>
                <Code>{config.dashboard_uid}</Code>
                {title ? <span className="gf-muted">{title}</span> : null}
              </>
            ) : (
              "לא הוגדר"
            )}
          </dd>
        </div>
        <div>
          <dt>פאנלים שהמקור קורא</dt>
          <dd>
            {config.panel_ids.length > 0 ? (
              <bdi dir="ltr">{config.panel_ids.join(", ")}</bdi>
            ) : (
              "לא הוגדרו"
            )}
          </dd>
        </div>
        <div>
          <dt>הבדיקה הכללית</dt>
          <dd>
            {config.inspection_interval_hours === 0 ? (
              "כבויה (רק בפקודה)"
            ) : inspected ? (
              <>
                <bdi dir="ltr">{inspected}</bdi>
                {next ? <span className="gf-muted">הבאה: {next}</span> : null}
              </>
            ) : (
              `עוד לא רצה · כל ${config.inspection_interval_hours} שעות`
            )}
          </dd>
        </div>
        <div>
          <dt>מה נשמר ב־CloudVision</dt>
          <dd>
            {inventory.sites === 0 && inventory.links === 0 ? (
              "עוד לא נשמר דבר"
            ) : (
              <>
                {inventory.sites} אתרים · {inventory.links} קווים
                {observed ? <span className="gf-muted">תצפית אחרונה {observed}</span> : null}
              </>
            )}
          </dd>
        </div>
        <div>
          <dt>שמירת התשובות</dt>
          <dd>
            {config.keeps_answers ? (
              <>
                עד <bdi dir="ltr">{formatBytes(config.answer_bytes)}</bdi> לבקשה
              </>
            ) : (
              "כבויה (רק הסיכום נשמר)"
            )}
          </dd>
        </div>
      </dl>

      {run && run.status === "failed" ? (
        <p className="gf-alert" role="alert">
          <strong>הסנכרון האחרון נכשל: {errorWords(run.error_kind) ?? "שגיאה"}.</strong>{" "}
          {run.error ? <span dir="ltr">{run.error}</span> : null}
        </p>
      ) : null}
    </div>
  );
}

function SetUp({ data }: { data: GrafanaOverview }) {
  const { config } = data;
  if (config.state === "configured") {
    return null;
  }
  const none = config.state === "not_configured";
  return (
    <div className="gf-card gf-setup" role="note">
      <h4>{none ? "Grafana עדיין לא מחובר" : "אפשר כבר לראות מה Grafana מחזיר"}</h4>
      {none ? (
        <ol>
          <li>
            כותבים בקובץ <Code>.env</Code> את <Code>GRAFANA_URL</Code> ואת{" "}
            <Code>GRAFANA_SERVICE_ACCOUNT_TOKEN</Code> (טוקן של Service Account עם תפקיד Viewer).
          </li>
          <li>
            מריצים את הפקודה <Code>python -m app.jobs.grafana_inspect</Code>, או ממתינים לסבב של
            ה־scheduler.
          </li>
          <li>
            החלון הזה יציג כל בקשה שנשלחה ל־Grafana, ומה שהוא החזיר: הלוחות, הפאנלים, השדות והערכים.
          </li>
        </ol>
      ) : (
        <>
          <p>
            יש כתובת וטוקן. כדי שהמקור יקרא את ה־DCI חסר:{" "}
            {config.missing.map((name) => (
              <Code key={name}>{name}</Code>
            ))}
            {config.invalid ? <span className="gf-muted"> · {config.invalid}</span> : null}
          </p>
          <p>
            מריצים <Code>python -m app.jobs.grafana_inspect</Code>: הוא מחפש את הלוחות שהטוקן רואה
            ומראה אותם כאן עם המזהים שלהם (uid), ומשם בוחרים את הלוח והפאנלים.
          </p>
        </>
      )}
    </div>
  );
}

// --- what was found ----------------------------------------------------------------------------

function ContractRow({ row }: { row: GrafanaContractRow }) {
  return (
    <tr data-role={row.role} data-found={row.found}>
      <td>{ROLE_WORDS[row.role] ?? row.role}</td>
      <td>
        <Code>{row.field}</Code>
      </td>
      <td>
        {row.found ? (
          <Chip tone="ok">נמצא</Chip>
        ) : (
          <Chip tone={row.required ? "bad" : "warn"}>לא נמצא</Chip>
        )}
        {row.found ? (
          <span className="gf-muted" dir="ltr">
            {row.seen_in.slice(0, 3).join(", ")}
          </span>
        ) : null}
      </td>
      <td>{row.required ? "חובה" : "לא חובה"}</td>
    </tr>
  );
}

function Contract({ data }: { data: GrafanaOverview }) {
  const missing = data.contract.filter((row) => row.required && !row.found);
  const any = data.fields_seen.length > 0;
  if (data.contract.length === 0 && data.configured_panels.length === 0) {
    return null;
  }
  return (
    <div className="gf-card">
      <h4 className="gf-card__title">התאמה בין ההגדרות ל־Grafana</h4>
      {!any ? (
        <p className="gf-empty">
          עוד לא חזרה שאילתה של פאנל, ולכן אי אפשר לבדוק אילו שדות Grafana מחזיר.
        </p>
      ) : missing.length === 0 ? (
        <p className="gf-ok">כל השדות שהמקור צריך נמצאו במה ש־Grafana החזיר.</p>
      ) : (
        <p className="gf-alert" role="alert">
          {missing.length === 1 ? "שדה אחד שהמקור צריך" : `${missing.length} שדות שהמקור צריך`} לא
          נמצאו: {missing.map((row) => row.field).join(", ")}. בוחרים את השם המתאים מהרשימה למטה
          ומעדכנים את <Code>GRAFANA_DCI_FIELDS</Code>.
        </p>
      )}
      {data.contract.length > 0 ? (
        <table className="gf-table">
          <thead>
            <tr>
              <th scope="col">תפקיד</th>
              <th scope="col">השדה בהגדרות</th>
              <th scope="col">נמצא ב־Grafana</th>
              <th scope="col" />
            </tr>
          </thead>
          <tbody>
            {data.contract.map((row) => (
              <ContractRow key={row.role} row={row} />
            ))}
          </tbody>
        </table>
      ) : null}
      {data.configured_panels.length > 0 ? (
        <ul className="gf-panelcheck">
          {data.configured_panels.map((panel) => (
            <li key={panel.id}>
              <span>פאנל</span> <bdi dir="ltr">{panel.id}</bdi>
              {panel.found === null ? (
                <Chip tone="quiet">הלוח לא נקרא</Chip>
              ) : panel.found ? (
                <>
                  <Chip tone="ok">נמצא בלוח</Chip>
                  {panel.title ? <span className="gf-muted">{panel.title}</span> : null}
                </>
              ) : (
                <Chip tone="bad">לא נמצא בלוח</Chip>
              )}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

function FieldsSeen({ data }: { data: GrafanaOverview }) {
  const [all, setAll] = useState(false);
  if (data.fields_seen.length === 0) {
    return null;
  }
  const limit = 40;
  const shown = all ? data.fields_seen : data.fields_seen.slice(0, limit);
  return (
    <div className="gf-card">
      <h4 className="gf-card__title">
        כל השדות ש־Grafana החזיר <span className="gf-count">{data.fields_seen.length}</span>
      </h4>
      <ul className="gf-fieldlist">
        {shown.map((field) => (
          <li key={field.name} title={field.seen_in.join("\n")}>
            <Code>{field.name}</Code>
            {field.type ? (
              <span className="gf-chip gf-chip--plain" dir="ltr">
                {field.type}
              </span>
            ) : null}
          </li>
        ))}
      </ul>
      {data.fields_seen.length > limit ? (
        <button type="button" className="gf-link" onClick={() => setAll((current) => !current)}>
          {all ? "הצגת פחות" : `הצגת כולם (${data.fields_seen.length})`}
        </button>
      ) : null}
    </div>
  );
}

// --- the requests ------------------------------------------------------------------------------

type Tab = "summary" | "request" | "answer";

function RawAnswer({ capture }: { capture: GrafanaCapture }) {
  const output = useGrafanaOutput(capture.phase, capture.purpose, capture.requested_at, true);
  const body = useRef<HTMLPreElement | null>(null);
  const copy = useCopy(body);
  const data = output.data;
  const pretty = useMemo(() => {
    if (!data?.output) {
      return null;
    }
    return data.truncated ? data.output : indentJson(data.output);
  }, [data]);

  function download() {
    if (!pretty) {
      return;
    }
    try {
      const url = URL.createObjectURL(new Blob([pretty], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = `grafana-${capture.purpose.replace(":", "-")}.json`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch {
      // A browser that cannot save: the copy button is still there.
    }
  }

  if (output.isPending) {
    return (
      <p className="gf-empty" role="status">
        טוען את התשובה…
      </p>
    );
  }
  if (output.isError) {
    return (
      <p className="gf-empty" role="alert">
        אין תשובה שמורה לבקשה הזאת.{" "}
        <button type="button" className="gf-link" onClick={() => void output.refetch()}>
          ניסיון נוסף
        </button>
      </p>
    );
  }
  if (!data || pretty === null) {
    return (
      <p className="gf-empty" role="note">
        {capture.purpose === "datasources"
          ? "התשובה של מקורות הנתונים נשמרת כסיכום בלבד: כתובות של מערכות אחרות לא נשמרות."
          : "התשובה עצמה לא נשמרה: שמירת התשובות כבויה (GRAFANA_LAST_ANSWER_BYTES=0), או שהבקשה הסתיימה בלי תשובה."}
      </p>
    );
  }
  return (
    <div className="gf-raw">
      <div className="gf-raw__bar">
        {data.output_bytes !== null ? (
          <span>
            <bdi dir="ltr">{formatBytes(data.output_bytes)}</bdi>
            {data.truncated && data.response_bytes !== null ? (
              <>
                {" "}
                מתוך <bdi dir="ltr">{formatBytes(data.response_bytes)}</bdi>
              </>
            ) : null}
          </span>
        ) : null}
        {data.truncated ? <span className="gf-raw__cut">נשמר רק החלק הראשון של התשובה</span> : null}
        <button type="button" className="gf-button" onClick={() => void copy.copy(pretty)}>
          {copy.state === "done" ? <CheckIcon /> : <CopyIcon />}
          {copy.state === "done"
            ? "הועתק"
            : copy.state === "failed"
              ? "ההעתקה נחסמה - Ctrl+C"
              : "העתקת התשובה"}
        </button>
        <button type="button" className="gf-button" onClick={download}>
          <DownloadIcon />
          שמירה כקובץ
        </button>
      </div>
      <pre ref={body} className="sn-query__output-body gf-raw__body" dir="ltr" tabIndex={0}>
        {data.truncated ? pretty : <Json text={pretty} />}
      </pre>
    </div>
  );
}

function pretty(text: string | null): string | null {
  if (!text) {
    return null;
  }
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function CaptureRow({
  capture,
  configuredPanels,
  timeZone,
}: {
  capture: GrafanaCapture;
  configuredPanels: ReadonlySet<number>;
  timeZone: string;
}) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<Tab>("summary");
  const detail = useId();
  const info = purposeInfo(capture.purpose);
  const ended = outcome(capture);
  const when = formatWhen(capture.requested_at, timeZone);
  const request = pretty(capture.request_json);
  const tabs: [Tab, string][] = [
    ["summary", "סיכום"],
    ...(request ? ([["request", "הבקשה שנשלחה"]] as [Tab, string][]) : []),
    ["answer", "התשובה הגולמית"],
  ];

  return (
    <li className="gf-request" data-purpose={capture.purpose} data-phase={capture.phase}>
      <button
        type="button"
        className="gf-request__head"
        aria-expanded={open}
        aria-controls={detail}
        onClick={() => setOpen((current) => !current)}
      >
        <ChevronIcon className="gf-request__chevron" />
        <span className="gf-request__what">
          <strong>{info.title}</strong>
          <span className="gf-muted">{info.hint}</span>
        </span>
        <span className="gf-request__path" dir="ltr">
          <span className="gf-chip gf-chip--plain">{capture.method}</span>
          {capture.path}
        </span>
        <span className="gf-request__end">
          <Chip tone={ended.tone}>{ended.label}</Chip>
          {ended.detail ? <span className="gf-muted">{ended.detail}</span> : null}
        </span>
        <span className="gf-request__meta">
          {capture.attempts > 0 ? <bdi dir="ltr">{capture.elapsed_ms} ms</bdi> : null}
          {capture.response_bytes !== null ? (
            <bdi dir="ltr">{formatBytes(capture.response_bytes)}</bdi>
          ) : null}
          {when ? <bdi dir="ltr">{when.short}</bdi> : null}
        </span>
      </button>
      {open ? (
        <div id={detail} className="gf-request__body">
          {capture.error_kind === "not_asked" ? (
            <p className="gf-empty">{capture.error_message}</p>
          ) : (
            <>
              <div className="gf-tabs" role="tablist" aria-label="פירוט הבקשה">
                {tabs.map(([name, label]) => (
                  <button
                    key={name}
                    type="button"
                    role="tab"
                    aria-selected={tab === name}
                    className="gf-tabs__tab"
                    onClick={() => setTab(name)}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div role="tabpanel">
                {tab === "summary" ? (
                  <SummaryView summary={capture.summary} configuredPanels={configuredPanels} />
                ) : tab === "request" && request ? (
                  <pre className="sn-query__output-body gf-raw__body" dir="ltr" tabIndex={0}>
                    <Json text={request} />
                  </pre>
                ) : (
                  <RawAnswer capture={capture} />
                )}
              </div>
              {capture.attempts > 1 ? (
                <p className="gf-muted">
                  נשלחה {capture.attempts} פעמים: מה שמוצג הוא הניסיון האחרון.
                </p>
              ) : null}
            </>
          )}
        </div>
      ) : null}
    </li>
  );
}

const PHASES: Record<GrafanaPhase, { title: string; lead: string }> = {
  sync: {
    title: "מה שהסנכרון קורא",
    lead: "הבקשות של מקור ה־DCI עצמו: הלוח המוגדר והשאילתות של הפאנלים המוגדרים, בכל סבב.",
  },
  inspection: {
    title: "בדיקה כללית של Grafana",
    lead: "קריאה אחת של כל מה שנגיש: תקינות, הלוחות שהטוקן רואה, והלוח המוגדר עם כל הפאנלים שלו, גם אלה שהמקור לא קורא.",
  },
};

function Requests({ data, timeZone }: { data: GrafanaOverview; timeZone: string }) {
  const configured = useMemo(() => new Set(data.config.panel_ids), [data.config.panel_ids]);
  return (
    <>
      {(Object.keys(PHASES) as GrafanaPhase[]).map((phase) => {
        const items = data.captures.filter((capture) => capture.phase === phase);
        return (
          <section
            key={phase}
            className="gf-phase"
            data-phase={phase}
            aria-label={PHASES[phase].title}
          >
            <h4 className="gf-phase__title">
              {PHASES[phase].title}
              <span className="gf-count">{items.length}</span>
            </h4>
            <p className="gf-phase__lead">{PHASES[phase].lead}</p>
            {items.length === 0 ? (
              <p className="gf-empty">
                {phase === "inspection"
                  ? data.config.state === "not_configured"
                    ? "אין עדיין כתובת וטוקן."
                    : "הבדיקה הכללית עוד לא רצה. מריצים python -m app.jobs.grafana_inspect, או ממתינים לסבב."
                  : "הסנכרון עוד לא שלח בקשה."}
              </p>
            ) : (
              <ul className="gf-requests">
                {items.map((capture) => (
                  <CaptureRow
                    key={`${capture.phase}-${capture.purpose}`}
                    capture={capture}
                    configuredPanels={configured}
                    timeZone={timeZone}
                  />
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </>
  );
}

export function GrafanaPanel({ data }: { data: GrafanaOverview }) {
  const timeZone = useAppTimeZone();
  return (
    <section className="gf" aria-label="Grafana">
      <Connection data={data} timeZone={timeZone} />
      <SetUp data={data} />
      <Contract data={data} />
      <FieldsSeen data={data} />
      {data.config.state === "not_configured" && data.captures.length === 0 ? null : (
        <Requests data={data} timeZone={timeZone} />
      )}
      <p className="gf-note">
        הכול נקרא ממה שנשמר: פתיחת החלון לא שולחת דבר ל־Grafana. הטוקן לא נשמר ולא מוצג.{" "}
        {data.captures.length > 0
          ? 'כדי לשתף את מבנה הנתונים בלי הערכים: "העתקת מבנה הנתונים".'
          : null}
      </p>
    </section>
  );
}
