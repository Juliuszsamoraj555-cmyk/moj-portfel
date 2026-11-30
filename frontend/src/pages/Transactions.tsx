import { useState } from "react";
import { api } from "../api";
import { DataTable, Status } from "../components";
import { money, num, TX_LABELS } from "../format";
import { useApi, useFilters } from "../state";

type Tx = {
  id: number; account_id: number; account: string; instrument_id: number | null; symbol: string | null; type: string; date: string;
  quantity: number | null; price: number | null; amount: number; currency: string; commission: number | null; cost_basis: number | null;
  group_id: string | null; source: string; description: string | null; note: string | null;
};
type Inst = { id: number; symbol: string; name: string | null; currency: string };

const EMPTY = { account_id: 0, instrument_id: null as number | null, type: "BUY", date: new Date().toISOString().slice(0, 10), quantity: null as number | null, price: null as number | null, amount: 0, currency: "PLN", commission: null as number | null, cost_basis: null as number | null, group_id: null as string | null, note: "" };

const HINTS: Record<string, string> = {
  BUY: "Kwota ujemna = gotówka pobrana z konta (z prowizją). Cena w walucie instrumentu.",
  SELL: "Kwota dodatnia = gotówka otrzymana (po prowizji).",
  DEPOSIT: "Kwota dodatnia.",
  WITHDRAWAL: "Kwota ujemna.",
  TRANSFER: "Przelew między kontami: ujemny na koncie źródłowym, dodatni na docelowym.",
  CORPORATE_ACTION: "Split: dodatnia ilość nowych akcji (np. split 4:1 przy 10 szt. → +30). Zmiana tickera: dwie operacje z tym samym ID grupy (−stary, +nowy).",
  SECURITY_IN: "Transfer akcji od innego brokera – podaj koszt nabycia w polu „koszt”.",
  WITHHOLDING_TAX: "Kwota ujemna (zwrot podatku – dodatnia).",
  FEE: "Kwota ujemna.",
};

export default function Transactions() {
  const f = useFilters();
  const [filter, setFilter] = useState({ account_id: "", type: "", start: "", end: "" });
  const [offset, setOffset] = useState(0);
  const list = useApi<{ total: number; rows: Tx[] }>("/api/transactions", { ...filter, limit: 200, offset }, [f.version]);
  const insts = useApi<Inst[]>("/api/instruments");
  const [edit, setEdit] = useState<(typeof EMPTY & { id?: number }) | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    if (!edit) return;
    setErr(null);
    try {
      const body = { ...edit, note: edit.note || null };
      if (edit.id) await api.put(`/api/transactions/${edit.id}`, body);
      else await api.post("/api/transactions", body);
      setEdit(null);
      list.reload(); f.bump();
    } catch (e) {
      setErr((e as Error).message);
    }
  };
  const remove = async (t: Tx) => {
    if (!confirm(`Usunąć operację ${TX_LABELS[t.type]} z ${t.date}?`)) return;
    await api.del(`/api/transactions/${t.id}`);
    list.reload(); f.bump();
  };
  const set = (k: string, v: unknown) => setEdit((e) => (e ? { ...e, [k]: v } : e));
  const numOrNull = (v: string) => (v === "" ? null : Number(v.replace(",", ".")));

  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}>
        <h1 style={{ margin: 0 }}>Operacje</h1>
        <span className="spacer" />
        <button className="primary" onClick={() => setEdit({ ...EMPTY, account_id: f.allAccounts[0]?.id || 0, currency: f.allAccounts[0]?.currency || "PLN" })} disabled={!f.allAccounts.length}>
          + Dodaj operację
        </button>
      </div>
      {!f.allAccounts.length && <div className="alert warn">Najpierw utwórz konto (Ustawienia) lub zaimportuj plik.</div>}
      <div className="card">
        <div className="row" style={{ marginBottom: 12 }}>
          <select value={filter.account_id} onChange={(e) => { setOffset(0); setFilter({ ...filter, account_id: e.target.value }); }}>
            <option value="">Wszystkie konta</option>
            {f.allAccounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          <select value={filter.type} onChange={(e) => { setOffset(0); setFilter({ ...filter, type: e.target.value }); }}>
            <option value="">Wszystkie typy</option>
            {Object.entries(TX_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <input type="date" value={filter.start} onChange={(e) => setFilter({ ...filter, start: e.target.value })} />
          <input type="date" value={filter.end} onChange={(e) => setFilter({ ...filter, end: e.target.value })} />
          <span className="spacer" />
          <span className="muted small">{list.data?.total ?? 0} operacji</span>
        </div>
        <Status loading={list.loading && !list.data} error={list.error} />
        <DataTable
          rows={list.data?.rows || []}
          cols={[
            { key: "date", label: "Data" },
            { key: "account", label: "Konto", render: (t) => <span className="small">{t.account}</span> },
            { key: "type", label: "Typ", render: (t) => TX_LABELS[t.type] || t.type },
            { key: "symbol", label: "Instrument", render: (t) => t.symbol || "" },
            { key: "quantity", label: "Ilość", num: true, render: (t) => (t.quantity !== null ? num(t.quantity) : "") },
            { key: "price", label: "Cena", num: true, render: (t) => (t.price !== null ? num(t.price) : "") },
            { key: "amount", label: "Kwota", num: true, render: (t) => money(t.amount, t.currency) },
            { key: "source", label: "Źródło", render: (t) => <span className="badge">{t.source}</span> },
            { key: "description", label: "Opis", render: (t) => <span className="small muted">{t.note || t.description}</span> },
            { key: "act", label: "", render: (t) => (
              <div className="row">
                <button onClick={() => setEdit({ ...EMPTY, ...t, note: t.note || "" })}>Edytuj</button>
                <button className="danger" onClick={() => remove(t)}>Usuń</button>
              </div>
            ) },
          ]}
        />
        <div className="row" style={{ marginTop: 10 }}>
          <button disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 200))}>← Nowsze</button>
          <button disabled={(list.data?.total || 0) <= offset + 200} onClick={() => setOffset(offset + 200)}>Starsze →</button>
        </div>
      </div>

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h2>{edit.id ? "Edycja operacji" : "Nowa operacja"}</h2>
            {edit.id && <div className="alert warn small">Edytujesz operację z importu – ponowny import tego samego pliku jej nie nadpisze.</div>}
            <div className="form-grid">
              <label className="field">Konto
                <select value={edit.account_id} onChange={(e) => set("account_id", Number(e.target.value))}>
                  {f.allAccounts.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              </label>
              <label className="field">Typ
                <select value={edit.type} onChange={(e) => set("type", e.target.value)}>
                  {Object.entries(TX_LABELS).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </label>
              <label className="field">Data<input type="date" value={edit.date} onChange={(e) => set("date", e.target.value)} /></label>
              <label className="field">Instrument
                <select value={edit.instrument_id ?? ""} onChange={(e) => set("instrument_id", e.target.value ? Number(e.target.value) : null)}>
                  <option value="">—</option>
                  {(insts.data || []).map((i) => <option key={i.id} value={i.id}>{i.symbol} {i.name ? `– ${i.name}` : ""}</option>)}
                </select>
              </label>
              <label className="field">Ilość<input value={edit.quantity ?? ""} onChange={(e) => set("quantity", numOrNull(e.target.value))} /></label>
              <label className="field">Cena (waluta instrumentu)<input value={edit.price ?? ""} onChange={(e) => set("price", numOrNull(e.target.value))} /></label>
              <label className="field">Kwota (wpływ na gotówkę, ze znakiem)<input value={edit.amount} onChange={(e) => set("amount", numOrNull(e.target.value) ?? 0)} /></label>
              <label className="field">Waluta kwoty<input value={edit.currency} maxLength={3} onChange={(e) => set("currency", e.target.value.toUpperCase())} /></label>
              <label className="field">Koszt nabycia (transfer papierów)<input value={edit.cost_basis ?? ""} onChange={(e) => set("cost_basis", numOrNull(e.target.value))} /></label>
              <label className="field">ID grupy (zdarzenia korporacyjne)<input value={edit.group_id ?? ""} onChange={(e) => set("group_id", e.target.value || null)} /></label>
            </div>
            <label className="field" style={{ marginTop: 10 }}>Notatka<input value={edit.note} onChange={(e) => set("note", e.target.value)} /></label>
            {HINTS[edit.type] && <p className="muted small">{HINTS[edit.type]}</p>}
            {err && <div className="alert err">{err}</div>}
            <div className="row" style={{ marginTop: 12 }}>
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
