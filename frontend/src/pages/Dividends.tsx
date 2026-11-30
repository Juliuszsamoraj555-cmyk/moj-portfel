import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartTooltip, DataTable, Kpi, Status } from "../components";
import { money, seriesColors } from "../format";
import { useApi, useFilters } from "../state";

type Row = { date: string; account: string; symbol: string | null; gross: number; tax: number; net: number; currency_orig: string; gross_orig: number };
type Data = { currency: string; rows: Row[]; monthly: Record<string, number>; yearly: Record<string, number> };

export default function Dividends() {
  const f = useFilters();
  const d = useApi<Data>("/api/portfolio/dividends", f.params, [f.version]);
  const ccy = f.currency;
  const colors = seriesColors();
  const rows = d.data?.rows || [];
  const year = String(new Date().getFullYear());
  const last12 = Object.entries(d.data?.monthly || {}).slice(-12);
  const gross = rows.reduce((s, r) => s + r.gross, 0);
  const tax = rows.reduce((s, r) => s + r.tax, 0);

  return (
    <>
      <h1>Dywidendy</h1>
      <Status loading={d.loading && !d.data} error={d.error} />
      <div className="grid kpis">
        <Kpi label="Łącznie netto" value={money(gross + tax, ccy)} sub={<span className="muted">brutto {money(gross, ccy)}, podatek {money(tax, ccy)}</span>} />
        <Kpi label={`W ${year} (netto)`} value={money(d.data?.yearly[year] ?? 0, ccy)} />
        <Kpi label="Ostatnie 12 mies. (netto)" value={money(last12.reduce((s, [, v]) => s + v, 0), ccy)} />
      </div>
      <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
        <div className="card">
          <h2>Dywidendy netto w latach</h2>
          <div style={{ height: 260 }}>
            <ResponsiveContainer>
              <BarChart data={Object.entries(d.data?.yearly || {}).map(([k, v]) => ({ k, v }))} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="k" stroke="var(--text-2)" fontSize={11} />
                <YAxis tickFormatter={(v) => money(v, undefined, 0)} width={70} stroke="var(--text-2)" fontSize={11} />
                <Tooltip content={<ChartTooltip format={(v) => money(v, ccy)} />} cursor={{ fill: "var(--surface-2)" }} />
                <Bar dataKey="v" name="Netto" fill={colors[2]} radius={[4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card">
          <h2>Ostatnie 12 miesięcy</h2>
          <div style={{ height: 260 }}>
            <ResponsiveContainer>
              <BarChart data={last12.map(([k, v]) => ({ k, v }))} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
                <CartesianGrid stroke="var(--grid)" vertical={false} />
                <XAxis dataKey="k" stroke="var(--text-2)" fontSize={11} />
                <YAxis tickFormatter={(v) => money(v, undefined, 0)} width={70} stroke="var(--text-2)" fontSize={11} />
                <Tooltip content={<ChartTooltip format={(v) => money(v, ccy)} />} cursor={{ fill: "var(--surface-2)" }} />
                <Bar dataKey="v" name="Netto" fill={colors[0]} radius={[4, 4, 0, 0]} maxBarSize={32} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>
      <div className="card">
        <h2>Historia wypłat</h2>
        <DataTable
          rows={rows}
          initialSort={["date", "desc"]}
          cols={[
            { key: "date", label: "Data" },
            { key: "symbol", label: "Instrument", render: (r) => <b>{r.symbol || "–"}</b> },
            { key: "account", label: "Konto", render: (r) => <span className="small">{r.account}</span> },
            { key: "gross_orig", label: "Brutto (oryg.)", num: true, render: (r) => money(r.gross_orig, r.currency_orig) },
            { key: "gross", label: `Brutto (${ccy})`, num: true, render: (r) => money(r.gross) },
            { key: "tax", label: "Podatek u źródła", num: true, render: (r) => money(r.tax) },
            { key: "net", label: "Netto", num: true, render: (r) => <b>{money(r.net)}</b> },
          ]}
        />
      </div>
    </>
  );
}
