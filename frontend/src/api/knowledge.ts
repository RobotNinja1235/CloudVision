import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import type {
  Customer,
  CustomerListResponse,
  CustomerSystem,
  KnowledgeDocumentDetail,
  KnowledgeDocumentListResponse,
  ServiceDetail,
  ServiceKnowledge,
  ServiceKnowledgeDraft,
  ServiceListResponse,
  SystemListResponse,
} from "@/types/knowledge";

import { apiFetch } from "./client";

/**
 * Reads and writes for the knowledge-management section.
 *
 * Two things are deliberate here.
 *
 * **There is no writer for services or reference documents.** Not because a
 * component would misuse one, but because the server has no route to call: the
 * catalogue is ServiceNow's and the library arrives by importing a pack. A
 * hook here would be a hook whose request always 405s.
 *
 * **Every mutation invalidates the graph, not just the row it wrote.** Adding
 * a service to a system changes that system *and* what the service page shows
 * as consuming it; renaming a customer changes every system card under it.
 * Invalidating one key would leave a screen showing two views of the same fact
 * that disagree, which is worse than a spinner.
 */

export const CUSTOMERS_KEY = "knowledge-customers";
export const SYSTEMS_KEY = "knowledge-systems";
export const SERVICES_KEY = "knowledge-services";
export const SERVICE_KEY = "knowledge-service";
export const DOCUMENTS_KEY = "knowledge-documents";
export const DOCUMENT_KEY = "knowledge-document";

/** How long a list stays fresh. Short: this is a screen people edit on. */
const STALE_TIME = 5_000;

function search(query: string, extra: Record<string, string> = {}): string {
  const params = new URLSearchParams(extra);
  const trimmed = query.trim();
  if (trimmed.length > 0) {
    params.set("q", trimmed);
  }
  const rendered = params.toString();
  return rendered.length > 0 ? `?${rendered}` : "";
}

// -- customers --------------------------------------------------------------

export function useCustomers(query: string) {
  return useQuery({
    queryKey: [CUSTOMERS_KEY, query.trim()],
    queryFn: () => apiFetch<CustomerListResponse>(`/knowledge/customers${search(query)}`),
    placeholderData: (previous) => previous,
    staleTime: STALE_TIME,
  });
}

export interface CustomerDraft {
  customer_key: string;
  name: string;
  description?: string;
  active?: boolean;
}

export function useSaveCustomer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, draft }: { id?: number; draft: CustomerDraft }) =>
      id === undefined
        ? apiFetch<Customer>("/knowledge/customers", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          })
        : apiFetch<Customer>(`/knowledge/customers/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          }),
    onSuccess: () => invalidateGraph(client),
  });
}

export function useDeleteCustomer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => apiFetch<void>(`/knowledge/customers/${id}`, { method: "DELETE" }),
    onSuccess: () => invalidateGraph(client),
  });
}

// -- customer systems -------------------------------------------------------

export function useSystems(customerId: number | null, query: string) {
  return useQuery({
    queryKey: [SYSTEMS_KEY, customerId, query.trim()],
    queryFn: () =>
      apiFetch<SystemListResponse>(
        `/knowledge/systems${search(
          query,
          customerId === null ? {} : { customer_id: String(customerId) },
        )}`,
      ),
    placeholderData: (previous) => previous,
    staleTime: STALE_TIME,
  });
}

export interface SystemDraft {
  customer_id?: number;
  name?: string;
  description?: string;
  owner_contact?: string;
  active?: boolean;
}

export function useSaveSystem() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, draft }: { id?: number; draft: SystemDraft }) =>
      id === undefined
        ? apiFetch<CustomerSystem>("/knowledge/systems", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          })
        : apiFetch<CustomerSystem>(`/knowledge/systems/${id}`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(draft),
          }),
    onSuccess: () => invalidateGraph(client),
  });
}

export function useDeleteSystem() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (id: number) => apiFetch<void>(`/knowledge/systems/${id}`, { method: "DELETE" }),
    onSuccess: () => invalidateGraph(client),
  });
}

export function useAddSystemService() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      systemId,
      serviceId,
      usageNote,
    }: {
      systemId: number;
      serviceId: string;
      usageNote?: string;
    }) =>
      apiFetch<CustomerSystem>(`/knowledge/systems/${systemId}/services`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ service_id: serviceId, usage_note: usageNote }),
      }),
    onSuccess: () => invalidateGraph(client),
  });
}

export function useRemoveSystemService() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ systemId, serviceId }: { systemId: number; serviceId: string }) =>
      apiFetch<void>(`/knowledge/systems/${systemId}/services/${serviceId}`, {
        method: "DELETE",
      }),
    onSuccess: () => invalidateGraph(client),
  });
}

// -- the catalogue: reads only ----------------------------------------------

/**
 * Search the mirrored catalogue.
 *
 * `enabled` lets the selector hold its request until the popup is open, so
 * mounting a form does not fetch a page of services nobody has asked for yet.
 */
export function useServices(query: string, enabled = true) {
  return useQuery({
    queryKey: [SERVICES_KEY, query.trim()],
    queryFn: () =>
      apiFetch<ServiceListResponse>(`/knowledge/services${search(query, { limit: "25" })}`),
    placeholderData: (previous) => previous,
    staleTime: 30_000,
    enabled,
  });
}

export function useService(serviceId: string | null) {
  return useQuery({
    queryKey: [SERVICE_KEY, serviceId],
    queryFn: () => apiFetch<ServiceDetail>(`/knowledge/services/${serviceId as string}`),
    enabled: serviceId !== null,
    staleTime: 0,
  });
}

/** Write the internal profile. The service row itself is never touched. */
export function useSaveServiceKnowledge() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ serviceId, draft }: { serviceId: string; draft: ServiceKnowledgeDraft }) =>
      apiFetch<ServiceKnowledge>(`/knowledge/services/${serviceId}/knowledge`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(draft),
      }),
    onSuccess: (_result, variables) => {
      void client.invalidateQueries({ queryKey: [SERVICE_KEY, variables.serviceId] });
    },
  });
}

export function useAddDependency() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      serviceId,
      requiredServiceId,
      description,
    }: {
      serviceId: string;
      requiredServiceId: string;
      description?: string;
    }) =>
      apiFetch<ServiceDetail>(`/knowledge/services/${serviceId}/dependencies`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ required_service_id: requiredServiceId, description }),
      }),
    // Both ends: one gained a requirement, the other gained a dependant.
    onSuccess: () => void client.invalidateQueries({ queryKey: [SERVICE_KEY] }),
  });
}

export function useRemoveDependency() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({
      serviceId,
      requiredServiceId,
    }: {
      serviceId: string;
      requiredServiceId: string;
    }) =>
      apiFetch<void>(`/knowledge/services/${serviceId}/dependencies/${requiredServiceId}`, {
        method: "DELETE",
      }),
    onSuccess: () => void client.invalidateQueries({ queryKey: [SERVICE_KEY] }),
  });
}

// -- the reference library: reads only --------------------------------------

export function useKnowledgeDocuments(query: string) {
  return useQuery({
    queryKey: [DOCUMENTS_KEY, query.trim()],
    queryFn: async () => {
      const documents: KnowledgeDocumentListResponse["documents"] = [];
      let total = 0;
      do {
        const page = await apiFetch<KnowledgeDocumentListResponse>(
          `/knowledge/documents${search(query, { limit: "200", offset: String(documents.length) })}`,
        );
        total = page.total;
        documents.push(...page.documents);
        if (page.documents.length === 0) break;
      } while (documents.length < total);
      return { documents, total };
    },
    placeholderData: (previous) => previous,
    staleTime: 60_000,
  });
}

export function useKnowledgeDocument(documentId: number | null) {
  return useQuery({
    queryKey: [DOCUMENT_KEY, documentId],
    queryFn: () =>
      apiFetch<KnowledgeDocumentDetail>(`/knowledge/documents/${documentId as number}`),
    enabled: documentId !== null,
    staleTime: 60_000,
  });
}

/**
 * Refresh everything an edit can reach.
 *
 * Coarse on purpose. The graph is small, the alternative is a fan-out map
 * maintained by hand in the browser, and the failure mode of getting that map
 * wrong is a screen showing two views of one fact that disagree.
 */
function invalidateGraph(client: ReturnType<typeof useQueryClient>): void {
  void client.invalidateQueries({ queryKey: [CUSTOMERS_KEY] });
  void client.invalidateQueries({ queryKey: [SYSTEMS_KEY] });
  void client.invalidateQueries({ queryKey: [SERVICE_KEY] });
}
