import { useState } from "react";
import { api } from "../api";
import { DataTable, Status } from "../components";
import { ASSET_LABELS, money } from "../format";
import { useApi, useFilters } from "../state";

type Inst = {
  id: number; symbol: string; name: string | null; isin: string | null; asset_type: string; currency: string; exchange: string | null;
  yahoo_symbol: string | null; country: string | null; sector: string | null; multiplier: number; manual_price: number | null;
  manual_price_date: string | null; aliases: string[];
  market: { currency: string | null; last_price: number | null; last_time: string | null; error: string | null; name: string | null; type: string | null } | null;
};
type Hit = { symbol: string; name: string; exchange: string; type: string };

export default function Instruments() {
  const f = useFilters();
  const list = useApi<Inst[]>("/api/instruments");
  const [edit, setEdit] = useState<Inst | null>(null);
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [check, setCheck] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [mergeTo, setMergeTo] = useState("");

  const save = async () => {
    if (!edit) return;
    setErr(null);
    try {
      const { id, aliases, market, ...body } = edit;
      await api.put(`/api/instruments/${id}`, { ...body, yahoo_symbol: body.yahoo_symbol || null });
      setEdit(null); list.reload(); f.bump();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const search = async () => {
    if (!edit) return;
    setHits(null);
    try {
      setHits(await api.get<Hit[]>("/api/market/search", { q: edit.isin || edit.name || edit.symbol }));
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const verify = async () => {
    if (!edit?.yahoo_symbol) return;
    setCheck("Sprawdzam…");
    const r = await api.post<{ ok: boolean; price?: number; currency?: string; name?: string; error?: string }>(`/api/market/check/${encodeURIComponent(edit.yahoo_symbol)}`);
    setCheck(r.ok ? `OK: ${r.name || ""} – ${money(r.price, r.currency || "")}${r.currency && r.currency !== edit.currency ? ` ⚠ waluta notowań ${r.currency} ≠ ${edit.currency}` : ""}` : `Błąd: ${r.error}`);
  };
  const merge = async () => {
    if (!edit || !mergeTo) return;
    if (!confirm("Scalić instrumenty? Operacje i aliasy zostaną przeniesione do wybranego instrumentu.")) return;
    await api.post(`/api/instruments/${edit.id}/merge/${mergeTo}`);
    setEdit(null); list.reload(); f.bump();
  };
  const set = (k: keyof Inst, v: unknown) => setEdit((e) => (e ? { ...e, [k]: v } : e));

  return (
    <>
      <h1>Instrumenty</h1>
      <p className="muted">Mapowanie symboli brokerów na Yahoo Finance. Instrument bez notowań wyceniany jest ceną z ostatniej transakcji lub ceną ręczną.</p>
      <Status loading={list.loading && !list.data} error={list.error} />
      <div className="card">
        <DataTable
          rows={list.data || []}
          initialSort={["symbol", "asc"]}
          cols={[
            { key: "symbol", label: "Instrument", render: (i) => <><b>{i.symbol}</b><div className="muted small">{i.name || i.market?.name}</div></> },
            { key: "asset_type", label: "Typ", render: (i) => ASSET_LABELS[i.asset_type] || i.asset_type },
            { key: "currency", label: "Waluta" },
            { key: "yahoo_symbol", label: "Yahoo", render: (i) => i.yahoo_symbol || <span className="badge bad">brak</span> },
            { key: "price", label: "Ostatni kurs", num: true, value: (i) => i.market?.last_price ?? null, render: (i) => (i.market?.error ? <span className="badge bad" title={i.market.error}>błąd danych</span> : money(i.market?.last_price, i.market?.currency || "")) },
            { key: "aliases", label: "Symbole u brokerów", render: (i) => <span className="small muted">{i.aliases.join(", ")}</span> },
            { key: "isin", label: "ISIN", render: (i) => <span className="small">{i.isin || ""}</span> },
            { key: "act", label: "", render: (i) => <button onClick={() => { setEdit(i); setHits(null); setCheck(null); setErr(null); setMergeTo(""); }}>Edytuj</button> },
          ]}
        />
      </div>

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2>{edit.symbol}</h2>
            <div className="form-grid">
              <label className="field">Symbol (wyświetlany)<input value={edit.symbol} onChange={(e) => set("symbol", e.target.value)} /></label>
              <label className="field">Nazwa<input value={edit.name || ""} onChange={(e) => set("name", e.target.value)} /></label>
              <label className="field">Symbol Yahoo
                <div className="row">
                  <input style={{ flex: 1 }} value={edit.yahoo_symbol || ""} onChange={(e) => set("yahoo_symbol", e.target.value)} />
                  <button onClick={verify}>Sprawdź</button>
                </div>
              </label>
              <label className="field">Typ
                <select value={edit.asset_type} onChange={(e) => set("asset_type", e.target.value)}>
                  {Object.entries(ASSET_LABELS).filter(([k]) => k !== "Gotówka").map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </label>
              <label className="field">Waluta notowań<input value={edit.currency} maxLength={3} onChange={(e) => set("currency", e.target.value.toUpperCase())} /></label>
              <label className="field">ISIN<input value={edit.isin || ""} onChange={(e) => set("isin", e.target.value || null)} /></label>
              <label className="field">Kraj<input value={edit.country || ""} onChange={(e) => set("country", e.target.value || null)} /></label>
              <label className="field">Sektor<input value={edit.sector || ""} onChange={(e) => set("sector", e.target.value || null)} /></label>
              <label className="field">Mnożnik (CFD: wielkość kontraktu)<input value={edit.multiplier} onChange={(e) => set("multiplier", Number(e.target.value) || 1)} /></label>
              <label className="field">Cena ręczna<input value={edit.manual_price ?? ""} onChange={(e) => set("manual_price", e.target.value === "" ? null : Number(e.target.value))} /></label>
              <label className="field">Data ceny ręcznej<input type="date" value={edit.manual_price_date || ""} onChange={(e) => set("manual_price_date", e.target.value || null)} /></label>
            </div>
            {check && <div className="alert warn small" style={{ marginTop: 10 }}>{check}</div>}
            <div className="row" style={{ marginTop: 10 }}>
              <button onClick={search}>Szukaj w Yahoo (ISIN / nazwa)</button>
            </div>
            {hits && (
              <div className="table-wrap" style={{ marginTop: 8 }}>
                <table>
                  <tbody>
                    {hits.map((h) => (
                      <tr key={h.symbol}>
                        <td><b>{h.symbol}</b></td><td className="small">{h.name}</td><td className="small">{h.exchange}</td><td className="small">{h.type}</td>
                        <td><button onClick={() => set("yahoo_symbol", h.symbol)}>Wybierz</button></td>
                      </tr>
                    ))}
                    {!hits.length && <tr><td className="muted">Brak wyników</td></tr>}
                  </tbody>
                </table>
              </div>
            )}
            <div className="row" style={{ marginTop: 14 }}>
              <select value={mergeTo} onChange={(e) => setMergeTo(e.target.value)}>
                <option value="">Scal z innym instrumentem…</option>
                {(list.data || []).filter((i) => i.id !== edit.id).map((i) => <option key={i.id} value={i.id}>{i.symbol} {i.name || ""}</option>)}
              </select>
              <button disabled={!mergeTo} onClick={merge}>Scal</button>
            </div>
            {err && <div className="alert err" style={{ marginTop: 10 }}>{err}</div>}
            <div className="row" style={{ marginTop: 14 }}>
              <span className="spacer" />
              <button onClick={() => setEdit(null)}>Anuluj</button>
              <button className="primary" onClick={save}>Zapisz</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
