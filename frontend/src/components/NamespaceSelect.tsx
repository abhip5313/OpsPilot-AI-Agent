import type { NamespaceInfo } from "../api/types";
import { useApi } from "../hooks/useApi";

export function NamespaceSelect({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const { data } = useApi<NamespaceInfo[]>("/api/v1/k8s/namespaces");
  const names = Array.from(new Set([value, ...(data ?? []).map((item) => item.name)]));
  return (
    <label className="inline">
      Namespace
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {names.map((name) => (
          <option key={name} value={name}>
            {name}
          </option>
        ))}
      </select>
    </label>
  );
}