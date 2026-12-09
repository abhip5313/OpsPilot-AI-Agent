export function SeverityBadge({ value }: { value: string | null }) {
  if (!value) return <span className="muted">-</span>;
  return <span className={`badge sev-${value}`}>{value}</span>;
}

export function StatusBadge({ value }: { value: string }) {
  return <span className={`badge status-${value}`}>{value}</span>;
}

export function StateBadge({ value }: { value: string }) {
  return <span className={`badge ${value}`}>{value}</span>;
}