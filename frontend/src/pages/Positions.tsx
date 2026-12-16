import { Fragment, useState } from "react";
import { DataTable, Status } from "../components";
import { ASSET_LABELS, cls, money, num, pct, signedMoney } from "../format";
import { useApi, useFilters } from "../state";

type Pos = {
  instrument_id: number; symbol: string; name: string | null; asset_type: string; currency: string; quantity: number;
  price: number; avg_cost_instrument_ccy: number | null; avg_cost: number | null; cost: number; value: number;
  unrealized: number; unrealized_pct: number | null; price_effect: number | null; fx_effect: number | null;
  day_change_pct: number | null; day_change: number | null; weight: number | null; dividends: number;
  cost_unknown: boolean; yahoo_symbol: string | null; cfd_excluded?: boolean; price_status?: string;
};

const PRICE_BADGE: Record<string, [string, string]> = {
  transakcja: ["brak notowań", "Yahoo nie zwraca notowań – wycena po cenie z ostatniej transakcji. Popraw symbol w zakładce Instrumenty."],
  nieaktualna: ["kurs nieaktualny", "Ostatnie notowanie starsze niż 7 dni – sprawdź symbol w zakładce Instrumenty."],
  "ręczna": ["cena ręczna", "Wycena po cenie wpisanej ręcznie."],
};
type Cash = { account: string; currency: string; amount: number; value: number };
type Sell = { date: string; account_id: number; quantity: number; proceeds: number; cost: number; result: number; result_pct: number | null; first_buy: string };
type Cycle = {
  instrument_id: number; symbol: string; name: string | null; start: string; end: string | null; days: number;
  bought: number; sold: number; proceeds: number; cost: number; result: number; result_pct: number | null;
  dividends: number; result_with_dividends: number; cost_unknown: boolean; sells: Sell[];
};
type CfdTrade = { symbol: string; name: string | null; date: string; positions: number; result: number; swap: number; total: number };
type ClosedData = { positions: Cycle[]; partial: Cycle[]; cfd: CfdTrade[] };

export default function Positions() {
  const f = useFilters();
  const [tab, setTab] = useState<"open" | "closed" | "check">("open");
  const p = useApi<{ positions: Pos[]; cash: Cash[]; issues: string[] }>("/api/portfolio/positions", f.params, [f.version]);
  const c = useApi<ClosedData>(tab === "closed" ? "/api/portfolio/closed" : null, f.params, [f.version]);
  const ccy = f.currency;
  const rows = p.data?.positions || [];
  const total = rows.filter((r) => !r.cfd_excluded && r.asset_type !== "CFD").reduce((s, r) => s + r.value, 0);
  const cost = rows.filter((r) => r.asset_type !== "CFD").reduce((s, r) => s + r.cost, 0);
  const unreal = rows.filter((r) => !r.cfd_excluded).reduce((s, r) => s + r.unrealized, 0);

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Pozycje</h1>
        <span className="spacer" />
        <div className="seg">
          <button className={tab === "open" ? "on" : ""} onClick={() => setTab("open")}>Otwarte</button>
          <button className={tab === "closed" ? "on" : ""} onClick={() => setTab("closed")}>Zamknięte (zrealizowane)</button>
          <button className={tab === "check" ? "on" : ""} onClick={() => setTab("check")}>Kontrola z brokerem</button>
        </div>
      </div>
      {tab === "open" && (
        <>
          <Status loading={p.loading && !p.data} error={p.error} />
          {rows.some((r) => r.price_status === "transakcja" || r.price_status === "nieaktualna") && (
            <div className="alert warn small">
              Niektóre pozycje nie mają aktualnych notowań (oznaczone na czerwono) i są wyceniane po cenie z ostatniej transakcji.
              Symbol możesz poprawić w zakładce Instrumenty → Edytuj → „Szukaj w Yahoo”.
            </div>
          )}
          <div className="card">
            <DataTable
              rows={rows}
              initialSort={["value", "desc"]}
              cols={[
                { key: "symbol", label: "Instrument", render: (r) => (
                  <div>
                    <b>{r.symbol}</b> <span className="badge">{ASSET_LABELS[r.asset_type] || r.asset_type}</span>
                    {r.cost_unknown && <span className="badge bad" title="Brak kosztu nabycia (np. transfer papierów)">koszt?</span>}
                    {r.cfd_excluded && <span className="badge" title="CFD wyłączone z wyniku">wyłączone</span>}
                    {r.price_status && PRICE_BADGE[r.price_status] && (
                      <span className="badge bad" title={PRICE_BADGE[r.price_status][1]}>{PRICE_BADGE[r.price_status][0]}</span>
                    )}
                    <div className="muted small">{r.name}</div>
                  </div>
                ) },
                { key: "quantity", label: "Ilość", num: true, render: (r) => num(r.quantity) },
                { key: "price", label: "Kurs", num: true, render: (r) => money(r.price, r.currency) },
                { key: "day_change_pct", label: "Dziś", num: true, render: (r) => <span className={cls(r.day_change_pct)}>{pct(r.day_change_pct)}</span> },
                { key: "avg_cost_instrument_ccy", label: "Śr. cena zakupu", num: true, render: (r) => money(r.avg_cost_instrument_ccy, r.currency) },
                { key: "cost", label: `Koszt (${ccy})`, num: true, render: (r) => money(r.cost) },
                { key: "value", label: `Wartość (${ccy})`, num: true, render: (r) => money(r.value) },
                { key: "unrealized", label: "Wynik", num: true, render: (r) => (
                  <div className={cls(r.unrealized)}>
                    {signedMoney(r.unrealized)}<div className="small">{pct(r.unrealized_pct)}</div>
                  </div>
                ) },
                { key: "price_effect", label: "w tym kurs", num: true, render: (r) => <span className={cls(r.price_effect)}>{signedMoney(r.price_effect)}</span> },
                { key: "fx_effect", label: "w tym waluta", num: true, render: (r) => <span className={cls(r.fx_effect)}>{signedMoney(r.fx_effect)}</span> },
                { key: "dividends", label: "Dywidendy", num: true, render: (r) => money(r.dividends) },
                { key: "weight", label: "Udział", num: true, render: (r) => pct(r.weight, 1, false) },
              ]}
              footer={
                <tr>
                  <td colSpan={5}>Razem papiery</td>
                  <td className="num">{money(cost)}</td>
                  <td className="num">{money(total)}</td>
                  <td className={`num ${cls(unreal)}`}>{signedMoney(unreal)}</td>
                  <td colSpan={4} />
                </tr>
              }
            />
          </div>
          <div className="card">
            <h2>Gotówka</h2>
            <DataTable
              rows={p.data?.cash || []}
              cols={[
                { key: "account", label: "Konto" },
                { key: "currency", label: "Waluta" },
                { key: "amount", label: "Saldo", num: true, render: (r) => money(r.amount, r.currency) },
                { key: "value", label: `Wartość (${ccy})`, num: true, render: (r) => money(r.value) },
              ]}
            />
          </div>
        </>
      )}
      {tab === "check" && <BrokerCheck version={f.version} />}
      {tab === "closed" && (
        <>
          <Status loading={c.loading} error={c.error} />
          <div className="card">
            <h2>Zamknięte pozycje</h2>
            <p className="muted small" style={{ marginTop: -6 }}>
              Pozycja = okres od pierwszego zakupu do sprzedaży całości (dokupienia w trakcie należą do tej samej pozycji, łącznie na
              wybranych kontach). Koszt sprzedanych akcji liczony FIFO, po kursie walut z dnia transakcji. Kliknij instrument, aby zobaczyć
              poszczególne sprzedaże.
            </p>
            <CycleTable rows={c.data?.positions || []} ccy={ccy} />
          </div>
          {!!c.data?.partial.length && (
            <div className="card">
              <h2>Częściowe sprzedaże – pozycje nadal otwarte</h2>
              <CycleTable rows={c.data.partial} ccy={ccy} partial />
            </div>
          )}
          {!!c.data?.cfd.length && (
            <div className="card">
              <h2>Zamknięte CFD</h2>
              <DataTable
                rows={c.data.cfd}
                initialSort={["date", "desc"]}
                cols={[
                  { key: "date", label: "Data zamknięcia" },
                  { key: "symbol", label: "Instrument", render: (r) => <b>{r.symbol}</b> },
                  { key: "positions", label: "Pozycji", num: true },
                  { key: "result", label: "Wynik", num: true, render: (r) => <span className={cls(r.result)}>{signedMoney(r.result)}</span> },
                  { key: "swap", label: "Swapy", num: true, render: (r) => <span className={cls(r.swap)}>{signedMoney(r.swap)}</span> },
                  { key: "total", label: `Razem (${ccy})`, num: true, render: (r) => <b className={cls(r.total)}>{signedMoney(r.total)}</b> },
                ]}
                footer={<tr><td colSpan={5}>Razem CFD</td><td className={`num ${cls(c.data.cfd.reduce((a, r) => a + r.total, 0))}`}>{signedMoney(c.data.cfd.reduce((a, r) => a + r.total, 0))}</td></tr>}
              />
            </div>
          )}
        </>
      )}
    </>
  );
}


function CycleTable({ rows, ccy, partial }: { rows: Cycle[]; ccy: string; partial?: boolean }) {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const tot = rows.reduce((a, r) => ({ p: a.p + r.proceeds, c: a.c + r.cost, r: a.r + r.result, d: a.d + r.dividends }), { p: 0, c: 0, r: 0, d: 0 });
  const key = (r: Cycle) => `${r.instrument_id}-${r.start}`;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Instrument</th><th>Otwarcie</th><th>{partial ? "Ostatnia sprzedaż" : "Zamknięcie"}</th><th className="num">Dni</th>
            <th className="num">Sprzedano szt.</th><th className="num">Przychód</th><th className="num">Koszt</th>
            <th className="num">Wynik ({ccy})</th><th className="num">%</th><th className="num">Dywidendy</th><th className="num">Wynik z dyw.</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <Fragment key={key(r)}>
              <tr onClick={() => setOpen({ ...open, [key(r)]: !open[key(r)] })} style={{ cursor: "pointer" }}>
                <td>
                  <b>{open[key(r)] ? "▾" : "▸"} {r.symbol}</b> {r.cost_unknown && <span className="badge bad">koszt?</span>}
                  <div className="muted small">{r.name} · {r.sells.length} {r.sells.length === 1 ? "sprzedaż" : "sprzedaży"}</div>
                </td>
                <td style={{ whiteSpace: "nowrap" }}>{r.start}</td>
                <td style={{ whiteSpace: "nowrap" }}>{r.end || r.sells[r.sells.length - 1]?.date}</td>
                <td className="num">{r.days}</td>
                <td className="num">{num(r.sold)}{partial ? ` z ${num(r.bought)}` : ""}</td>
                <td className="num">{money(r.proceeds)}</td>
                <td className="num">{money(r.cost)}</td>
                <td className={`num ${cls(r.result)}`}>{signedMoney(r.result)}</td>
                <td className={`num ${cls(r.result_pct)}`}>{pct(r.result_pct)}</td>
                <td className="num">{r.dividends ? money(r.dividends) : "–"}</td>
                <td className={`num ${cls(r.result_with_dividends)}`}><b>{signedMoney(r.result_with_dividends)}</b></td>
              </tr>
              {open[key(r)] && r.sells.map((sll, i) => (
                <tr key={`${key(r)}-${i}`} className="small" style={{ background: "var(--surface-2)" }}>
                  <td className="muted" style={{ paddingLeft: 28 }}>sprzedaż (lot z {sll.first_buy})</td>
                  <td /><td style={{ whiteSpace: "nowrap" }}>{sll.date}</td><td />
                  <td className="num">{num(sll.quantity)}</td>
                  <td className="num">{money(sll.proceeds)}</td>
                  <td className="num">{money(sll.cost)}</td>
                  <td className={`num ${cls(sll.result)}`}>{signedMoney(sll.result)}</td>
                  <td className={`num ${cls(sll.result_pct)}`}>{pct(sll.result_pct)}</td>
                  <td /><td />
                </tr>
              ))}
            </Fragment>
          ))}
          {!rows.length && <tr><td colSpan={11} className="muted">Brak danych</td></tr>}
        </tbody>
        {rows.length > 0 && (
          <tfoot>
            <tr>
              <td colSpan={5}>Razem</td>
              <td className="num">{money(tot.p)}</td><td className="num">{money(tot.c)}</td>
              <td className={`num ${cls(tot.r)}`}>{signedMoney(tot.r)}</td><td />
              <td className="num">{money(tot.d)}</td>
              <td className={`num ${cls(tot.r + tot.d)}`}>{signedMoney(tot.r + tot.d)}</td>
            </tr>
          </tfoot>
        )}
      </table>
    </div>
  );
}


type CheckRow = {
  symbol: string; broker_symbol: string; name: string | null; instrument_currency: string | null; yahoo_symbol: string | null;
  quantity_app: number; quantity_broker: number; price_app: number | null; price_broker: number | null; price_diff_pct: number | null;
  price_status: string | null; value_app: number; value_broker: number | null; value_currency: string; value_diff: number | null; flags: string[];
};
type CheckAccount = {
  account_id: number; account: string; currency: string; snapshot: { as_of: string | null; filename: string } | null;
  app_value?: number; broker_value?: number | null; rows?: CheckRow[];
  cash?: { currency: string; app: number; broker: number; ok: boolean }[];
};

function BrokerCheck({ version }: { version: number }) {
  const d = useApi<{ accounts: CheckAccount[] }>("/api/portfolio/broker-check", undefined, [version]);
  return (
    <>
      <div className="card">
        <p className="muted small" style={{ margin: 0 }}>
          Porównanie stanu w aplikacji z ostatnim raportem brokera z importu. Ilości i gotówka powinny zgadzać się co do jednostki.
          Ceny brokera są z dnia raportu, a aplikacji – z ostatniego notowania, więc drobne różnice cen są naturalne; różnica ceny
          powyżej 5% zwykle oznacza zły symbol Yahoo, złą walutę albo brak notowań (do poprawienia w zakładce Instrumenty).
          Wartości liczone w walucie konta.
        </p>
      </div>
      <Status loading={d.loading && !d.data} error={d.error} />
      {(d.data?.accounts || []).map((a) => (
        <div className="card" key={a.account_id}>
          <div className="row" style={{ marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>{a.account}</h2>
            <span className="spacer" />
            {a.snapshot ? (
              <span className="small muted">raport z {a.snapshot.as_of} · {a.snapshot.filename}</span>
            ) : (
              <span className="badge">brak raportu – wgraj plik brokera ponownie w zakładce Import</span>
            )}
          </div>
          {a.snapshot && (
            <>
              <p style={{ marginTop: 0 }}>
                Wartość konta: aplikacja <b>{money(a.app_value, a.currency)}</b> · broker <b>{money(a.broker_value, a.currency)}</b>
                {a.broker_value != null && a.app_value != null && (
                  <> · różnica <b className={cls(a.app_value - a.broker_value)}>{signedMoney(a.app_value - a.broker_value, a.currency)}</b></>
                )}
              </p>
              <DataTable
                rows={a.rows || []}
                cols={[
                  { key: "symbol", label: "Instrument", render: (r) => (
                    <><b>{r.symbol}</b> {r.flags.map((fl) => <span key={fl} className="badge bad" style={{ marginLeft: 4 }}>{fl}</span>)}
                      <div className="muted small">{r.name} {r.yahoo_symbol && `· Yahoo: ${r.yahoo_symbol}`}</div></>
                  ) },
                  { key: "quantity_app", label: "Ilość: aplikacja / broker", num: true, render: (r) => <>{num(r.quantity_app)} / {num(r.quantity_broker)}</> },
                  { key: "price_app", label: "Cena: aplikacja / broker", num: true, render: (r) => (
                    <>{r.price_app != null ? num(r.price_app, 2) : "–"} / {r.price_broker != null ? num(r.price_broker, 2) : "–"} {r.instrument_currency || ""}
                      {r.price_diff_pct != null && <div className={`small ${Math.abs(r.price_diff_pct) > 0.05 ? "neg" : "muted"}`}>{pct(r.price_diff_pct, 1)}</div>}</>
                  ) },
                  { key: "value_app", label: `Wartość: aplikacja / broker`, num: true, render: (r) => <>{money(r.value_app)} / {r.value_broker != null ? money(r.value_broker, r.value_currency) : "–"}</> },
                  { key: "value_diff", label: "Różnica", num: true, render: (r) => <span className={cls(r.value_diff)}>{r.value_diff != null ? signedMoney(r.value_diff) : "–"}</span> },
                ]}
              />
              {!!a.cash?.length && (
                <div className="small" style={{ marginTop: 8 }}>
                  Gotówka: {a.cash.map((c) => (
                    <span key={c.currency} style={{ marginRight: 14 }}>
                      {c.currency} aplikacja {money(c.app)} / broker {money(c.broker)} {c.ok ? <span className="badge ok">✓</span> : <span className="badge bad">różnica</span>}
                    </span>
                  ))}
                </div>
              )}
            </>
          )}
        </div>
      ))}
    </>
  );
}
