import { useEffect, useState } from "react";
import { api } from "../api";
import { DataTable } from "../components";
import { useApi, useFilters, type Include } from "../state";

type S = { display_currency: string; include: Include; risk_free_rate: number; benchmarks: string[]; custom_benchmarks: string[] };
type Stats = { at: string; tracked: number; history_fetched: number; quotes_requested: number; quotes_updated: number; skipped_closed_market: number; yahoo_requests: number; stooq_requests: number; errors: number; yahoo_blocked_until: string | null; quote_method?: string | null; batch_status?: string[] };
type Tracked = { symbol: string; reason: string; exchange: string; open: boolean; source: string | null; last_price: number | null; last_time: string | null };
type MS = { last_refresh: string | null; refresh_minutes: number; provider: string; symbols: number; errors: { symbol: string; error: string }[]; stats: Stats | null; stooq_key: boolean; tracked: Tracked[] };

export default function Settings() {
  const f = useFilters();
  const s = useApi<S>("/api/settings");
  const ms = useApi<MS>("/api/market/status");
  const [form, setForm] = useState<S | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pw, setPw] = useState({ old: "", new: "" });
  const [newAcc, setNewAcc] = useState({ name: "", currency: "PLN", account_type: "STANDARD" });
  const [custom, setCustom] = useState("");
  useEffect(() => { if (s.data) setForm(s.data); }, [s.data]);

  const saveSettings = async () => {
    if (!form) return;
    await api.put("/api/settings", form);
    f.setInclude(form.include);
    setMsg("Zapisano ustawienia.");
    f.bump();
  };
  const refresh = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await api.post<{ ok?: number; errors?: number; yahoo_requests?: number; stooq_requests?: number; skipped?: string }>("/api/market/refresh");
      setMsg(r.skipped ? `Pominięto: ${r.skipped}` : `Zaktualizowano kursy ${r.ok} symboli (zapytań: Yahoo ${r.yahoo_requests}, Stooq ${r.stooq_requests}), błędów: ${r.errors}`);
      ms.reload(); f.bump();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const changePw = async () => {
    try {
      await api.post("/api/auth/change-password", pw);
      setMsg("Hasło zmienione."); setPw({ old: "", new: "" });
    } catch (e) {
      setMsg((e as Error).message);
    }
  };
  const updateAccount = async (id: number, name: string, account_type: string, currency: string) => {
    await api.put(`/api/accounts/${id}`, { name, account_type, currency });
    f.reloadAccounts();
  };
  const deleteAccount = async (id: number, name: string) => {
    if (!confirm(`Usunąć konto "${name}" razem ze WSZYSTKIMI jego operacjami?`)) return;
    await api.del(`/api/accounts/${id}`);
    f.reloadAccounts(); f.bump();
  };
  const addAccount = async () => {
    if (!newAcc.name) return;
    await api.post("/api/accounts", { ...newAcc, broker: "MANUAL" });
    setNewAcc({ name: "", currency: "PLN", account_type: "STANDARD" });
    f.reloadAccounts();
  };

  return (
    <>
      <h1>Ustawienia</h1>
      {msg && <div className="alert ok">{msg}</div>}

      <div className="card">
        <h2>Dane rynkowe (Yahoo Finance)</h2>
        <p className="muted small">
          Notowania odświeżane są automatycznie co {ms.data?.refresh_minutes ?? 15} min, gdy aplikacja działa. Ostatnie odświeżenie:{" "}
          {ms.data?.last_refresh ? new Date(ms.data.last_refresh + "Z").toLocaleString("pl-PL") : "nigdy"}. Symboli: {ms.data?.symbols ?? 0}.
        </p>
        {ms.data?.stats && (
          <p className="small">
            Ostatni cykl: śledzonych symboli <b>{ms.data.stats.tracked}</b>, pobrane kursy <b>{ms.data.stats.quotes_updated}/{ms.data.stats.quotes_requested}</b>,
            pominięte (giełda zamknięta) <b>{ms.data.stats.skipped_closed_market}</b>, uzupełniona historia <b>{ms.data.stats.history_fetched}</b> ·
            zapytań: Yahoo <b>{ms.data.stats.yahoo_requests}</b>, Stooq <b>{ms.data.stats.stooq_requests}</b>
            {ms.data.stats.yahoo_blocked_until && <span className="neg"> · Yahoo wstrzymane do {new Date(ms.data.stats.yahoo_blocked_until).toLocaleTimeString("pl-PL")}</span>}
            {ms.data.stats.quote_method && <> · kursy: <b>{ms.data.stats.quote_method}</b></>}
            {!!ms.data.stats.batch_status?.length && <span className="muted"> ({ms.data.stats.batch_status.join("; ")})</span>}
          </p>
        )}
        {!ms.data?.stooq_key && (
          <p className="muted small">Zapasowe źródło Stooq działa bez klucza API. Jeśli zacznie odrzucać zapytania (błąd „wymaga klucza”), ustaw klucz w Renderze jako <code>STOOQ_API_KEY</code>.</p>
        )}
        <button className="primary" disabled={busy} onClick={refresh}>{busy ? "Odświeżanie…" : "Odśwież teraz"}</button>
        {!!ms.data?.tracked.length && (
          <details style={{ marginTop: 12 }}>
            <summary>Śledzone symbole ({ms.data.tracked.length})</summary>
            <DataTable
              rows={ms.data.tracked}
              cols={[
                { key: "symbol", label: "Symbol", render: (t) => <b>{t.symbol}</b> },
                { key: "reason", label: "Powód" },
                { key: "exchange", label: "Rynek" },
                { key: "open", label: "Sesja", render: (t) => (t.open ? <span className="badge ok">trwa</span> : <span className="badge">zamknięta</span>) },
                { key: "last_price", label: "Ostatni kurs", num: true, render: (t) => (t.last_price ?? "–").toString() },
                { key: "last_time", label: "Czas notowania", render: (t) => (t.last_time ? new Date(t.last_time + "Z").toLocaleString("pl-PL") : "–") },
                { key: "source", label: "Źródło", render: (t) => t.source || "–" },
              ]}
            />
          </details>
        )}
        {!!ms.data?.errors.length && (
          <div className="alert warn" style={{ marginTop: 10 }}>
            <b>Symbole z błędem:</b>
            <ul>{ms.data.errors.map((e) => <li key={e.symbol}><code>{e.symbol}</code>: {e.error}</li>)}</ul>
          </div>
        )}
      </div>

      {form && (
        <div className="card">
          <h2>Domyślne ustawienia wyniku</h2>
          <div className="grid" style={{ maxWidth: 520 }}>
            {(["dividends", "interest", "fees", "cfd"] as const).map((k) => (
              <label key={k} className="check">
                <input type="checkbox" checked={form.include[k]} onChange={(e) => setForm({ ...form, include: { ...form.include, [k]: e.target.checked } })} />
                Licz {{ dividends: "dywidendy", interest: "odsetki", fees: "opłaty", cfd: "CFD" }[k]} w stopie zwrotu i zysku
              </label>
            ))}
            <label className="field">Stopa wolna od ryzyka (do wskaźników Sharpe’a/Sortino), %
              <input value={(form.risk_free_rate * 100).toString()} onChange={(e) => setForm({ ...form, risk_free_rate: Number(e.target.value.replace(",", ".")) / 100 || 0 })} />
            </label>
            <label className="field">Własne benchmarki (symbole Yahoo, po przecinku)
              <input value={custom || form.custom_benchmarks.join(", ")} onChange={(e) => { setCustom(e.target.value); setForm({ ...form, custom_benchmarks: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) }); }} />
            </label>
            <label className="field">Domyślnie zaznaczone benchmarki (symbole Yahoo, po przecinku)
              <input value={form.benchmarks.join(", ")} onChange={(e) => setForm({ ...form, benchmarks: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} />
            </label>
            <div><button className="primary" onClick={saveSettings}>Zapisz</button></div>
          </div>
        </div>
      )}

      <div className="card">
        <h2>Konta</h2>
        <DataTable
          rows={f.allAccounts}
          cols={[
            { key: "name", label: "Nazwa", render: (a) => <input defaultValue={a.name} onBlur={(e) => e.target.value !== a.name && updateAccount(a.id, e.target.value, a.account_type, a.currency)} /> },
            { key: "broker", label: "Broker" },
            { key: "external_number", label: "Numer", render: (a) => a.external_number || "–" },
            { key: "currency", label: "Waluta" },
            { key: "account_type", label: "Typ", render: (a) => (
              <select value={a.account_type} onChange={(e) => updateAccount(a.id, a.name, e.target.value, a.currency)}>
                <option value="STANDARD">Zwykłe</option><option value="IKE">IKE</option><option value="IKZE">IKZE</option>
              </select>
            ) },
            { key: "transactions", label: "Operacje", num: true },
            { key: "act", label: "", render: (a) => <button className="danger" onClick={() => deleteAccount(a.id, a.name)}>Usuń</button> },
          ]}
        />
        <div className="row" style={{ marginTop: 12 }}>
          <input placeholder="Nazwa nowego konta (ręcznego)" value={newAcc.name} onChange={(e) => setNewAcc({ ...newAcc, name: e.target.value })} />
          <input style={{ width: 70 }} value={newAcc.currency} maxLength={3} onChange={(e) => setNewAcc({ ...newAcc, currency: e.target.value.toUpperCase() })} />
          <select value={newAcc.account_type} onChange={(e) => setNewAcc({ ...newAcc, account_type: e.target.value })}>
            <option value="STANDARD">Zwykłe</option><option value="IKE">IKE</option><option value="IKZE">IKZE</option>
          </select>
          <button onClick={addAccount}>Dodaj konto</button>
        </div>
      </div>

      <div className="card">
        <h2>Zmiana hasła</h2>
        <div className="row">
          <input type="password" placeholder="Obecne hasło" value={pw.old} onChange={(e) => setPw({ ...pw, old: e.target.value })} />
          <input type="password" placeholder="Nowe hasło (min. 8 znaków)" value={pw.new} onChange={(e) => setPw({ ...pw, new: e.target.value })} />
          <button onClick={changePw}>Zmień</button>
        </div>
      </div>
    </>
  );
}
