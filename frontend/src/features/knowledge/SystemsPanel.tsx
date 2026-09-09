/**
 * Customer systems, and the services each one rests on.
 *
 * A system belongs to exactly one customer, so the customer is a required
 * choice on the form rather than something inferred from whatever happens to
 * be selected. A system nobody owns cannot be chased when the service under it
 * fails, which is the only reason the row is worth storing.
 *
 * The services under a system are the blast-radius answer, and they are added
 * through the catalogue selector - there is no field here that would accept a
 * service name. Removing one is a single click because it is reversible: the
 * link is a statement about usage, not the service itself, and re-adding it
 * costs nothing.
 */

import { useState } from "react";

import { ApiError } from "@/api/client";
import {
  useAddSystemService,
  useCustomers,
  useDeleteSystem,
  useRemoveSystemService,
  useSaveSystem,
  useSystems,
  type SystemDraft,
} from "@/api/knowledge";
import type { CustomerSystem } from "@/types/knowledge";

import { ConfirmDelete } from "./ConfirmDelete";
import { ServiceSelector } from "./ServiceSelector";
import { useDebounced } from "./useDebounced";

function message(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { detail?: unknown } | undefined;
    if (typeof body?.detail === "string") {
      return body.detail;
    }
  }
  return "הפעולה נכשלה. נסו שוב.";
}

export function SystemsPanel({ customerId }: { customerId: number | null }) {
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<CustomerSystem | "new" | null>(null);
  const [draft, setDraft] = useState<SystemDraft>({ name: "", description: "" });
  const [confirming, setConfirming] = useState<CustomerSystem | null>(null);
  const [linking, setLinking] = useState<number | null>(null);

  const systems = useSystems(customerId, useDebounced(query));
  const customers = useCustomers("");
  const save = useSaveSystem();
  const remove = useDeleteSystem();
  const addService = useAddSystemService();
  const removeService = useRemoveSystemService();

  function open(system: CustomerSystem | "new") {
    save.reset();
    setEditing(system);
    setDraft(
      system === "new"
        ? { customer_id: customerId ?? undefined, name: "", description: "", owner_contact: "" }
        : {
            customer_id: system.customer_id,
            name: system.name,
            description: system.description ?? "",
            owner_contact: system.owner_contact ?? "",
          },
    );
  }

  function submit(event: React.FormEvent) {
    event.preventDefault();
    save.mutate(
      { id: editing === "new" || editing === null ? undefined : editing.id, draft },
      { onSuccess: () => setEditing(null) },
    );
  }

  const rows = systems.data?.systems ?? [];

  return (
    <section className="knowledge-panel" aria-labelledby="systems-heading">
      <header className="knowledge-panel__header">
        <h3 id="systems-heading" className="knowledge-panel__title">
          מערכות
        </h3>
        <button type="button" className="knowledge-button" onClick={() => open("new")}>
          מערכת חדשה
        </button>
      </header>

      <label className="knowledge-field">
        <span className="knowledge-field__label">חיפוש</span>
        <input
          type="search"
          className="knowledge-input"
          value={query}
          placeholder="שם מערכת"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>

      {editing !== null ? (
        <form className="knowledge-form" onSubmit={submit}>
          <label className="knowledge-field">
            <span className="knowledge-field__label">לקוח</span>
            <select
              className="knowledge-input"
              required
              value={draft.customer_id ?? ""}
              onChange={(event) =>
                setDraft({ ...draft, customer_id: Number(event.target.value) || undefined })
              }
            >
              <option value="">בחרו לקוח</option>
              {(customers.data?.customers ?? []).map((customer) => (
                <option key={customer.id} value={customer.id}>
                  {customer.name}
                </option>
              ))}
            </select>
          </label>
          <label className="knowledge-field">
            <span className="knowledge-field__label">שם</span>
            <input
              className="knowledge-input"
              required
              value={draft.name ?? ""}
              onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            />
          </label>
          <label className="knowledge-field">
            <span className="knowledge-field__label">תיאור</span>
            <textarea
              className="knowledge-input"
              rows={2}
              value={draft.description ?? ""}
              onChange={(event) => setDraft({ ...draft, description: event.target.value })}
            />
          </label>
          <label className="knowledge-field">
            <span className="knowledge-field__label">איש קשר</span>
            <input
              className="knowledge-input"
              value={draft.owner_contact ?? ""}
              onChange={(event) => setDraft({ ...draft, owner_contact: event.target.value })}
            />
          </label>

          {save.isError ? (
            <p className="knowledge-note knowledge-note--error" role="alert">
              {message(save.error)}
            </p>
          ) : null}

          <div className="knowledge-form__actions">
            <button type="submit" className="knowledge-button" disabled={save.isPending}>
              {save.isPending ? "שומר…" : "שמירה"}
            </button>
            <button
              type="button"
              className="knowledge-button"
              onClick={() => setEditing(null)}
              disabled={save.isPending}
            >
              ביטול
            </button>
          </div>
        </form>
      ) : null}

      {systems.isError ? (
        <p className="knowledge-note knowledge-note--error" role="status">
          לא הצלחתי לטעון את רשימת המערכות.
        </p>
      ) : null}

      {systems.isLoading ? (
        <p className="knowledge-note" role="status">
          טוען…
        </p>
      ) : null}

      {!systems.isLoading && !systems.isError && rows.length === 0 ? (
        <p className="knowledge-note" role="status">
          {customerId === null
            ? "עדיין לא הוגדרו מערכות."
            : "ללקוח הזה אין מערכות מוגדרות."}
        </p>
      ) : null}

      <ul className="knowledge-list">
        {rows.map((system) => (
          <li key={system.id} className="knowledge-list__item knowledge-list__item--block">
            <div className="knowledge-list__row">
              <div className="knowledge-list__main knowledge-list__main--static">
                <span className="knowledge-list__name">{system.name}</span>
                <span className="knowledge-list__count">{system.customer_name}</span>
              </div>
              <div className="knowledge-list__actions">
                <button type="button" className="knowledge-button" onClick={() => open(system)}>
                  עריכה
                </button>
                <button
                  type="button"
                  className="knowledge-button"
                  onClick={() => setLinking(linking === system.id ? null : system.id)}
                  aria-expanded={linking === system.id}
                >
                  שירותים
                </button>
                <button
                  type="button"
                  className="knowledge-button"
                  onClick={() => setConfirming(system)}
                >
                  מחיקה
                </button>
              </div>
            </div>

            {system.description ? (
              <p className="knowledge-list__description">{system.description}</p>
            ) : null}

            {system.services.length > 0 ? (
              <ul className="knowledge-chips">
                {system.services.map((service) => (
                  <li key={service.service_id} className="knowledge-chip">
                    <span>{service.service_name ?? service.service_id}</span>
                    {service.usage_note ? (
                      <span className="knowledge-chip__note">{service.usage_note}</span>
                    ) : null}
                    <button
                      type="button"
                      className="knowledge-chip__remove"
                      aria-label={`הסרת ${service.service_name ?? service.service_id} מ${system.name}`}
                      onClick={() =>
                        removeService.mutate({
                          systemId: system.id,
                          serviceId: service.service_id,
                        })
                      }
                    >
                      ×
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="knowledge-note">המערכת לא משויכת לשירותי ענן.</p>
            )}

            {linking === system.id ? (
              <div className="knowledge-linker">
                <ServiceSelector
                  label="הוספת שירות"
                  busy={addService.isPending}
                  excluded={system.services.map((service) => service.service_id)}
                  onSelect={(service) =>
                    addService.mutate({ systemId: system.id, serviceId: service.sys_id })
                  }
                />
                {addService.isError ? (
                  <p className="knowledge-note knowledge-note--error" role="alert">
                    {message(addService.error)}
                  </p>
                ) : null}
              </div>
            ) : null}

            {confirming?.id === system.id ? (
              <ConfirmDelete
                label={system.name}
                detail={
                  system.services.length > 0
                    ? `${system.services.length} שיוכי שירות יימחקו גם הם. השירותים עצמם לא ישתנו.`
                    : undefined
                }
                busy={remove.isPending}
                onCancel={() => setConfirming(null)}
                onConfirm={() =>
                  remove.mutate(system.id, { onSuccess: () => setConfirming(null) })
                }
              />
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
