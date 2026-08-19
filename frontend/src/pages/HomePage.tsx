import { SystemStatus } from "@/features/system-status/SystemStatus";

export function HomePage() {
  return (
    <main className="page">
      <h1 className="page__title">CloudVision</h1>
      <p className="page__subtitle">Cloud Operations Intelligence</p>
      <SystemStatus />
      <p className="phase-note">
        Phase 01 implements project infrastructure only. Source-system ingestion and product
        dashboards are not implemented yet.
      </p>
    </main>
  );
}
