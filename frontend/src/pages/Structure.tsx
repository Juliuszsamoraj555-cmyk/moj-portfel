import { useState } from "react";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { Status } from "../components";
import { ASSET_LABELS, money, pct, seriesColors } from "../format";
import { useApi, useFilters } from "../state";

type G = { name: string; value: number; weight: number | null };
type Data = { currency: string; total: number; groups: Record<string, G[]> };

const GROUPS: [string, string][] = [
  ["asset_type", "Klasa aktywów"], ["currency", "Waluta"], ["account", "Konto"], ["country", "Kraj"], ["sector", "Sektor"],
];

// maks. 7 kategorii + "Pozostałe" – kolory przypisane w stałej kolejności
function fold(rows: G[]): G[] {
  if (rows.length <= 8) return rows;
  const head = rows.slice(0, 7);
  const rest = rows.slice(7);
  return [...head, { name: "Pozostałe", value: rest.reduce((s, r) => s + r.value, 0), weight: rest.reduce((s, r) => s + (r.weight || 0), 0) }];
}

export default function Structure() {
  const f = useFilters();
  const d = useApi<Data>("/api/portfolio/structure", f.params, [f.version]);
  const [group, setGroup] = useState("asset_type");
  const colors = seriesColors();
  const rows = fold(d.data?.groups[group] || []).filter((r) => r.value > 0);
  const label = (n: string) => (group === "asset_type" ? ASSET_LABELS[n] || n : n);

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Struktura portfela</h1>
        <span className="spacer" />
        <div className="seg">
          {GROUPS.map(([k, l]) => <button key={k} className={group === k ? "on" : ""} onClick={() => setGroup(k)}>{l}</button>)}
        </div>
      </div>
      <Status loading={d.loading && !d.data} error={d.error} />
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))" }}>
        <div className="card">
          <div style={{ height: 320 }}>
            <ResponsiveContainer>
              <PieChart>
                <Pie data={rows} dataKey="value" nameKey="name" innerRadius="55%" outerRadius="85%" stroke="var(--surface)" strokeWidth={2} isAnimationActive={false}>
                  {rows.map((_, i) => <Cell key={i} fill={colors[i % colors.length]} />)}
                </Pie>
                <Tooltip formatter={(v: number, n: string) => [money(v, f.currency), label(n)]} />
              </PieChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card">
          <table>
            <thead><tr><th>{GROUPS.find((g) => g[0] === group)![1]}</th><th className="num">Wartość ({f.currency})</th><th className="num">Udział</th></tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.name}>
                  <td><span className="legend-dot" style={{ background: colors[i % colors.length] }} />{label(r.name)}</td>
                  <td className="num">{money(r.value)}</td>
                  <td className="num">{pct(r.weight, 1, false)}</td>
                </tr>
              ))}
            </tbody>
            <tfoot><tr><td>Razem</td><td className="num">{money(d.data?.total)}</td><td /></tr></tfoot>
          </table>
          {(group === "country" || group === "sector") && (
            <p className="muted small">Kraj i sektor uzupełnisz w zakładce Instrumenty.</p>
          )}
        </div>
      </div>
    </>
  );
}
