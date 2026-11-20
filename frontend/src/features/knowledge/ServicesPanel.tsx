/**
 * A cloud service: what ServiceNow says, and what this company knows about it.
 *
 * The two halves are separated visually because they are separated in fact.
 * The source card carries a lock and the words `מקור: ServiceNow`, and it is
 * rendered as text rather than as disabled inputs - a greyed-out field still
 * looks like a field somebody could be given permission to edit, and there is
 * no permission that would make this writable. The catalogue is synchronised,
 * read-only, and has no write route anywhere in CloudVision.
 *
 * Dependencies are shown in two separate lists rather than one merged one.
 * "What does this need" and "what breaks if this does" are different questions
 * asked by different people at different moments, and a single list that mixed
 * them would answer neither.
 */

import { useState } from "react";

import { ApiError } from "@/api/client";
import {
  useAddDependency,
  useRemoveDependency,
  useSaveServiceKnowledge,
  useService,
  useServices,
} from "@/api/knowledge";
import { bidiDir } from "@/components/bidi";
import {
  KNOWLEDGE_FIELDS,
  type KnowledgeField,
  type ServiceKnowledgeDraft,
} from "@/types/knowledge";

import { ServiceSelector } from "./ServiceSelector";
import { useDebounced } from "./useDebounced";

/** The Hebrew label for each stored field, in the order the form asks them. */
const FIELD_LABELS: Record<KnowledgeField, string> = {
  purpose: "מטרת השירות",
  internal_description: "איך זה עובד אצלנו",
  customer_usage: "שימוש הלקוחות",
  common_use_cases: "תרחישים נפוצים",
  operational_notes: "הערות תפעול",
  architecture_notes: "ארכיטקטורה",
  support_context: "תמיכה",
  source_note: "מקור הידע",
};

function message(error: unknown): string {
  if (error instanceof ApiError) {
    const body = error.body as { detail?: unknown } | undefined;
    if (typeof body?.detail === "string") {
      return body.detail;
    }
  }
  return "הפעולה נכשלה. נסו שוב.";
}

export function ServicesPanel() {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const services = useServices(useDebounced(query));

  return (
    <section className="knowledge-panel" aria-labelledby="services-heading">
      <h3 id="services-heading" className="knowledge-panel__title">
        שירותי ענן
      </h3>

      <p className="knowledge-note">
        קטלוג השירותים מגיע מ-ServiceNow. אפשר לערוך כאן רק את הידע הפנימי של הארגון.
      </p>

      <label className="knowledge-field">
        <span className="knowledge-field__label">חיפוש</span>
        <input
          type="search"
          className="knowledge-input"
          value={query}
          placeholder="שם, מספר או תיאור"
          onChange={(event) => setQuery(event.target.value)}
        />
      </label>

      {services.isError ? (
        <p className="knowledge-note knowledge-note--error" role="status">
          לא ניתן לטעון את קטלוג השירותים.
        </p>
      ) : null}

      {services.isLoading ? (
        <p className="knowledge-note" role="status">
          טוען…
        </p>
      ) : null}

      {!services.isLoading && !services.isError && (services.data?.services.length ?? 0) === 0 ? (
        <p className="knowledge-note" role="status">
          אין שירות שתואם את החיפוש.
        </p>
      ) : null}

      <ul className="knowledge-list">
        {(services.data?.services ?? []).map((service) => (
          <li key={service.sys_id} className="knowledge-list__item">
            <button
              type="button"
              className="knowledge-list__main"
              aria-pressed={selected === service.sys_id}
              onClick={() => setSelected(selected === service.sys_id ? null : service.sys_id)}
            >
              <span className="knowledge-list__name">{service.name ?? service.sys_id}</span>
              {service.number ? (
                <span className="technical" dir="ltr">
                  {service.number}
                </span>
              ) : null}
              {service.assignment_group ? (
                <span className="knowledge-list__count">{service.assignment_group}</span>
              ) : null}
            </button>
          </li>
        ))}
      </ul>

      {selected ? <ServiceDetailView serviceId={selected} /> : null}
    </section>
  );
}

function ServiceDetailView({ serviceId }: { serviceId: string }) {
  const detail = useService(serviceId);
  const save = useSaveServiceKnowledge();
  const addDependency = useAddDependency();
  const removeDependency = useRemoveDependency();
  const [draft, setDraft] = useState<ServiceKnowledgeDraft | null>(null);
  const [addingDependency, setAddingDependency] = useState(false);

  if (detail.isLoading) {
    return (
      <p className="knowledge-note" role="status">
        טוען…
      </p>
    );
  }
  if (detail.isError || !detail.data) {
    return (
      <p className="knowledge-note knowledge-note--error" role="status">
        לא ניתן לטעון את פרטי השירות.
      </p>
    );
  }

  const { service, knowledge, consumers, requires, required_by: requiredBy } = detail.data;
  const current: ServiceKnowledgeDraft =
    draft ?? Object.fromEntries(KNOWLEDGE_FIELDS.map((field) => [field, knowledge?.[field] ?? ""]));

  return (
    <div className="service-detail">
      {/* Source facts. Text, not disabled inputs: a greyed-out field reads as
          something a permission could unlock, and none can. */}
      <section className="service-source" aria-labelledby="service-source-heading">
        <h4 id="service-source-heading" className="service-source__title">
          <span aria-hidden="true">🔒</span> מקור: ServiceNow
        </h4>
        <p className="service-source__note">
          נתוני מקור — מתעדכנים מ-ServiceNow ואינם ניתנים לעריכה.
        </p>
        <dl className="service-source__facts">
          <dt>שם</dt>
          <dd>{service.name ?? "—"}</dd>
          <dt>מספר</dt>
          <dd className="technical" dir="ltr">
            {service.number ?? "—"}
          </dd>
          <dt>תיאור</dt>
          <dd dir={bidiDir(service.short_description)}>{service.short_description ?? "—"}</dd>
          <dt>סטטוס</dt>
          <dd>{service.operational_status_label ?? "—"}</dd>
          <dt>צוות אחראי</dt>
          <dd>{service.assignment_group ?? "—"}</dd>
        </dl>
      </section>

      <section aria-labelledby="service-consumers-heading">
        <h4 id="service-consumers-heading" className="service-detail__title">
          מערכות שמשתמשות בשירות
        </h4>
        {consumers.length === 0 ? (
          <p className="knowledge-note">אין מערכות לקוח שמשויכות לשירות הזה.</p>
        ) : (
          <ul className="knowledge-chips">
            {consumers.map((consumer) => (
              <li key={consumer.system_id} className="knowledge-chip">
                <span>{consumer.system_name}</span>
                <span className="knowledge-chip__note">{consumer.customer_name}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="service-requires-heading">
        <h4 id="service-requires-heading" className="service-detail__title">
          השירותים שהוא תלוי בהם
        </h4>
        {requires.length === 0 ? (
          <p className="knowledge-note">לא הוגדרו תלויות.</p>
        ) : (
          <ul className="knowledge-chips">
            {requires.map((edge) => (
              <li key={edge.service_id} className="knowledge-chip">
                <span>{edge.service_name ?? edge.service_id}</span>
                <button
                  type="button"
                  className="knowledge-chip__remove"
                  aria-label={`הסרת התלות ב${edge.service_name ?? edge.service_id}`}
                  onClick={() =>
                    removeDependency.mutate({
                      serviceId,
                      requiredServiceId: edge.service_id,
                    })
                  }
                >
                  ×
                </button>
              </li>
            ))}
          </ul>
        )}

        <button
          type="button"
          className="knowledge-button"
          aria-expanded={addingDependency}
          onClick={() => setAddingDependency((open) => !open)}
        >
          הוספת תלות
        </button>

        {addingDependency ? (
          <div className="knowledge-linker">
            <ServiceSelector
              label="השירות שנדרש"
              busy={addDependency.isPending}
              // The service itself, so a self-dependency cannot be chosen, and
              // the ones already declared, so a duplicate cannot be either.
              excluded={[serviceId, ...requires.map((edge) => edge.service_id)]}
              onSelect={(chosen) =>
                addDependency.mutate(
                  { serviceId, requiredServiceId: chosen.sys_id },
                  { onSuccess: () => setAddingDependency(false) },
                )
              }
            />
            {addDependency.isError ? (
              <p className="knowledge-note knowledge-note--error" role="alert">
                {message(addDependency.error)}
              </p>
            ) : null}
          </div>
        ) : null}
      </section>

      <section aria-labelledby="service-dependents-heading">
        <h4 id="service-dependents-heading" className="service-detail__title">
          שירותים שתלויים בשירות הזה
        </h4>
        {requiredBy.length === 0 ? (
          <p className="knowledge-note">אף שירות לא הוגדר כתלוי בשירות הזה.</p>
        ) : (
          <ul className="knowledge-chips">
            {requiredBy.map((edge) => (
              <li key={edge.service_id} className="knowledge-chip">
                <span>{edge.service_name ?? edge.service_id}</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <form
        className="knowledge-form"
        aria-labelledby="service-knowledge-heading"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ serviceId, draft: current });
        }}
      >
        <h4 id="service-knowledge-heading" className="service-detail__title">
          ידע פנימי על השירות
        </h4>
        {KNOWLEDGE_FIELDS.map((field) => (
          <label key={field} className="knowledge-field">
            <span className="knowledge-field__label">{FIELD_LABELS[field]}</span>
            <textarea
              className="knowledge-input"
              rows={2}
              value={current[field] ?? ""}
              onChange={(event) => setDraft({ ...current, [field]: event.target.value })}
            />
          </label>
        ))}

        {save.isError ? (
          <p className="knowledge-note knowledge-note--error" role="alert">
            {message(save.error)}
          </p>
        ) : null}
        {save.isSuccess ? (
          <p className="knowledge-note knowledge-note--ok" role="status">
            נשמר.
          </p>
        ) : null}

        <div className="knowledge-form__actions">
          <button type="submit" className="knowledge-button" disabled={save.isPending}>
            {save.isPending ? "שומר…" : "שמירת ידע"}
          </button>
        </div>
      </form>
    </div>
  );
}
