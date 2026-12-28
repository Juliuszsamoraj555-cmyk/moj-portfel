import { useMemo, useState } from "react";
import { DataTable, Kpi, Status } from "../components";
import { cls, money, num, pct, signedMoney } from "../format";
import { useApi, useFilters } from "../state";

type Sale = {
  date: string; account: string; broker: string; symbol: string; name: string | null; quantity: number; proceeds: number;
  proceeds_ccy: string; rate: number; rate_date: string | null; rate_source: string; przychod: number; koszty: number;
  dochod: number; cost_unknown: boolean;
};
type Div = {
  date: string; kind: string; account: string; symbol: string | null; name: string | null; country: string | null; ccy: string;
  gross_orig: number; wht_orig: number; rate: number; gross: number; wht: number; wht_pct: number | null; limit: number;
  tax_pl: number; credit: number; to_pay: number; excess_wht: number;
};
type Cfd = { date: string; symbol: string | null; type: string; pln: number };
type TaxData = {
  year: number; empty?: boolean; deadline: string; excluded_accounts: string[]; available_years: number[]; fx_source: string;
  nbp_errors: Record<string, string>;
  section_c: { przychod: number; koszty: number; dochod: number; strata: number };
  losses: { use: boolean; deducted: number; from: { from_year: number; deducted: number }[]; available: { year: number; loss: number; remaining: number }[] };
  section_d: { podstawa: number; podatek: number };
  section_g: { tax_pl: number; credit: number; to_pay: number };
  total_to_pay: number;
  per_broker: Record<string, { przychod: number; koszty: number; dochod: number }>;
  sales: Sale[]; cfd: Cfd[]; dividends: Div[];
  skipped: { gpw_dividends: number; xtb_interest: number };
  years: { year: number; przychod: number; koszty: number; dochod: number }[];
  notes: string[];
};

const zl = (v: number | null | undefined) => money(v, "zł");

export default function Tax() {
  const f = useFilters();
  const [year, setYear] = useState<number>(new Date().getFullYear());
  const [useLosses, setUseLosses] = useState(true);
  const d = useApi<TaxData>("/api/tax", { year, losses: useLosses ? "true" : "false" }, [f.version]);
  const t = d.data;

  const cfdByInst = useMemo(() => {
    const m: Record<string, { symbol: string; wynik: number; swap: number; n: number }> = {};
    (t?.cfd || []).forEach((r) => {
      const k = r.symbol || "?";
      m[k] ||= { symbol: k, wynik: 0, swap: 0, n: 0 };
      if (r.type === "wynik") { m[k].wynik += r.pln; m[k].n += 1; } else m[k].swap += r.pln;
    });
    return Object.values(m);
  }, [t]);

  const years = t?.available_years?.length ? t.available_years : [year];
  const isCurrent = year === new Date().getFullYear();

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Podatek od zysków kapitałowych (PIT-38)</h1>
        <span className="spacer" />
        <label className="check small"><input type="checkbox" checked={useLosses} onChange={(e) => setUseLosses(e.target.checked)} /> odliczaj straty z lat ubiegłych</label>
        <div className="seg">
          {years.map((y) => <button key={y} className={year === y ? "on" : ""} onClick={() => setYear(y)}>{y}</button>)}
        </div>
      </div>
      <Status loading={d.loading && !t} error={d.error} />
      {t?.empty && <div className="card">Brak operacji na kontach opodatkowanych (zwykłych).</div>}
      {t && !t.empty && (
        <>
          {t.fx_source !== "NBP" && (
            <div className="alert warn small">
              Część kursów walut nie pochodzi z NBP ({Object.keys(t.nbp_errors || {}).join(", ") || "brak danych"}) – wynik jest przybliżony.
              Spróbuj ponownie później; kursy NBP pobierają się automatycznie.
            </div>
          )}
          {isCurrent && <div className="alert warn small">Rok {year} jeszcze trwa – to stan na dziś, na podstawie zaimportowanych operacji. Ostateczny wynik zależy od transakcji do 31 grudnia.</div>}

          <div className="grid kpis">
            <Kpi label={`Do zapłaty za ${year} (szacunek)`} value={zl(t.total_to_pay)} className={t.total_to_pay > 0 ? "neg" : ""}
              sub={<span className="muted">termin: {t.deadline.split("-").reverse().join(".")} (PIT-38)</span>} />
            <Kpi label="Podatek od sprzedaży i CFD (19%)" value={zl(t.section_d.podatek)} sub={<span className="muted">podstawa {zl(t.section_d.podstawa)}</span>} />
            <Kpi label="Podatek od dywidend zagranicznych" value={zl(t.section_g.to_pay)} sub={<span className="muted">19% {money(t.section_g.tax_pl)} − pobrany za granicą {money(t.section_g.credit)}</span>} />
            <Kpi label={t.section_c.strata > 0 ? `Strata ${year}` : `Dochód ${year}`} value={t.section_c.strata > 0 ? zl(-t.section_c.strata) : zl(t.section_c.dochod)}
              className={t.section_c.strata > 0 ? "neg" : "pos"}
              sub={t.section_c.strata > 0 ? <span className="muted">do odliczenia w kolejnych 5 latach</span> : undefined} />
          </div>

          <div className="grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))" }}>
            <div className="card">
              <h2>PIT-38 – zbycie papierów i instrumenty pochodne</h2>
              <table>
                <tbody>
                  <tr><td>Przychód</td><td className="num">{zl(t.section_c.przychod)}</td></tr>
                  <tr><td>Koszty uzyskania przychodu</td><td className="num">{zl(t.section_c.koszty)}</td></tr>
                  <tr><td><b>{t.section_c.strata > 0 ? "Strata" : "Dochód"}</b></td><td className={`num ${t.section_c.strata > 0 ? "neg" : "pos"}`}><b>{t.section_c.strata > 0 ? zl(t.section_c.strata) : zl(t.section_c.dochod)}</b></td></tr>
                  <tr><td>Straty z lat ubiegłych odliczone {t.losses.from.map((l) => `(z ${l.from_year})`).join(" ")}</td><td className="num">{zl(t.losses.deducted)}</td></tr>
                  <tr><td>Podstawa opodatkowania (zaokrąglona do zł)</td><td className="num">{zl(t.section_d.podstawa)}</td></tr>
                  <tr><td><b>Podatek 19% (zaokrąglony do zł)</b></td><td className="num"><b>{zl(t.section_d.podatek)}</b></td></tr>
                </tbody>
              </table>
              <h2 style={{ marginTop: 16 }}>Dywidendy zagraniczne (sekcja G)</h2>
              <table>
                <tbody>
                  <tr><td>Podatek 19% od dywidend brutto</td><td className="num">{zl(t.section_g.tax_pl)}</td></tr>
                  <tr><td>Podatek zapłacony za granicą (do wysokości stawki z umowy)</td><td className="num">{zl(t.section_g.credit)}</td></tr>
                  <tr><td><b>Do zapłaty (zaokrąglone do zł)</b></td><td className="num"><b>{zl(t.section_g.to_pay)}</b></td></tr>
                </tbody>
              </table>
            </div>
            <div className="card">
              <h2>Podział na brokerów</h2>
              <p className="muted small" style={{ marginTop: -6 }}>XTB wystawia PIT-8C – porównaj te kwoty z informacją od brokera. IBKR PIT-8C nie wystawia: te transakcje wpisujesz sam.</p>
              <DataTable
                rows={Object.entries(t.per_broker).map(([b, v]) => ({ b, ...v }))}
                cols={[
                  { key: "b", label: "Broker" },
                  { key: "przychod", label: "Przychód", num: true, render: (r) => money(r.przychod) },
                  { key: "koszty", label: "Koszty", num: true, render: (r) => money(r.koszty) },
                  { key: "dochod", label: "Dochód / strata", num: true, render: (r) => <span className={cls(r.dochod)}>{signedMoney(r.dochod)}</span> },
                ]}
              />
              <h2 style={{ marginTop: 16 }}>Wyniki w latach</h2>
              <DataTable
                rows={t.years}
                cols={[
                  { key: "year", label: "Rok" },
                  { key: "przychod", label: "Przychód", num: true, render: (r) => money(r.przychod) },
                  { key: "koszty", label: "Koszty", num: true, render: (r) => money(r.koszty) },
                  { key: "dochod", label: "Dochód / strata", num: true, render: (r) => <span className={cls(r.dochod)}>{signedMoney(r.dochod)}</span> },
                ]}
              />
              {!!t.losses.available.length && (
                <p className="small">
                  Straty z poprzednich lat: {t.losses.available.map((l) => `${l.year}: ${money(l.loss)} zł (pozostało ${money(l.remaining)} zł)`).join("; ")}.
                </p>
              )}
              <p className="muted small">
                Pominięte, bo rozlicza płatnik: dywidendy ze spółek z GPW ({money(t.skipped.gpw_dividends)} zł),
                odsetki od wolnych środków w XTB ({money(t.skipped.xtb_interest)} zł).
                {!!t.excluded_accounts.length && <> Konta IKE/IKZE pominięte: {t.excluded_accounts.join(", ")}.</>}
              </p>
            </div>
          </div>

          <div className="card">
            <h2>Sprzedaże w {year} ({t.sales.length})</h2>
            <p className="muted small" style={{ marginTop: -6 }}>Koszt FIFO per konto; kurs NBP z dnia roboczego przed transakcją (dla zakupu – przed dniem zakupu).</p>
            <div style={{ maxHeight: 520, overflow: "auto" }}>
              <DataTable
                rows={t.sales}
                initialSort={["date", "asc"]}
                cols={[
                  { key: "date", label: "Data" },
                  { key: "symbol", label: "Instrument", render: (r) => <><b>{r.symbol}</b> {r.cost_unknown && <span className="badge bad">koszt?</span>}<div className="muted small">{r.account}</div></> },
                  { key: "quantity", label: "Ilość", num: true, render: (r) => num(r.quantity) },
                  { key: "proceeds", label: "Przychód (waluta)", num: true, render: (r) => money(r.proceeds, r.proceeds_ccy) },
                  { key: "rate", label: "Kurs", num: true, render: (r) => r.proceeds_ccy === "PLN" ? "–" : <span title={`${r.rate_source} ${r.rate_date || ""}`}>{num(r.rate, 4)}{r.rate_source !== "NBP" && " ~"}</span> },
                  { key: "przychod", label: "Przychód (zł)", num: true, render: (r) => money(r.przychod) },
                  { key: "koszty", label: "Koszty (zł)", num: true, render: (r) => money(r.koszty) },
                  { key: "dochod", label: "Dochód (zł)", num: true, render: (r) => <span className={cls(r.dochod)}>{signedMoney(r.dochod)}</span> },
                ]}
              />
            </div>
          </div>

          {!!cfdByInst.length && (
            <div className="card">
              <h2>CFD w {year}</h2>
              <DataTable
                rows={cfdByInst}
                cols={[
                  { key: "symbol", label: "Instrument", render: (r) => <b>{r.symbol}</b> },
                  { key: "n", label: "Zamkniętych pozycji", num: true },
                  { key: "wynik", label: "Wynik (zł)", num: true, render: (r) => <span className={cls(r.wynik)}>{signedMoney(r.wynik)}</span> },
                  { key: "swap", label: "Swapy (zł)", num: true, render: (r) => <span className={cls(r.swap)}>{signedMoney(r.swap)}</span> },
                ]}
              />
            </div>
          )}

          <div className="card">
            <h2>Dywidendy i odsetki zagraniczne w {year} ({t.dividends.length})</h2>
            <DataTable
              rows={t.dividends}
              initialSort={["date", "asc"]}
              cols={[
                { key: "date", label: "Data" },
                { key: "symbol", label: "Instrument", render: (r) => <><b>{r.symbol || (r.kind === "interest" ? "odsetki" : "–")}</b> <span className="muted small">{r.country || ""}</span><div className="muted small">{r.account}</div></> },
                { key: "gross_orig", label: "Brutto (waluta)", num: true, render: (r) => money(r.gross_orig, r.ccy) },
                { key: "gross", label: "Brutto (zł)", num: true, render: (r) => money(r.gross) },
                { key: "wht", label: "Pobrany za granicą", num: true, render: (r) => <>{money(r.wht)}<div className="small muted">{pct(r.wht_pct, 1, false)}</div></> },
                { key: "limit", label: "Limit z umowy", num: true, render: (r) => pct(r.limit, 0, false) },
                { key: "tax_pl", label: "19%", num: true, render: (r) => money(r.tax_pl) },
                { key: "to_pay", label: "Do dopłaty", num: true, render: (r) => <b>{money(r.to_pay)}</b> },
              ]}
            />
          </div>

          <div className="card">
            <h2>Założenia i ograniczenia</h2>
            <ul className="small">{t.notes.map((n) => <li key={n}>{n}</li>)}</ul>
          </div>
        </>
      )}
    </>
  );
}
