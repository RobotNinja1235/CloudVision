/**
 * Customers and projects: the list, the form, and a delete asked for twice.
 *
 * The key is what uniqueness is enforced on and the name is prose, so both are
 * shown: an operator searching for a customer remembers one or the other, and
 * a conflict on save is about the key even when the name looks different.
 *
 * The system count comes down with the list rather than being fetched per row.
 * It is the number that tells somebody whether a customer has been filled in
 * yet, and forty extra requests to render forty small numbers would be a cost
 * with no reader.
 */

import { useState } from "react";

import {
  useCustomers,
  useDeleteCustomer,
  useSaveCustomer,
  type CustomerDraft,
} from "@/api/knowledge";
import { ApiError } from "@/api/client";
import type { Customer } from "@/types/knowledge";

import { ConfirmDelete } from "./ConfirmDelete";
import { useDebounced } from "./useDebounced";

const EMPTY: CustomerDraft = { customer_key: "", name: "", description: "" };

function message(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { detail?: unknown } | undefined;
    if (typeof body?.detail === "string") {
      return body.detail;
    }
    if (error.status === 422) {
      return "אחד השדות אינו תקין.";
    }
  }
  return "השמירה נכשלה. נסו שוב.";
}

export function CustomersPanel({
  selectedId,
  onSelect,
}: {
  selectedId: number | null;
  onSelect: (customerId: number | null) => void;
}) {
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<Customer | "new" | null>(null);
  const [draft, setDraft] = useState<CustomerDraft>(EMPTY);
  const [confirming, setConfirming] = useState<Customer | null>(null);

  const customers = useCustomers(useDebounced(query));
  const save = useSaveCustomer();
  const remove = useDeleteCustomer();

  function open(customer: Customer | "new") {
    save.reset();
    setEditing(customer);
    setDraft(
      customer === "new"
        ? EMPTY
        : {
            customer_key: customer.customer_key,
            name: customer.name,
            description: customer.description ?? "",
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

  const rows = customers.data?.customers ?? [];

  return (
    <section className="knowledge-panel" aria-labelledby="customers-heading">
      <header className="knowledge-panel__header">
        <h3 id="customers-heading" className="knowledge-panel__title">
          לקוחות ופרויקטים
        </h3>
        <button type="button" className="knowledge-button" onClick={() => open("new")}>
          לקוח חדש
        </button>
      </header>

      <label className="knowledge-field">
        <span className="knowledge-field__label">חיפוש</span>
        <input
          type="search"
          className="knowledge-input"
          value={query}
          placeholder="שם, מזהה או תיאור"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>

      {editing !== null ? (
        <form className="knowledge-form" onSubmit={submit}>
          <label className="knowledge-field">
            <span className="knowledge-field__label">מזהה לקוח</span>
            <input
              className="knowledge-input technical"
              dir="ltr"
              required
              value={draft.customer_key}
              onChange={(event) => setDraft({ ...draft, customer_key: event.target.value })}
            />
          </label>
          <label className="knowledge-field">
            <span className="knowledge-field__label">שם</span>
            <input
              className="knowledge-input"
              required
              value={draft.name}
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

      {customers.isError ? (
        <p className="knowledge-note knowledge-note--error" role="status">
          לא הצלחתי לטעון את רשימת הלקוחות.
        </p>
      ) : null}

      {customers.isLoading ? (
        <p className="knowledge-note" role="status">
          טוען…
        </p>
      ) : null}

      {!customers.isLoading && !customers.isError && rows.length === 0 ? (
        <p className="knowledge-note" role="status">
          {query.trim().length > 0
            ? "אין לקוח שתואם את החיפוש."
            : "עדיין לא הוגדרו לקוחות."}
        </p>
      ) : null}

      <ul className="knowledge-list">
        {rows.map((customer) => (
          <li
            key={customer.id}
            className={
              customer.id === selectedId
                ? "knowledge-list__item knowledge-list__item--selected"
                : "knowledge-list__item"
            }
          >
            <button
              type="button"
              className="knowledge-list__main"
              onClick={() => onSelect(customer.id === selectedId ? null : customer.id)}
              aria-pressed={customer.id === selectedId}
            >
              <span className="knowledge-list__name">{customer.name}</span>
              <span className="technical" dir="ltr">
                {customer.customer_key}
              </span>
              <span className="knowledge-list__count">{customer.system_count} מערכות</span>
            </button>
            <div className="knowledge-list__actions">
              <button type="button" className="knowledge-button" onClick={() => open(customer)}>
                עריכה
              </button>
              <button
                type="button"
                className="knowledge-button"
                onClick={() => setConfirming(customer)}
              >
                מחיקה
              </button>
            </div>

            {confirming?.id === customer.id ? (
              <ConfirmDelete
                label={customer.name}
                detail={
                  customer.system_count > 0
                    ? `${customer.system_count} מערכות של הלקוח יימחקו גם הן.`
                    : undefined
                }
                busy={remove.isPending}
                onCancel={() => setConfirming(null)}
                onConfirm={() =>
                  remove.mutate(customer.id, {
                    onSuccess: () => {
                      setConfirming(null);
                      if (customer.id === selectedId) {
                        onSelect(null);
                      }
                    },
                  })
                }
              />
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
