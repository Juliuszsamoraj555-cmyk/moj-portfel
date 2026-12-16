import { useState } from "react";
import { api } from "../api";
import { DataTable, Status } from "../components";
import { money, num, TX_LABELS } from "../format";
import { useApi, useFilters } from "../state";

type ReconRow = { symbol: string; expected: number; computed: number; ok: boolean };
type FilePreview = {
  filename: string; broker: string; period: [string | null, string | null];
  accounts: { key: string; broker: string; number: string; currency: string; existing_id: number | null; existing_name: string | null; operations: number; new_operations: number }[];
  total_operations: number; new_operations: number; duplicates: number; counts: Record<string, number>;
  errors: { row: string; message: string }[]; warnings: string[];
  instruments: { symbol: string; yahoo_symbol: string | null; currency: string | null; asset_type: string; isin: string | null; name: string | null; new: boolean }[];
  reconciliation: Record<string, { as_of: string | null; positions: ReconRow[]; cash: { currency: string; expected: number; computed: number; ok: boolean }[]; ok: boolean; checked: boolean }>;
  reconciliation_ok: boolean;
  operations: { date: string; type: string; symbol: string | null; quantity: number | null; price: number | null; amount: number; currency: string; description: string | null }[];
};
type Preview = { token: string; files: FilePreview[]; skipped: string[]; total_operations: number; new_operations: number; duplicates: number; has_issues: boolean };
type Batch = { id: number; broker: string; filename: string; status: string; created_at: string; transactions: number; summary: { period?: [string, string]; inserted?: number } };

function plural(n: number) {
  if (n === 1) return "plik";
  const d = n % 10, t = n % 100;
  return d >= 2 && d <= 4 && (t < 12 || t > 14) ? "pliki" : "plików";
}

const STATUS: Record<string, string> = { OK: "OK", DO_WYJASNIENIA: "Do wyjaśnienia", ZAAKCEPTOWANY: "Zaakceptowany" };

export default function ImportPage() {
  const f = useFilters();
  const [files, setFiles] = useState<File[]>([]);
  const [broker, setBroker] = useState("");
  const [pv, setPv] = useState<Preview | null>(null);
  const [types, setTypes] = useState<Record<string, string>>({});
  const [accept, setAccept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const hist = useApi<Batch[]>("/api/imports");

  const upload = async () => {
    if (!files.length) return;
    setBusy(true); setErr(null); setMsg(null); setPv(null); setAccept(false);
    const fd = new FormData();
    files.forEach((file) => fd.append("files", file));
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
      const r = await api.post<{ inserted: number; batches: { filename: string; status: string }[] }>("/api/imports/commit", { token: pv.token, account_types: types, accept_issues: accept });
      const bad = r.batches.filter((b) => b.status !== "OK").length;
      setMsg(`Zaimportowano ${r.inserted} operacji z ${r.batches.length} ${r.batches.length === 1 ? "pliku" : "plików"}${bad ? ` (${bad} oznaczone „do wyjaśnienia”)` : ""}.`);
      setPv(null); setFiles([]);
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

  return (
    <>
      <h1>Import operacji</h1>
      <div className="card">
        <p className="muted" style={{ marginTop: 0 }}>
          Możesz wgrać od razu <b>archiwum .zip</b> pobrane z XTB (wszystkie konta naraz) albo zaznaczyć kilka plików.<br />
          <b>XTB</b>: eksport historii konta z xStation (.xlsx lub .zip). <b>Interactive Brokers</b>: Activity Statement (.csv) – można wgrywać
          wiele okresów, duplikaty są pomijane.
        </p>
        <div className="row">
          <input type="file" multiple accept=".zip,.xlsx,.csv,.txt" onChange={(e) => setFiles(Array.from(e.target.files || []))} />
          <select value={broker} onChange={(e) => setBroker(e.target.value)}>
            <option value="">Wykryj automatycznie</option>
            <option value="XTB">XTB</option>
            <option value="IBKR">Interactive Brokers</option>
          </select>
          <button className="primary" disabled={!files.length || busy} onClick={upload}>{busy ? "Przetwarzanie…" : "Podgląd importu"}</button>
        </div>
        {files.length > 1 && <div className="muted small" style={{ marginTop: 6 }}>Wybrano plików: {files.length}</div>}
      </div>
      {err && <div className="alert err">{err}</div>}
      {msg && <div className="alert ok">{msg}</div>}

      {pv && (
        <>
          <div className="card">
            <h2>Podsumowanie: {pv.files.length} {plural(pv.files.length)}</h2>
            <DataTable
              rows={pv.files}
              cols={[
                { key: "filename", label: "Plik", render: (x) => <span className="small">{x.filename}</span> },
                { key: "broker", label: "Broker" },
                { key: "accounts", label: "Konto", render: (x) => x.accounts.map((a) => `${a.number} (${a.currency})`).join(", ") },
                { key: "new_operations", label: "Nowe operacje", num: true },
                { key: "duplicates", label: "Duplikaty", num: true },
                { key: "check", label: "Uzgodnienie", render: (x) => (x.reconciliation_ok ? <span className="badge ok">zgodne</span> : <span className="badge bad">niezgodne</span>) },
                { key: "errors", label: "Błędy", render: (x) => (x.errors.length ? <span className="badge bad">{x.errors.length}</span> : <span className="badge ok">0</span>) },
              ]}
            />
            {!!pv.skipped.length && <div className="alert warn small" style={{ marginTop: 10 }}>Pominięte w archiwum: {pv.skipped.join("; ")}</div>}
          </div>

          {pv.files.map((file) => (
            <FileSection key={file.filename} file={file} types={types} setTypes={setTypes} />
          ))}

          <div className="card">
            {pv.has_issues && (
              <label className="check" style={{ marginBottom: 10 }}>
                <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
                Rozumiem błędy/niezgodności – zaimportuj mimo to (pliki z problemami zostaną oznaczone „do wyjaśnienia”)
              </label>
            )}
            <div className="row">
              <button className="primary" disabled={busy || (pv.has_issues && !accept)} onClick={commit}>
                {pv.new_operations === 0 ? "Zapisz stan brokera (0 nowych operacji)" : `Zatwierdź import (${pv.new_operations} operacji)`}
              </button>
              <button onClick={() => setPv(null)}>Anuluj</button>
              <span className="muted small">Wszystkie pliki zapisywane są razem – albo wszystkie, albo żaden.</span>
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
            { key: "filename", label: "Plik", render: (b) => <span className="small">{b.filename}</span> },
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

function FileSection({ file, types, setTypes }: { file: FilePreview; types: Record<string, string>; setTypes: (t: Record<string, string>) => void }) {
  const ok = file.reconciliation_ok && !file.errors.length;
  return (
    <details className="card" open={!ok}>
      <summary style={{ cursor: "pointer" }}>
        <b>{file.filename}</b> · {file.broker} {file.period[0] && `(${file.period[0]} – ${file.period[1]})`} ·{" "}
        {ok ? <span className="badge ok">zgodne</span> : <span className="badge bad">wymaga uwagi</span>}
      </summary>
      <div style={{ marginTop: 12 }}>
        <div className="row small" style={{ marginBottom: 12 }}>
          <span>Operacji: <b>{file.total_operations}</b>, nowych: <b>{file.new_operations}</b>, duplikatów: <b>{file.duplicates}</b></span>
          {Object.entries(file.counts).map(([t, n]) => <span key={t} className="badge">{TX_LABELS[t] || t}: {n}</span>)}
        </div>
        <DataTable
          rows={file.accounts}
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

        {file.errors.length > 0 && (
          <div className="alert err" style={{ marginTop: 12 }}>
            <b>Błędy ({file.errors.length}) – te wiersze NIE zostaną zaimportowane:</b>
            <ul>{file.errors.slice(0, 50).map((e, i) => <li key={i}><code>{e.row}</code>: {e.message}</li>)}</ul>
          </div>
        )}
        {file.warnings.length > 0 && (
          <div className="alert warn" style={{ marginTop: 12 }}>
            <b>Ostrzeżenia ({file.warnings.length}):</b>
            <ul>{file.warnings.slice(0, 50).map((w, i) => <li key={i}>{w}</li>)}</ul>
          </div>
        )}

        <h2 style={{ marginTop: 16 }}>Uzgodnienie ze stanem u brokera {file.reconciliation_ok ? <span className="badge ok">zgodne</span> : <span className="badge bad">niezgodne</span>}</h2>
        {Object.entries(file.reconciliation).map(([k, r]) => (
          <div key={k} style={{ marginBottom: 12 }}>
            <div className="muted small">{k} – stan na {r.as_of || "?"} {!r.checked && "(raport nie zawiera stanu do porównania)"}</div>
            <DataTable
              rows={[
                ...r.positions.map((p) => ({ what: p.symbol, expected: p.expected, computed: p.computed, ok: p.ok, cash: false })),
                ...r.cash.map((c) => ({ what: `Gotówka ${c.currency}`, expected: c.expected, computed: c.computed, ok: c.ok, cash: true })),
              ]}
              cols={[
                { key: "what", label: "Pozycja" },
                { key: "expected", label: "Wg brokera", num: true, render: (x) => (x.cash ? money(x.expected) : num(x.expected)) },
                { key: "computed", label: "Wyliczone", num: true, render: (x) => (x.cash ? money(x.computed) : num(x.computed)) },
                { key: "ok", label: "", render: (x) => (x.ok ? <span className="badge ok">✓</span> : <span className="badge bad">✗ różnica {num(x.computed - x.expected)}</span>) },
              ]}
            />
          </div>
        ))}

        <details style={{ marginTop: 8 }}>
          <summary style={{ cursor: "pointer" }}>Instrumenty ({file.instruments.length})</summary>
          <DataTable
            rows={file.instruments}
            cols={[
              { key: "symbol", label: "Symbol brokera" },
              { key: "yahoo_symbol", label: "Symbol Yahoo", render: (i) => i.yahoo_symbol || <span className="badge bad">brak</span> },
              { key: "asset_type", label: "Typ" },
              { key: "currency", label: "Waluta" },
              { key: "new", label: "", render: (i) => (i.new ? <span className="badge">nowy</span> : <span className="badge ok">znany</span>) },
            ]}
          />
        </details>
        <details style={{ marginTop: 8 }}>
          <summary style={{ cursor: "pointer" }}>Nowe operacje ({file.operations.length})</summary>
          <div style={{ maxHeight: 400, overflow: "auto" }}>
            <DataTable
              rows={file.operations}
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
        </details>
      </div>
    </details>
  );
}
