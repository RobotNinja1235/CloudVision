/**
 * Knowledge management, as one section with four tabs.
 *
 * Tabs rather than four stacked panels because these are four different jobs -
 * filling in a customer, wiring a system to its services, writing up a service,
 * checking what reference material exists - and somebody doing one of them
 * should not have to scroll past the other three.
 *
 * The customer selection is held here rather than inside a panel: choosing a
 * customer in the first tab is how somebody narrows the second, and state that
 * two tabs share belongs to the thing that contains them both.
 *
 * The tab list follows the WAI-ARIA pattern - arrow keys move between tabs,
 * only the active tab is in the tab order - because this is a section people
 * fill forms in, and a keyboard user reaching a form should not have to tab
 * through every panel to get there.
 */

import { useRef, useState } from "react";

import { CustomersPanel } from "./CustomersPanel";
import { LibraryPanel } from "./LibraryPanel";
import { ServicesPanel } from "./ServicesPanel";
import { SystemsPanel } from "./SystemsPanel";

export const SECTION_TITLE = "ניהול ידע";

const TABS = [
  { id: "customers", label: "לקוחות ופרויקטים" },
  { id: "systems", label: "מערכות" },
  { id: "services", label: "שירותי ענן" },
  { id: "library", label: "ידע כללי" },
] as const;

type TabId = (typeof TABS)[number]["id"];

export function KnowledgeManagement() {
  const [active, setActive] = useState<TabId>("customers");
  const [customerId, setCustomerId] = useState<number | null>(null);
  const tabs = useRef<(HTMLButtonElement | null)[]>([]);

  function onTabKey(event: React.KeyboardEvent, index: number) {
    const next =
      event.key === "ArrowLeft"
        ? index + 1
        : event.key === "ArrowRight"
          ? index - 1
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? TABS.length - 1
              : null;
    if (next === null) {
      return;
    }
    event.preventDefault();
    // RTL: ArrowLeft moves forward, which is what "next" means on this page.
    const wrapped = (next + TABS.length) % TABS.length;
    const target = TABS[wrapped];
    if (target === undefined) {
      return;
    }
    setActive(target.id);
    tabs.current[wrapped]?.focus();
  }

  return (
    <section className="knowledge-management" aria-labelledby="knowledge-management-heading">
      <h2 id="knowledge-management-heading" className="knowledge-management__title">
        {SECTION_TITLE}
      </h2>
      <p className="knowledge-management__intro">
        כאן מנהלים את הידע שהארגון מחזיק על הענן שלו. קטלוג השירותים מגיע מ-ServiceNow ומוצג
        לקריאה בלבד.
      </p>

      <div className="knowledge-tabs" role="tablist" aria-label={SECTION_TITLE}>
        {TABS.map((tab, index) => (
          <button
            key={tab.id}
            ref={(element) => {
              tabs.current[index] = element;
            }}
            type="button"
            role="tab"
            id={`knowledge-tab-${tab.id}`}
            aria-selected={active === tab.id}
            aria-controls={`knowledge-tabpanel-${tab.id}`}
            tabIndex={active === tab.id ? 0 : -1}
            className={
              active === tab.id ? "knowledge-tab knowledge-tab--active" : "knowledge-tab"
            }
            onClick={() => setActive(tab.id)}
            onKeyDown={(event) => onTabKey(event, index)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div
        role="tabpanel"
        id={`knowledge-tabpanel-${active}`}
        aria-labelledby={`knowledge-tab-${active}`}
        tabIndex={0}
        className="knowledge-tabpanel"
      >
        {active === "customers" ? (
          <CustomersPanel selectedId={customerId} onSelect={setCustomerId} />
        ) : null}
        {active === "systems" ? <SystemsPanel customerId={customerId} /> : null}
        {active === "services" ? <ServicesPanel /> : null}
        {active === "library" ? <LibraryPanel /> : null}
      </div>
    </section>
  );
}
