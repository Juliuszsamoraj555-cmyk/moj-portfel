import { ReactNode, useMemo, useState } from "react";
import { PERIOD_LABELS } from "./format";

export const PERIODS = ["1D", "1W", "1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX"];

export function PeriodPicker({ value, onChange, periods = PERIODS }: { value: string; onChange: (p: string) => void; periods?: string[] }) {
  return (
    <div className="seg">
      {periods.map((p) => (
        <button key={p} className={value === p ? "on" : ""} onClick={() => onChange(p)}>{PERIOD_LABELS[p] || p}</button>
      ))}
    </div>
  );
}

export function Kpi({ label, value, sub, className }: { label: string; value: ReactNode; sub?: ReactNode; className?: string }) {
  return (
    <div className="kpi">
      <div className="label">{label}</div>
      <div className={`value ${className || ""}`}>{value}</div>
      {sub && <div className="sub">{sub}</div>}
    </div>
  );
}

export function Status({ loading, error }: { loading?: boolean; error?: string | null }) {
  if (error) return <div className="alert err">{error}</div>;
  if (loading) return <div className="muted">Ładowanie…</div>;
  return null;
}

export type Col<T> = {
  key: string;
  label: string;
  render?: (r: T) => ReactNode;
  value?: (r: T) => number | string | null | undefined;
  num?: boolean;
};

export function DataTable<T>({ rows, cols, initialSort, footer, empty = "Brak danych" }: {
  rows: T[];
  cols: Col<T>[];
  initialSort?: [string, "asc" | "desc"];
  footer?: ReactNode;
  empty?: string;
}) {
  const [sort, setSort] = useState<[string, "asc" | "desc"] | undefined>(initialSort);
  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = cols.find((c) => c.key === sort[0]);
    if (!col) return rows;
    const get = col.value || ((r: T) => (r as Record<string, unknown>)[col.key] as number | string | null);
    return [...rows].sort((a, b) => {
      const va = get(a), vb = get(b);
      if (va === vb) return 0;
      if (va === null || va === undefined) return 1;
      if (vb === null || vb === undefined) return -1;
      const r = va < vb ? -1 : 1;
      return sort[1] === "asc" ? r : -r;
    });
  }, [rows, sort, cols]);
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th
                key={c.key}
                className={`sortable ${c.num ? "num" : ""}`}
                onClick={() => setSort(sort && sort[0] === c.key ? [c.key, sort[1] === "asc" ? "desc" : "asc"] : [c.key, c.num ? "desc" : "asc"])}
              >
                {c.label}
                {sort && sort[0] === c.key ? (sort[1] === "asc" ? " ▲" : " ▼") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((r, i) => (
            <tr key={i}>
              {cols.map((c) => (
                <td key={c.key} className={c.num ? "num" : ""}>
                  {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "–")}
                </td>
              ))}
            </tr>
          ))}
          {!rows.length && (
            <tr><td colSpan={cols.length} className="muted">{empty}</td></tr>
          )}
        </tbody>
        {footer && <tfoot>{footer}</tfoot>}
      </table>
    </div>
  );
}

export function ChartTooltip({ active, payload, label, format }: {
  active?: boolean;
  payload?: { name: string; value: number; color: string; dataKey: string }[];
  label?: string;
  format: (v: number, key: string) => string;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="tooltip">
      <div className="t">{label}</div>
      {payload.map((p) => (
        <div key={p.dataKey}>
          <span className="legend-dot" style={{ background: p.color }} />
          {p.name}: <b>{format(p.value, p.dataKey)}</b>
        </div>
      ))}
    </div>
  );
}

export function Legend({ items }: { items: { name: string; color: string; dashed?: boolean }[] }) {
  return (
    <div className="row small" style={{ gap: 16, marginBottom: 8 }}>
      {items.map((i) => (
        <span key={i.name}>
          <span className="legend-dot" style={{ background: i.dashed ? "transparent" : i.color, border: i.dashed ? `2px dashed ${i.color}` : undefined }} />
          {i.name}
        </span>
      ))}
    </div>
  );
}

export function shortDate(d: string) {
  const [y, m, day] = d.split("-");
  return `${day}.${m}.${y.slice(2)}`;
}
