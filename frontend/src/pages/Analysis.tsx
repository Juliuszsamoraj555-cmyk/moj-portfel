import { useMemo, useState } from "react";
import { Area, AreaChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ChartTooltip, DataTable, Legend, PeriodPicker, shortDate, Status } from "../components";
import { cls, money, pct, seriesColors, signedMoney } from "../format";
import { useApi, useFilters } from "../state";

type Method = "mwr" | "twr" | "simple";
type Bench = {
  symbol: string; error?: string; twr: number | null; mwr: number | null; mwr_annual: number | null; simple: number | null;
  simulated_value: number | null; simulated_mwr: number | null;
  simulated_profit: number | null; cagr: number | null; volatility: number | null; max_drawdown: number | null;
  series: { date: string; twr: number | null; mwr: number | null; simple: number | null; sim_value: number | null }[];
};

const METHODS: { key: Method; label: string; title: string; note: string }[] = [
  { key: "mwr", label: "MWR", title: "Stopa zwrotu MWR (ważona kapitałem)",
    note: "MWR uwzględnia terminy i wielkość Twoich wpłat. Benchmark liczony jest jako symulacja: każda Twoja wpłata i wypłata w tym samym dniu kupuje lub sprzedaje benchmark – porównanie „co by było, gdybym te same pieniądze wpłacał do indeksu”." },
  { key: "twr", label: "TWR", title: "Stopa zwrotu TWR (ważona czasem)",
    note: "TWR eliminuje wpływ wpłat i wypłat – mierzy jakość decyzji inwestycyjnych i jest bezpośrednio porównywalna ze stopą zwrotu indeksu." },
  { key: "simple", label: "Prosta", title: "Prosta stopa zwrotu",
    note: "Prosta stopa = zysk / (wartość na początku okresu + wpłaty netto). Benchmark: ta sama symulacja co w MWR." },
];
type Analysis = {
  empty?: boolean; currency: string; start: string; end: string;
  portfolio: { mwr: number | null; mwr_annual: number | null; twr: number | null; twr_annual: number | null; simple: number | null; profit: number | null; value: number | null };
  stats: Record<string, number | string | null | Record<string, number>>;
  series: { date: string; twr: number | null; mwr: number | null; simple: number | null }[];
  benchmarks: Bench[];
  default_method?: Method;
};
type Meta = { benchmarks: { symbol: string; name: string }[] };

const MONTHS = ["Sty", "Lut", "Mar", "Kwi", "Maj", "Cze", "Lip", "Sie", "Wrz", "Paź", "Lis", "Gru"];

function heatColor(v: number | undefined) {
  if (v === undefined) return "transparent";
  const a = Math.min(Math.abs(v) / 0.08, 1) * 0.75 + 0.08;
  return v >= 0 ? `rgba(37,125,224,${a})` : `rgba(236,70,71,${a})`;
}

export default function Analysis() {
  const f = useFilters();
  const [period, setPeriod] = useState("MAX");
  const [methodSel, setMethod] = useState<Method | null>(null);
  const meta = useApi<Meta>("/api/meta");
  const settings = useApi<{ benchmarks: string[] }>("/api/settings");
  const [selected, setSelected] = useState<string[] | null>(null);
  const bench = selected ?? settings.data?.benchmarks ?? [];
  const a = useApi<Analysis>(settings.data ? "/api/portfolio/analysis" : null, { ...f.params, period, benchmarks: bench.join(",") }, [f.version]);
  const ch = useApi<{ points: { date: string; drawdown: number }[] }>("/api/portfolio/chart", f.params, [f.version]);
  const colors = seriesColors();
  const ccy = f.currency;
  const names = Object.fromEntries((meta.data?.benchmarks || []).map((b) => [b.symbol, b.name]));
  const method: Method = methodSel ?? a.data?.default_method ?? "mwr";
  const M = METHODS.find((m) => m.key === method)!;
  const portRate = a.data ? a.data.portfolio[method] : null;

  const lineData = useMemo(() => {
    if (!a.data?.series) return [];
    const map: Record<string, Record<string, number | string | null>> = {};
    a.data.series.forEach((p) => (map[p.date] = { date: p.date, portfel: p[method] }));
    a.data.benchmarks.forEach((b) => b.series?.forEach((p) => { if (map[p.date]) map[p.date][b.symbol] = p[method]; }));
    return Object.values(map);
  }, [a.data, method]);

  const dd = useMemo(() => (ch.data?.points || []).filter((p) => !a.data || p.date >= a.data.start), [ch.data, a.data]);

  const monthly = (a.data?.stats?.monthly || {}) as Record<string, number>;
  const years = Array.from(new Set(Object.keys(monthly).map((k) => k.slice(0, 4)))).sort().reverse();
  const yearRet = (y: string) => {
    const vals = Object.entries(monthly).filter(([k]) => k.startsWith(y)).map(([, v]) => v);
    return vals.length ? vals.reduce((p, v) => p * (1 + v), 1) - 1 : undefined;
  };

  const toggle = (s: string) => setSelected(bench.includes(s) ? bench.filter((x) => x !== s) : [...bench, s].slice(0, 7));
  const st = a.data?.stats || {};
  const n = (k: string) => (typeof st[k] === "number" ? (st[k] as number) : null);
  const series = [{ key: "portfel", name: `Portfel (${M.label})`, color: colors[0] }, ...bench.map((s, i) => ({ key: s, name: names[s] || s, color: colors[(i + 1) % colors.length] }))];

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Analiza i benchmarki</h1>
        <span className="spacer" />
        <PeriodPicker value={period} onChange={setPeriod} periods={["1M", "3M", "6M", "YTD", "1Y", "3Y", "5Y", "MAX"]} />
      </div>
      <div className="card">
        <div className="muted small" style={{ marginBottom: 6 }}>Benchmarki (maks. 7) – przeliczane na {ccy}:</div>
        <div className="row">
          {(meta.data?.benchmarks || []).map((b) => (
            <label key={b.symbol} className="check small" style={{ marginRight: 10 }}>
              <input type="checkbox" checked={bench.includes(b.symbol)} onChange={() => toggle(b.symbol)} /> {b.name}
            </label>
          ))}
        </div>
      </div>
      <Status loading={a.loading && !a.data} error={a.error} />
      {a.data && !a.data.empty && (
        <>
          <div className="card">
            <div className="row" style={{ marginBottom: 8 }}>
              <h2 style={{ margin: 0 }}>{M.title}: portfel vs benchmarki ({a.data.start} – {a.data.end})</h2>
              <span className="spacer" />
              <div className="seg">
                {METHODS.map((m) => <button key={m.key} className={method === m.key ? "on" : ""} onClick={() => setMethod(m.key)}>{m.label}</button>)}
              </div>
            </div>
            <p className="muted small" style={{ marginTop: 0 }}>{M.note}{method === "mwr" && " Na wykresie: MWR od początku okresu do danego dnia (na krótkich odcinkach na początku okresu bywa bardziej zmienny)."}</p>
            <Legend items={series.map((s) => ({ name: s.name, color: s.color }))} />
            <div style={{ height: 340 }}>
              <ResponsiveContainer>
                <LineChart data={lineData} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
                  <CartesianGrid stroke="var(--grid)" vertical={false} />
                  <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={40} stroke="var(--text-2)" fontSize={11} />
                  <YAxis tickFormatter={(v) => pct(v, 0)} width={60} stroke="var(--text-2)" fontSize={11} />
                  <Tooltip content={<ChartTooltip format={(v) => pct(v)} />} />
                  {series.map((s) => (
                    <Line key={s.key} type="linear" dataKey={s.key} name={s.name} stroke={s.color} strokeWidth={2} dot={false} connectNulls isAnimationActive={false} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
            <div className="card">
              <h2>Portfel – statystyki</h2>
              <table>
                <tbody>
                  <tr><td>MWR (za okres / rocznie)</td><td className="num"><span className={cls(a.data.portfolio.mwr)}>{pct(a.data.portfolio.mwr)}</span> / {pct(a.data.portfolio.mwr_annual)}</td></tr>
                  <tr><td>TWR (za okres / rocznie)</td><td className="num"><span className={cls(a.data.portfolio.twr)}>{pct(a.data.portfolio.twr)}</span> / {pct(a.data.portfolio.twr_annual)}</td></tr>
                  <tr><td>Prosta stopa zwrotu</td><td className={`num ${cls(a.data.portfolio.simple)}`}>{pct(a.data.portfolio.simple)}</td></tr>
                  <tr><td>Zysk</td><td className={`num ${cls(a.data.portfolio.profit)}`}>{signedMoney(a.data.portfolio.profit, ccy)}</td></tr>
                  <tr><td>CAGR (z TWR)</td><td className="num">{pct(n("cagr"))}</td></tr>
                  <tr><td>Maksymalne obsunięcie</td><td className="num neg">{pct(n("max_drawdown"))}</td></tr>
                  <tr><td className="muted small">szczyt → dołek → odrobienie</td><td className="num small muted">{String(st.drawdown_peak ?? "–")} → {String(st.drawdown_trough ?? "–")} → {String(st.drawdown_recovery ?? "nie odrobiono")}</td></tr>
                  <tr><td>Zmienność roczna</td><td className="num">{pct(n("volatility"), 2, false)}</td></tr>
                  <tr><td>Wskaźnik Sharpe’a (rf {pct(n("risk_free"), 1, false)})</td><td className="num">{n("sharpe")?.toFixed(2) ?? "–"}</td></tr>
                  <tr><td>Wskaźnik Sortino</td><td className="num">{n("sortino")?.toFixed(2) ?? "–"}</td></tr>
                  <tr><td>Beta / korelacja (vs {names[bench[0]] || bench[0] || "–"})</td><td className="num">{n("beta")?.toFixed(2) ?? "–"} / {n("correlation")?.toFixed(2) ?? "–"}</td></tr>
                  <tr><td>Najlepszy / najgorszy miesiąc</td><td className="num"><span className="pos">{pct(n("best_month"))}</span> / <span className="neg">{pct(n("worst_month"))}</span></td></tr>
                  <tr><td>Miesiące na plusie / minusie</td><td className="num">{String(st.positive_months ?? "–")} / {String(st.negative_months ?? "–")}</td></tr>
                </tbody>
              </table>
            </div>
            <div className="card">
              <h2>Obsunięcie kapitału (drawdown, TWR)</h2>
              <div style={{ height: 300 }}>
                <ResponsiveContainer>
                  <AreaChart data={dd} margin={{ top: 8, right: 8, left: 8, bottom: 0 }}>
                    <CartesianGrid stroke="var(--grid)" vertical={false} />
                    <XAxis dataKey="date" tickFormatter={shortDate} minTickGap={40} stroke="var(--text-2)" fontSize={11} />
                    <YAxis tickFormatter={(v) => pct(v, 0)} width={60} stroke="var(--text-2)" fontSize={11} />
                    <Tooltip content={<ChartTooltip format={(v) => pct(v)} />} />
                    <Area type="monotone" dataKey="drawdown" name="Obsunięcie" stroke={colors[7]} fill={colors[7]} fillOpacity={0.15} strokeWidth={2} dot={false} isAnimationActive={false} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
              <p className="muted small">Liczone od początku historii portfela.</p>
            </div>
          </div>

          <div className="card">
            <h2>Porównanie z benchmarkami</h2>
            <DataTable
              rows={a.data.benchmarks}
              cols={[
                { key: "symbol", label: "Benchmark", render: (b) => <>{names[b.symbol] || b.symbol} <span className="muted small">{b.symbol}</span>{b.error && <div className="small neg">{b.error}</div>}</> },
                { key: method, label: `Stopa zwrotu (${M.label})`, num: true, value: (b) => b[method], render: (b) => <span className={cls(b[method])}>{pct(b[method])}</span> },
                { key: "diff", label: `Portfel (${pct(portRate)}) − benchmark`, num: true, value: (b) => (b[method] != null && portRate != null ? portRate - b[method]! : null), render: (b) => {
                  const d = b[method] != null && portRate != null ? portRate - b[method]! : null;
                  return <span className={cls(d)}>{d === null ? "–" : `${pct(d)} pp`}</span>;
                } },
                { key: "simulated_value", label: "Te same wpłaty w benchmark – wartość", num: true, render: (b) => money(b.simulated_value, ccy) },
                { key: "volatility", label: "Zmienność", num: true, render: (b) => pct(b.volatility, 2, false) },
                { key: "max_drawdown", label: "Maks. obsunięcie", num: true, render: (b) => pct(b.max_drawdown) },
              ]}
            />
            <p className="muted small">
              Symulacja: każda wpłata i wypłata z portfela w tym samym dniu kupuje lub sprzedaje jednostki benchmarku. Twoja wartość portfela: <b>{money(a.data.portfolio.value, ccy)}</b>.
              Indeksy cenowe (np. S&P 500) nie zawierają dywidend – do uczciwego porównania wybierz wersję Total Return lub ETF akumulujący.
            </p>
          </div>

          <div className="card">
            <h2>Miesięczne stopy zwrotu (TWR)</h2>
            <div className="table-wrap">
              <table className="heat">
                <thead>
                  <tr><th>Rok</th>{MONTHS.map((m) => <th key={m}>{m}</th>)}<th>Rok</th></tr>
                </thead>
                <tbody>
                  {years.map((y) => (
                    <tr key={y}>
                      <td><b>{y}</b></td>
                      {MONTHS.map((_, i) => {
                        const v = monthly[`${y}-${String(i + 1).padStart(2, "0")}`];
                        return <td key={i} style={{ background: heatColor(v) }} title={v !== undefined ? pct(v) : ""}>{v !== undefined ? pct(v, 1) : ""}</td>;
                      })}
                      <td><b className={cls(yearRet(y))}>{pct(yearRet(y), 1)}</b></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </>
  );
}
