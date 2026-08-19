export type StatusTone = "ok" | "pending" | "error";

interface StatusBadgeProps {
  tone: StatusTone;
  label: string;
}

export function StatusBadge({ tone, label }: StatusBadgeProps) {
  return (
    <span className={`badge badge--${tone}`} data-testid={`status-${tone}`}>
      {label}
    </span>
  );
}
