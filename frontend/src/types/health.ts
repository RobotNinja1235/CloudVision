/** Shape of `GET /api/health`, mirroring `app/schemas/health.py`. */
export type HealthStatus = "ok" | "unhealthy";

export type DatabaseStatus = "ok" | "unavailable";

export interface HealthResponse {
  status: HealthStatus;
  service: string;
  database: DatabaseStatus;
  environment: string;
  version: string;
}
