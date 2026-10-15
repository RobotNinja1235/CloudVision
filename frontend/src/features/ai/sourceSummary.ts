import type { AssistantSource } from "@/types/assistant";

/** Count source identities, never chunks or the rows represented by a SQL aggregate. */
export function sourceSummary(sources: AssistantSource[]): string {
  const records = new Map<string, string>();
  let queries = 0;
  for (const source of sources) {
    if (source.evidence_type === "structured") {
      queries += 1;
      continue;
    }
    const identity = source.source_identity
      ? `${source.source_kind ?? ""}:${source.source_table ?? ""}:${source.source_identity}`
      : source.evidence_id;
    records.set(identity, source.source_kind ?? "other");
  }
  const kinds = [...records.values()];
  const operational = kinds.filter((kind) => kind === "servicenow" || kind === "whatsapp").length;
  const knowledge = kinds.filter(
    (kind) => kind === "company_knowledge" || kind === "general_knowledge",
  ).length;
  const other = kinds.length - operational - knowledge;
  const parts: string[] = [];
  if (operational)
    parts.push(`${operational} ${operational === 1 ? "רשומה תפעולית" : "רשומות תפעוליות"}`);
  if (knowledge) parts.push(`${knowledge} ${knowledge === 1 ? "מסמך ידע" : "מסמכי ידע"}`);
  if (other) parts.push(`${other} ${other === 1 ? "מקור נוסף" : "מקורות נוספים"}`);
  if (queries) parts.push(`${queries} ${queries === 1 ? "חישוב מהמסד" : "חישובים מהמסד"}`);
  return parts.join(" · ");
}
