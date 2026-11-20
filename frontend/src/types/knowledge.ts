/**
 * The knowledge-management API, as the browser sees it.
 *
 * The split that matters is between what may be edited and what may only be
 * read, and it is carried in the types rather than left to a component to
 * remember.
 *
 * `CloudService` carries `editable: false` from the backend. Nothing in the UI
 * decides that a service name is read-only by checking a field list it
 * hard-coded - the server says so, and a field added later cannot quietly
 * become editable because somebody forgot to update a constant here.
 */

/** A customer or project the cloud serves. CloudVision-owned, editable. */
export interface Customer {
  id: number;
  customer_key: string;
  name: string;
  description?: string | null;
  active: boolean;
  system_count: number;
  updated_at?: string | null;
}

export interface CustomerListResponse {
  customers: Customer[];
  total: number;
}

/** One service a system declares it uses. The service half is source fact. */
export interface SystemService {
  service_id: string;
  service_name?: string | null;
  service_number?: string | null;
  assignment_group?: string | null;
  usage_note?: string | null;
}

/** An application a customer runs on the cloud. CloudVision-owned, editable. */
export interface CustomerSystem {
  id: number;
  customer_id: number;
  customer_name: string;
  name: string;
  description?: string | null;
  owner_contact?: string | null;
  active: boolean;
  services: SystemService[];
  updated_at?: string | null;
}

export interface SystemListResponse {
  systems: CustomerSystem[];
}

/**
 * A mirrored ServiceNow service.
 *
 * Every field here is a source fact. `editable` is `false` and stays `false`:
 * CloudVision has no route that writes any of this, so a form over it would be
 * a form whose save button cannot work.
 */
export interface CloudService {
  sys_id: string;
  name?: string | null;
  number?: string | null;
  short_description?: string | null;
  operational_status?: number | null;
  operational_status_label?: string | null;
  assignment_group?: string | null;
  sys_updated_on?: string | null;
  source: "servicenow";
  editable: false;
}

export interface ServiceListResponse {
  services: CloudService[];
  total: number;
}

export interface ConsumingSystem {
  system_id: number;
  system_name: string;
  customer_id: number;
  customer_name: string;
  usage_note?: string | null;
}

export interface ServiceDependency {
  service_id: string;
  service_name?: string | null;
  service_number?: string | null;
  description?: string | null;
}

/**
 * What the company knows about running one of its services.
 *
 * Seven named fields, not one blob. Each answers a different question and they
 * are asked separately - somebody reading "how do customers use this" should
 * not have to find that paragraph inside a page about failover.
 */
export interface ServiceKnowledge {
  service_id: string;
  purpose?: string | null;
  internal_description?: string | null;
  customer_usage?: string | null;
  common_use_cases?: string | null;
  operational_notes?: string | null;
  architecture_notes?: string | null;
  support_context?: string | null;
  source_note?: string | null;
  knowledge_scope: string;
  updated_at?: string | null;
}

/** The editable fields of a knowledge profile, in the order the form shows them. */
export const KNOWLEDGE_FIELDS = [
  "purpose",
  "internal_description",
  "customer_usage",
  "common_use_cases",
  "operational_notes",
  "architecture_notes",
  "support_context",
  "source_note",
] as const;

export type KnowledgeField = (typeof KNOWLEDGE_FIELDS)[number];

export type ServiceKnowledgeDraft = Partial<Record<KnowledgeField, string>>;

export interface ServiceDetail {
  service: CloudService;
  knowledge?: ServiceKnowledge | null;
  consumers: ConsumingSystem[];
  requires: ServiceDependency[];
  required_by: ServiceDependency[];
}
