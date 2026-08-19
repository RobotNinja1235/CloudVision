import { useHealth } from "@/api/health";
import { StatusBadge } from "@/components/StatusBadge";

/**
 * Backend connectivity panel.
 *
 * The database line reflects what the backend reports, not merely whether the
 * HTTP request succeeded.
 */
export function SystemStatus() {
  const { data, isPending, isError } = useHealth();

  if (isPending) {
    return (
      <section className="card" aria-live="polite">
        <h2 className="card__title">System status</h2>
        <p className="message">Checking system status…</p>
      </section>
    );
  }

  if (isError) {
    return (
      <section className="card" aria-live="polite">
        <h2 className="card__title">System status</h2>
        <p className="message message--error">Backend unavailable</p>
        <p className="message">
          The CloudVision API could not be reached. Verify that the backend is running.
        </p>
      </section>
    );
  }

  const databaseHealthy = data.database === "ok";

  return (
    <section className="card" aria-live="polite">
      <h2 className="card__title">System status</h2>
      <ul className="status-list">
        <li className="status-list__item">
          <span className="status-list__label">API</span>
          <StatusBadge tone="ok" label="Connected" />
        </li>
        <li className="status-list__item">
          <span className="status-list__label">Database</span>
          <StatusBadge
            tone={databaseHealthy ? "ok" : "error"}
            label={databaseHealthy ? "Healthy" : "Unavailable"}
          />
        </li>
        <li className="status-list__item">
          <span className="status-list__label">Environment</span>
          <span>{data.environment}</span>
        </li>
        <li className="status-list__item">
          <span className="status-list__label">Version</span>
          <span>{data.version}</span>
        </li>
      </ul>
    </section>
  );
}
