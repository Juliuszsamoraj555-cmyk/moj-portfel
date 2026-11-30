import { useState } from "react";
import { api } from "../api";
import { DataTable, Status } from "../components";
import { money, num, TX_LABELS } from "../format";
import { useApi, useFilters } from "../state";

type ReconRow = { symbol: string; expected: number; computed: number; ok: boolean };
type Preview = {
  token: string; broker: string; period: [string | null, string | null];
  accounts: { key: string; broker: string; number: string; currency: string; existing_id: number | null; existing_name: string | null; operations: number; new_operations: number }[];
  total_operations: number; new_operations: number; duplicates: number; counts: Record<string, number>;
  errors: { row: string; message: string }[]; warnings: string[];
  instruments: { symbol: string; yahoo_symbol: string | null; currency: string | null; asset_type: string; isin: string | null; name: string | null; new: boolean }[];
  reconciliation: Record<string, { as_of: string | null; positions: ReconRow[]; cash: { currency: string; expected: number; computed: number; ok: boolean }[]; ok: boolean; checked: boolean }>;
  reconciliation_ok: boolean;
  operations: { date: string; type: string; symbol: string | null; quantity: number | null; price: number | null; amount: number; currency: string; description: string | null }[];
};
type Batch = { id: number; broker: string; filename: string; status: string; created_at: string; transactions: number; summary: { period?: [string, string]; inserted?: number; duplicates?: number; errors?: unknown[]; warnings?: string[] } };

const STATUS: Record<string, string> = { OK: "OK", DO_WYJASNIENIA: "Do wyjaśnienia", ZAAKCEPTOWANY: "Zaakceptowany" };

export default function ImportPage() {
  const f = useFilters();
  const [file, setFile] = useState<File | null>(null);
  const [broker, setBroker] = useState("");
  const [pv, setPv] = useState<Preview | null>(null);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [accept, setAccept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const hist = useApi<Batch[]>("/api/imports");

  const upload = async () => {
    if (!file) return;
    setBusy(true); setErr(null); setMsg(null); setPv(null); setAccept(false);
    const fd = new FormData();
    fd.append("file", file);
    if (broker) fd.append("broker", broker);
    try {
      setPv(await api.post<Preview>("/api/imports/preview", fd));
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const commit = async () => {
    if (!pv) return;
    setBusy(true); setErr(null);
    try {
      const r = await api.post<{ status: string; summary: { inserted: number } }>("/api/imports/commit", { token: pv.token, account_types: types, accept_issues: accept });
      setMsg(`Zaimportowano ${r.summary.inserted} operacji (status: ${STATUS[r.status] || r.status}).`);
      setPv(null); setFile(null);
      hist.reload(); f.reloadAccounts(); f.bump();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const rollback = async (b: Batch) => {
    if (!confirm(`Wycofać import "${b.filename}"? Usunie to ${b.transactions} operacji.`)) return;
    await api.del(`/api/imports/${b.id}`);
    hist.reload(); f.bump();
  };
  const acceptBatch = async (b: Batch) => {
    await api.post(`/api/imports/${b.id}/accept`);
    hist.reload();
  };

  const issues = pv ? pv.errors.length > 0 || !pv.reconciliation_ok : false;

  return (
    <>
      <h1>Import operacji</h1>
      <div className="card">
        <p className="muted" style={{ marginTop: 0 }}>
          <b>XTB</b>: eksport historii konta z xStation (.xlsx) – osobno dla każdego konta walutowego.<br />
          <b>Interactive Brokers</b>: Activity Statement w formacie CSV (można wgrywać wiele okresów – duplikaty są pomijane).
        </p>
        <div className="row">
          <input type="file" accept=".xlsx,.csv,.txt" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          <select value={broker} onChange={(e) => setBroker(e.target.value)}>
            <option value="">Wykryj automatycznie</option>
            <option value="XTB">XTB</option>
            <option value="IBKR">Interactive Brokers</option>
          </select>
          <button className="primary" disabled={!file || busy} onClick={upload}>Podgląd importu</button>
        </div>
      </div>
      {err && <div className="alert err">{err}</div>}
      {msg && <div className="alert ok">{msg}</div>}

      {pv && (
        <>
          <div className="card">
            <h2>Podgląd: {pv.broker} {pv.period[0] && `(${pv.period[0]} – ${pv.period[1]})`}</h2>
            <p>
              Operacji w pliku: <b>{pv.total_operations}</b>, nowych: <b>{pv.new_operations}</b>, duplikatów (już w bazie): <b>{pv.duplicates}</b>
            </p>
            <div className="row small" style={{ marginBottom: 12 }}>
              {Object.entries(pv.counts).map(([t, n]) => <span key={t} className="badge">{TX_LABELS[t] || t}: {n}</span>)}
            </div>
            <h2>Konta</h2>
            <DataTable
              rows={pv.accounts}
              cols={[
                { key: "number", label: "Konto", render: (a) => `${a.broker} ${a.number} (${a.currency})` },
                { key: "existing_name", label: "W bazie", render: (a) => a.existing_name || <span className="badge">nowe</span> },
                { key: "type", label: "Typ konta", render: (a) => a.existing_id ? "–" : (
                  <select value={types[a.key] || "STANDARD"} onChange={(e) => setTypes({ ...types, [a.key]: e.target.value })}>
                    <option value="STANDARD">Zwykłe</option>
                    <option value="IKE">IKE</option>
                    <option value="IKZE">IKZE</option>
                  </select>
                ) },
                { key: "new_operations", label: "Nowe operacje", num: true },
              ]}
            />
          </div>

          {pv.errors.length > 0 && (
            <div className="alert err">
              <b>Błędy ({pv.errors.length}) – te wiersze NIE zostaną zaimportowane:</b>
              <ul>{pv.errors.slice(0, 50).map((e, i) => <li key={i}><code>{e.row}</code>: {e.message}</li>)}</ul>
            </div>
          )}
          {pv.warnings.length > 0 && (
            <div className="alert warn">
              <b>Ostrzeżenia ({pv.warnings.length}):</b>
              <ul>{pv.warnings.slice(0, 50).map((w, i) => <li key={i}>{w}</li>)}</ul>
            </div>
          )}

          <div className="card">
            <h2>Uzgodnienie ze stanem w raporcie brokera {pv.reconciliation_ok ? <span className="badge ok">zgodne</span> : <span className="badge bad">niezgodne</span>}</h2>
            {Object.entries(pv.reconciliation).map(([k, r]) => (
              <div key={k} style={{ marginBottom: 12 }}>
                <div className="muted small">{k} – stan na {r.as_of || "?"} {!r.checked && "(raport nie zawiera stanu do porównania)"}</div>
                <DataTable
                  rows={[
                    ...r.positions.map((p) => ({ what: p.symbol, expected: p.expected, computed: p.computed, ok: p.ok, cash: false })),
                    ...r.cash.map((c) => ({ what: `Gotówka ${c.currency}`, expected: c.expected, computed: c.computed, ok: c.ok, cash: true })),
                  ]}
                  cols={[
                    { key: "what", label: "Pozycja" },
                    { key: "expected", label: "Wg brokera", num: true, render: (r) => (r.cash ? money(r.expected) : num(r.expected)) },
                    { key: "computed", label: "Wyliczone", num: true, render: (r) => (r.cash ? money(r.computed) : num(r.computed)) },
                    { key: "ok", label: "", render: (r) => (r.ok ? <span className="badge ok">✓ zgodne</span> : <span className="badge bad">✗ różnica {num(r.computed - r.expected)}</span>) },
                  ]}
                />
              </div>
            ))}
            {!pv.reconciliation_ok && (
              <p className="small">
                Niezgodność zwykle oznacza brakującą historię (np. eksport nie obejmuje początku konta), nieobsłużony typ operacji albo
                zdarzenie korporacyjne. Sprawdź przed zatwierdzeniem.
              </p>
            )}
          </div>

          <div className="card">
            <h2>Instrumenty</h2>
            <DataTable
              rows={pv.instruments}
              cols={[
                { key: "symbol", label: "Symbol brokera" },
                { key: "yahoo_symbol", label: "Symbol Yahoo", render: (i) => i.yahoo_symbol || <span className="badge bad">brak</span> },
                { key: "asset_type", label: "Typ" },
                { key: "currency", label: "Waluta" },
                { key: "isin", label: "ISIN" },
                { key: "new", label: "", render: (i) => (i.new ? <span className="badge">nowy</span> : <span className="badge ok">znany</span>) },
              ]}
            />
            <p className="muted small">Mapowanie symboli możesz poprawić po imporcie w zakładce Instrumenty.</p>
          </div>

          <div className="card">
            <h2>Nowe operacje ({pv.operations.length})</h2>
            <div style={{ maxHeight: 400, overflow: "auto" }}>
              <DataTable
                rows={pv.operations}
                cols={[
                  { key: "date", label: "Data" },
                  { key: "type", label: "Typ", render: (o) => TX_LABELS[o.type] || o.type },
                  { key: "symbol", label: "Instrument", render: (o) => o.symbol || "" },
                  { key: "quantity", label: "Ilość", num: true, render: (o) => (o.quantity !== null ? num(o.quantity) : "") },
                  { key: "price", label: "Cena", num: true, render: (o) => (o.price !== null ? num(o.price) : "") },
                  { key: "amount", label: "Kwota", num: true, render: (o) => money(o.amount, o.currency) },
                  { key: "description", label: "Opis", render: (o) => <span className="small muted">{o.description}</span> },
                ]}
              />
            </div>
          </div>

          <div className="card">
            {issues && (
              <label className="check" style={{ marginBottom: 10 }}>
                <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
                Rozumiem błędy/niezgodności – zaimportuj mimo to (import zostanie oznaczony „do wyjaśnienia”)
              </label>
            )}
            <div className="row">
              <button className="primary" disabled={busy || (issues && !accept) || pv.new_operations === 0} onClick={commit}>
                Zatwierdź import ({pv.new_operations} operacji)
              </button>
              <button onClick={() => setPv(null)}>Anuluj</button>
            </div>
          </div>
        </>
      )}

      <div className="card">
        <h2>Historia importów</h2>
        <Status loading={hist.loading && !hist.data} error={hist.error} />
        <DataTable
          rows={hist.data || []}
          cols={[
            { key: "created_at", label: "Data", render: (b) => b.created_at.slice(0, 16).replace("T", " ") },
            { key: "broker", label: "Broker" },
            { key: "filename", label: "Plik" },
            { key: "period", label: "Okres", render: (b) => (b.summary.period ? `${b.summary.period[0]} – ${b.summary.period[1]}` : "–") },
            { key: "transactions", label: "Operacje", num: true },
            { key: "status", label: "Status", render: (b) => <span className={`badge ${b.status === "DO_WYJASNIENIA" ? "bad" : "ok"}`}>{STATUS[b.status] || b.status}</span> },
            { key: "actions", label: "", render: (b) => (
              <div className="row">
                {b.status === "DO_WYJASNIENIA" && <button onClick={() => acceptBatch(b)}>Akceptuj</button>}
                <button className="danger" onClick={() => rollback(b)}>Wycofaj</button>
              </div>
            ) },
          ]}
        />
      </div>
    </>
  );
}
