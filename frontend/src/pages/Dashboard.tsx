import { useMemo, useState } from "react";
import { Area, ComposedChart, CartesianGrid, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartTooltip, DataTable, Kpi, Legend, PeriodPicker, PERIODS, shortDate, Status } from "../components";
import { cls, money, pct, PERIOD_LABELS, seriesColors, signedMoney } from "../format";
import { useApi, useFilters } from "../state";

type Ret = { mwr: number | null; twr: number | null; simple: number | null; profit: number | null; mwr_annual: number | null; twr_annual: number | null };
type Summary = {
  empty?: boolean;
  currency: string;
  value: number;
  cash: number;
  invested: number;
  day_change: number;
  day_change_pct: number | null;
  income: Record<string, number>;
  realized: number;
  unrealized: number;
  period: { start: string; end: string; days: number; profit: number; simple: number | null; mwr_period: number | null; mwr_annual: number | null; twr_period: number | null; twr_annual: number | null; net_flows: number };
  by_period: Record<string, Ret>;
  issues: string[];
};
type ChartData = { points: { date: string; value: number; invested: number; profit: number; twr: number }[] };

const METHODS = [["mwr", "MWR"], ["twr", "TWR"], ["simple", "Prosta"]] as const;

export function rateOf(r: Ret | undefined, m: string) {
  if (!r) return null;
  return m === "mwr" ? r.mwr : m === "twr" ? r.twr : r.simple;
}

export default function Dashboard() {
  const f = useFilters();
  const [period, setPeriod] = useState("MAX");
  const [method, setMethod] = useState<string>("mwr");
  const s = useApi<Summary>("/api/portfolio/summary", { ...f.params, period }, [f.version]);
  const c = useApi<ChartData>("/api/portfolio/chart", f.params, [f.version]);
  const colors = seriesColors();
  const ccy = f.currency;

  const points = useMemo(() => {
    if (!c.data || !s.data?.period) return [];
    return c.data.points.filter((p) => p.date >= s.data!.period.start);
  }, [c.data, s.data]);

  if (s.data?.empty)
    return (
      <div className="card">
        <h1>Witaj w Moim Portfelu</h1>
        <p>Nie masz jeszcze żadnych operacji. Zacznij od <a href="/import">importu historii z XTB lub IBKR</a>.</p>
      </div>
    );

  const d = s.data;
  const p = d?.period;
  const rate = p ? (method === "mwr" ? p.mwr_period : method === "twr" ? p.twr_period : p.simple) : null;
  const annual = p ? (method === "mwr" ? p.mwr_annual : method === "twr" ? p.twr_annual : null) : null;

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Pulpit</h1>
        <span className="spacer" />
        <div className="seg">
          {METHODS.map(([k, l]) => (
            <button key={k} className={method === k ? "on" : ""} onClick={() => setMethod(k)}>{l}</button>
          ))}
        </div>
        <PeriodPicker value={period} onChange={setPeriod} />
      </div>
      <Status loading={s.loading && !d} error={s.error} />
      {d?.issues?.length ? (
        <div className="alert warn">
          <b>Uwaga – niespójności w danych:</b>
          <ul style={{ margin: "6px 0 0" }}>{d.issues.slice(0, 8).map((i) => <li key={i}>{i}</li>)}</ul>
        </div>
      ) : null}
      {d && p && (
        <div className="grid kpis">
          <Kpi label="Wartość portfela" value={money(d.value, ccy)} sub={<span className="muted">gotówka {money(d.cash, ccy)}</span>} />
          <Kpi label="Zmiana dzienna" value={signedMoney(d.day_change, ccy)} className={cls(d.day_change)} sub={<span className={cls(d.day_change_pct)}>{pct(d.day_change_pct)}</span>} />
          <Kpi label={`Zysk (${PERIOD_LABELS[period]})`} value={signedMoney(p.profit, ccy)} className={cls(p.profit)} sub={<span className="muted">przepływy netto {money(p.net_flows, ccy)}</span>} />
          <Kpi
            label={`Stopa zwrotu ${METHODS.find((m) => m[0] === method)![1]} (${PERIOD_LABELS[period]})`}
            value={pct(rate)}
            className={cls(rate)}
            sub={annual !== null ? <span className="muted">rocznie {pct(annual)}</span> : <span className="muted">{p.days} dni</span>}
          />
          <Kpi label="Wpłaty netto (łącznie)" value={money(d.invested, ccy)} />
          <Kpi label="Wynik niezrealizowany" value={signedMoney(d.unrealized, ccy)} className={cls(d.unrealized)} sub={<span className="muted">zrealizowany w okresie {signedMoney(d.realized, ccy)}</span>} />
        </div>
      )}

      <div className="card">
        <h2>Wartość portfela i wpłaty netto</h2>
        <Legend items={[{ name: "Wartość", color: colors[0] }, { name: "Wpłaty netto", color: colors[1], dashed: true }]} />
        <div style={{ height: 320 }}>
          <ResponsiveContainer>
            <ComposedChart data={points} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
              <CartesianGrid stroke="var(--grid)" vertical={false} />
              <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={40} stroke="var(--text-2)" fontSize={11} />
              <YAxis tickFormatter={(v) => money(v, undefined, 0)} width={80} stroke="var(--text-2)" fontSize={11} />
              <Tooltip content={<ChartTooltip format={(v) => money(v, ccy)} />} />
              <Area type="monotone" dataKey="value" name="Wartość" stroke={colors[0]} strokeWidth={2} fill={colors[0]} fillOpacity={0.12} dot={false} isAnimationActive={false} />
              <Line type="stepAfter" dataKey="invested" name="Wpłaty netto" stroke={colors[1]} strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </div>

      {d && (
        <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
          <div className="card">
            <h2>Stopy zwrotu w okresach</h2>
            <DataTable
              rows={PERIODS.map((k) => ({ k, ...d.by_period[k] }))}
              cols={[
                { key: "k", label: "Okres", render: (r) => PERIOD_LABELS[r.k] },
                { key: "mwr", label: "MWR", num: true, render: (r) => <span className={cls(r.mwr)}>{pct(r.mwr)}</span> },
                { key: "twr", label: "TWR", num: true, render: (r) => <span className={cls(r.twr)}>{pct(r.twr)}</span> },
                { key: "simple", label: "Prosta", num: true, render: (r) => <span className={cls(r.simple)}>{pct(r.simple)}</span> },
                { key: "profit", label: "Zysk", num: true, render: (r) => <span className={cls(r.profit)}>{signedMoney(r.profit, ccy)}</span> },
              ]}
            />
            <p className="muted small">MWR i TWR dla okresów dłuższych niż rok – na stronie Analiza w ujęciu rocznym.</p>
          </div>
          <div className="card">
            <h2>Składniki wyniku ({PERIOD_LABELS[period]})</h2>
            <table>
              <tbody>
                <tr><td>Dywidendy (netto po podatku u źródła)</td><td className={`num ${cls(d.income.dividends)}`}>{signedMoney(d.income.dividends, ccy)}</td></tr>
                <tr><td>Odsetki (netto)</td><td className={`num ${cls(d.income.interest)}`}>{signedMoney(d.income.interest, ccy)}</td></tr>
                <tr><td>Opłaty</td><td className={`num ${cls(d.income.fees)}`}>{signedMoney(d.income.fees, ccy)}</td></tr>
                <tr><td>CFD (zrealizowane + swapy)</td><td className={`num ${cls(d.income.cfd)}`}>{signedMoney(d.income.cfd, ccy)}</td></tr>
                <tr><td>Zrealizowany wynik ze sprzedaży</td><td className={`num ${cls(d.realized)}`}>{signedMoney(d.realized, ccy)}</td></tr>
              </tbody>
            </table>
            <p className="muted small">Kategorie odznaczone w „Licz w wyniku” traktowane są jak przepływy zewnętrzne. Wyniki przed podatkiem Belki.</p>
          </div>
        </div>
      )}
    </>
  );
}
