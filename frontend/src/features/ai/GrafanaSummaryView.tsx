import { useState } from "react";

import type {
  GrafanaFrame,
  GrafanaPanelSummary,
  GrafanaQueryResult,
  GrafanaSummary,
} from "@/types/sessions";

import { refusalHint } from "./grafanaWords";
import { CheckIcon, CopyIcon } from "./queriesKit";
import { useCopy } from "./useCopy";

/**
 * What one answer of Grafana holds, laid out to be read: the panels and variables of a dashboard,
 * the frames of a query with their fields, their types and a few rows, the dashboards a search
 * found, the datasources, the version.
 *
 * It draws the summary the backend kept (never the answer itself - that is its own tab), so it is
 * small whatever Grafana sent, and it draws what is there rather than what the DCI source expects:
 * the point of the view is the answer of a Grafana that does not answer as the source expects.
 */

function List({ children }: { children: React.ReactNode }) {
  return <ul className="gf-facts">{children}</ul>;
}

function Fact({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <li>
      <span className="gf-facts__label">{label}</span>
      <span className="gf-facts__value">{value}</span>
    </li>
  );
}

function Mono({ children }: { children: React.ReactNode }) {
  return (
    <bdi dir="ltr" className="gf-mono">
      {children}
    </bdi>
  );
}

function CopyId({ text, label }: { text: string; label: string }) {
  const { state, copy } = useCopy();
  return (
    <button
      type="button"
      className="gf-copy"
      aria-label={`${label}: ${text}`}
      title={state === "failed" ? "ההעתקה נחסמה" : `העתקת ${label}`}
      onClick={() => void copy(text)}
    >
      {state === "done" ? <CheckIcon /> : <CopyIcon />}
    </button>
  );
}

// --- a dashboard ---------------------------------------------------------------------------------

function PanelRow({ panel, configured }: { panel: GrafanaPanelSummary; configured: boolean }) {
  const [open, setOpen] = useState(false);
  const texts = panel.query_details.filter((query) => query.text);
  return (
    <li className="gf-panel" data-panel={panel.id ?? undefined}>
      <div className="gf-panel__head">
        <span className="gf-panel__id">
          <bdi dir="ltr">{panel.id ?? "—"}</bdi>
        </span>
        <span className="gf-panel__title">{panel.title || "ללא כותרת"}</span>
        <span className="gf-chip gf-chip--plain" dir="ltr">
          {panel.type ?? "?"}
        </span>
        {configured ? <span className="gf-chip gf-chip--accent">נקרא על ידי המקור</span> : null}
        {panel.parent !== null ? (
          <span className="gf-panel__sub">בתוך שורה {panel.parent}</span>
        ) : null}
        {panel.children > 0 ? (
          <span className="gf-panel__sub">{panel.children} פאנלים בתוכה</span>
        ) : null}
      </div>
      <div className="gf-panel__meta">
        {panel.datasource ? <Mono>{panel.datasource}</Mono> : <span>ללא מקור נתונים</span>}
        <span>
          {panel.queries === 0
            ? "בלי שאילתות"
            : panel.queries === 1
              ? "שאילתה אחת"
              : `${panel.queries} שאילתות`}
          {panel.hidden_queries > 0 ? ` (${panel.hidden_queries} מוסתרות)` : ""}
        </span>
        {texts.length > 0 ? (
          <button
            type="button"
            className="gf-link"
            aria-expanded={open}
            onClick={() => setOpen((current) => !current)}
          >
            {open ? "הסתרת השאילתות" : "הצגת השאילתות"}
          </button>
        ) : null}
      </div>
      {open ? (
        <ul className="gf-panel__queries">
          {texts.map((query, index) => (
            <li key={`${query.ref_id}-${index}`}>
              <span className="gf-chip gf-chip--plain" dir="ltr">
                {query.ref_id ?? "?"}
              </span>
              <code dir="ltr">{query.text}</code>
              {query.hidden ? <span className="gf-panel__sub">מוסתרת</span> : null}
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function DashboardView({
  summary,
  configuredPanels,
}: {
  summary: Extract<GrafanaSummary, { kind: "dashboard" }>;
  configuredPanels: ReadonlySet<number>;
}) {
  return (
    <div className="gf-view">
      <List>
        <Fact label="כותרת" value={summary.title ?? "—"} />
        <Fact
          label="מזהה (uid)"
          value={
            summary.uid ? (
              <>
                <Mono>{summary.uid}</Mono> <CopyId text={summary.uid} label="מזהה הלוח" />
              </>
            ) : (
              "—"
            )
          }
        />
        <Fact label="גרסה" value={summary.version ?? "—"} />
        {summary.folder ? <Fact label="תיקייה" value={summary.folder} /> : null}
        {summary.tags.length > 0 ? (
          <Fact
            label="תגיות"
            value={summary.tags.map((tag) => (
              <span key={tag} className="gf-chip gf-chip--plain">
                {tag}
              </span>
            ))}
          />
        ) : null}
        {summary.time_from ? (
          <Fact
            label="טווח ברירת מחדל"
            value={
              <Mono>
                {summary.time_from} → {summary.time_to ?? "now"}
              </Mono>
            }
          />
        ) : null}
        {summary.refresh ? <Fact label="רענון" value={<Mono>{summary.refresh}</Mono>} /> : null}
      </List>

      <h5 className="gf-view__title">
        פאנלים <span className="gf-count">{summary.panel_count}</span>
      </h5>
      {summary.panels.length === 0 ? (
        <p className="gf-empty">אין פאנלים בלוח.</p>
      ) : (
        <ul className="gf-panels">
          {summary.panels.map((panel, index) => (
            <PanelRow
              key={`${panel.id}-${index}`}
              panel={panel}
              configured={panel.id !== null && configuredPanels.has(panel.id)}
            />
          ))}
        </ul>
      )}

      {summary.variables.length > 0 ? (
        <>
          <h5 className="gf-view__title">
            משתנים <span className="gf-count">{summary.variables.length}</span>
          </h5>
          <ul className="gf-vars">
            {summary.variables.map((variable, index) => (
              <li key={`${variable.name}-${index}`}>
                <Mono>{variable.name}</Mono>
                <span className="gf-chip gf-chip--plain" dir="ltr">
                  {variable.type ?? "?"}
                </span>
                <span className="gf-panel__sub">
                  {variable.options === 1 ? "ערך אחד" : `${variable.options} ערכים`}
                  {variable.current ? ` · כרגע ${variable.current}` : ""}
                </span>
                {variable.query ? <code dir="ltr">{variable.query}</code> : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}

// --- a query ---------------------------------------------------------------------------------

function FrameView({ frame, shownRows }: { frame: GrafanaFrame; shownRows: number }) {
  const names = frame.fields.map((field) => field.name ?? "?");
  return (
    <div className="gf-frame">
      <div className="gf-frame__head">
        <strong>{frame.name || "מסגרת"}</strong>
        <span className="gf-panel__sub">
          {frame.rows === 0 ? "אין שורות" : frame.rows === 1 ? "שורה אחת" : `${frame.rows} שורות`}
          {" · "}
          {frame.fields.length === 1 ? "שדה אחד" : `${frame.fields.length} שדות`}
        </span>
      </div>
      {frame.fields.length === 0 ? (
        <p className="gf-empty">
          מסגרת בלי שדות. כשפאנל מעבד את הנתונים שלו רק בדפדפן (למשל Infinity), ה־API לא מחזיר לו
          שדות, ולכן המקור לא יכול לקרוא אותו.
        </p>
      ) : (
        <>
          <ul className="gf-fields">
            {frame.fields.map((field, index) => (
              <li key={`${field.name}-${index}`}>
                <Mono>{field.name ?? "?"}</Mono>
                <span className="gf-chip gf-chip--plain" dir="ltr">
                  {field.type ?? "?"}
                </span>
                {field.labels.length > 0 ? (
                  <span className="gf-panel__sub" dir="ltr">
                    labels: {field.labels.join(", ")}
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
          {frame.sample.length > 0 ? (
            <div className="gf-sample" role="region" aria-label="שורות לדוגמה" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    {names.map((name, index) => (
                      <th key={`${name}-${index}`} scope="col" dir="ltr">
                        {name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {frame.sample.map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {names.map((name, index) => {
                        const cell = row[name];
                        return (
                          <td key={`${name}-${index}`} dir="ltr">
                            {cell === null || cell === undefined ? (
                              <span className="gf-null">null</span>
                            ) : (
                              String(cell)
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              {frame.rows > shownRows ? (
                <p className="gf-sample__more">
                  מוצגות {shownRows} מתוך {frame.rows} שורות. את כולן אפשר לראות בתשובה הגולמית.
                </p>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

function ResultView({ result }: { result: GrafanaQueryResult }) {
  return (
    <div className="gf-result">
      <div className="gf-result__head">
        <span className="gf-chip gf-chip--plain" dir="ltr">
          {result.ref_id ?? "?"}
        </span>
        <span>
          {result.frames_total === 0
            ? "בלי מסגרות"
            : result.frames_total === 1
              ? "מסגרת אחת"
              : `${result.frames_total} מסגרות`}
        </span>
        {result.status !== null && result.status >= 400 ? (
          <span className="gf-chip gf-chip--bad" dir="ltr">
            {result.status}
          </span>
        ) : null}
        {result.legacy ? (
          <span className="gf-chip gf-chip--plain">פורמט ישן (series / tables)</span>
        ) : null}
      </div>
      {result.error ? (
        <p className="gf-alert" role="alert">
          {result.error}
        </p>
      ) : null}
      {result.frames.map((frame, index) => (
        <FrameView key={index} frame={frame} shownRows={frame.sample.length} />
      ))}
    </div>
  );
}

// --- the others ------------------------------------------------------------------------------

export function SummaryView({
  summary,
  configuredPanels,
}: {
  summary: GrafanaSummary;
  configuredPanels: ReadonlySet<number>;
}) {
  switch (summary.kind) {
    case "dashboard":
      return <DashboardView summary={summary} configuredPanels={configuredPanels} />;
    case "query":
      return (
        <div className="gf-view">
          <List>
            <Fact
              label="שאילתות שנשלחו"
              value={summary.asked.map((ref, index) => (
                <span key={`${ref}-${index}`} className="gf-chip gf-chip--plain" dir="ltr">
                  {ref ?? "?"}
                </span>
              ))}
            />
            <Fact label="מסגרות" value={summary.frames_total} />
            <Fact label="שורות" value={summary.rows_total} />
          </List>
          {summary.results.map((result, index) => (
            <ResultView key={`${result.ref_id}-${index}`} result={result} />
          ))}
        </div>
      );
    case "search":
      return (
        <div className="gf-view">
          <List>
            <Fact label="לוחות שהטוקן רואה" value={summary.dashboards_total} />
            <Fact label="תיקיות" value={summary.folders_total} />
          </List>
          {summary.dashboards.length === 0 ? (
            <p className="gf-empty">הטוקן לא רואה אף לוח.</p>
          ) : (
            <ul className="gf-dashboards">
              {summary.dashboards.map((item, index) => (
                <li key={`${item.uid}-${index}`}>
                  <strong>{item.title ?? "—"}</strong>
                  {item.folder ? <span className="gf-panel__sub">{item.folder}</span> : null}
                  {item.uid ? (
                    <>
                      <Mono>{item.uid}</Mono>
                      <CopyId text={item.uid} label="מזהה הלוח" />
                    </>
                  ) : null}
                  {item.tags
                    .filter((tag): tag is string => Boolean(tag))
                    .map((tag) => (
                      <span key={tag} className="gf-chip gf-chip--plain">
                        {tag}
                      </span>
                    ))}
                </li>
              ))}
            </ul>
          )}
        </div>
      );
    case "datasources":
      return (
        <div className="gf-view">
          <List>
            <Fact label="מקורות נתונים" value={summary.total} />
          </List>
          <ul className="gf-dashboards">
            {summary.items.map((item, index) => (
              <li key={`${item.uid}-${index}`}>
                <strong>{item.name ?? "—"}</strong>
                <span className="gf-chip gf-chip--plain" dir="ltr">
                  {item.type ?? "?"}
                </span>
                {item.default ? <span className="gf-chip gf-chip--accent">ברירת מחדל</span> : null}
                {item.uid ? <Mono>{item.uid}</Mono> : null}
              </li>
            ))}
          </ul>
        </div>
      );
    case "health":
      return (
        <div className="gf-view">
          <List>
            <Fact label="גרסה" value={<Mono>{summary.version ?? "—"}</Mono>} />
            <Fact label="מסד הנתונים של Grafana" value={<Mono>{summary.database ?? "—"}</Mono>} />
            {summary.commit ? <Fact label="Commit" value={<Mono>{summary.commit}</Mono>} /> : null}
          </List>
        </div>
      );
    case "error": {
      const hint = refusalHint(summary.status);
      return (
        <div className="gf-view">
          <p className="gf-alert" role="alert">
            <strong dir="ltr">{summary.status}</strong> {summary.message ?? "בלי הסבר מ־Grafana."}
          </p>
          {hint ? <p className="gf-hint">{hint}</p> : null}
          {!summary.json ? (
            <p className="gf-hint">
              התשובה לא הייתה JSON. לרוב זה דף של proxy או של איזון עומסים שלפני Grafana.
            </p>
          ) : null}
        </div>
      );
    }
    case "not_json":
      return (
        <p className="gf-alert" role="alert">
          Grafana ענה {summary.status} אבל לא בפורמט JSON. לרוב זה דף של proxy שלפניו. התשובה
          הגולמית מראה מה התקבל.
        </p>
      );
    case "no_answer":
      return <p className="gf-alert">הבקשה הסתיימה בלי תשובה (חריגת זמן או חיבור שנכשל).</p>;
    case "not_asked":
      return <p className="gf-empty">הבקשה לא נשלחה. הסיבה כתובה למעלה.</p>;
    default:
      return (
        <div className="gf-view">
          <List>
            <Fact label="סוג" value={<Mono>{summary.json_type}</Mono>} />
            {summary.keys ? (
              <Fact label="מפתחות" value={<Mono>{summary.keys.join(", ")}</Mono>} />
            ) : null}
            {summary.length !== undefined ? <Fact label="אורך" value={summary.length} /> : null}
          </List>
        </div>
      );
  }
}
