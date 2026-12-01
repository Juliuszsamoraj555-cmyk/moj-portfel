import { useState } from "react";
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
type Closed = { date: string; symbol: string; name: string | null; quantity: number; proceeds: number; cost: number; result: number; result_pct: number | null; first_buy: string; cost_unknown: boolean };

export default function Positions() {
  const f = useFilters();
  const [tab, setTab] = useState<"open" | "closed">("open");
  const p = useApi<{ positions: Pos[]; cash: Cash[]; issues: string[] }>("/api/portfolio/positions", f.params, [f.version]);
  const c = useApi<{ rows: Closed[] }>(tab === "closed" ? "/api/portfolio/closed" : null, f.params, [f.version]);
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
      {tab === "closed" && (
        <div className="card">
          <Status loading={c.loading} error={c.error} />
          <p className="muted small">Wynik liczony metodą FIFO per konto, koszty i przychody przeliczone po kursie z dnia transakcji.</p>
          <DataTable
            rows={c.data?.rows || []}
            initialSort={["date", "desc"]}
            cols={[
              { key: "date", label: "Data sprzedaży" },
              { key: "symbol", label: "Instrument", render: (r) => <><b>{r.symbol}</b> {r.cost_unknown && <span className="badge bad">koszt?</span>}<div className="muted small">{r.name}</div></> },
              { key: "first_buy", label: "Pierwszy zakup" },
              { key: "quantity", label: "Ilość", num: true, render: (r) => num(r.quantity) },
              { key: "proceeds", label: "Przychód", num: true, render: (r) => money(r.proceeds) },
              { key: "cost", label: "Koszt", num: true, render: (r) => money(r.cost) },
              { key: "result", label: `Wynik (${ccy})`, num: true, render: (r) => <span className={cls(r.result)}>{signedMoney(r.result)}</span> },
              { key: "result_pct", label: "%", num: true, render: (r) => <span className={cls(r.result_pct)}>{pct(r.result_pct)}</span> },
            ]}
          />
        </div>
      )}
    </>
  );
}
