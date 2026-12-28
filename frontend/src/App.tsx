import { useEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import { api } from "./api";
import { FiltersProvider, useFilters } from "./state";
import Dashboard from "./pages/Dashboard";
import Positions from "./pages/Positions";
import Transactions from "./pages/Transactions";
import ImportPage from "./pages/Import";
import Dividends from "./pages/Dividends";
import Tax from "./pages/Tax";
import Structure from "./pages/Structure";
import Analysis from "./pages/Analysis";
import Instruments from "./pages/Instruments";
import Settings from "./pages/Settings";

type AuthState = { configured: boolean; authenticated: boolean };

export default function App() {
  const [auth, setAuth] = useState<AuthState | null>(null);
  const check = () => api.get<AuthState>("/api/auth/status").then(setAuth).catch(() => setAuth({ configured: true, authenticated: false }));
  useEffect(() => {
    check();
    const h = () => setAuth((a) => (a ? { ...a, authenticated: false } : a));
    window.addEventListener("portfel:unauthorized", h);
    return () => window.removeEventListener("portfel:unauthorized", h);
  }, []);
  if (!auth) return null;
  if (!auth.authenticated) return <Login configured={auth.configured} onDone={check} />;
  return (
    <FiltersProvider>
      <Shell onLogout={() => api.post("/api/auth/logout").then(check)} />
    </FiltersProvider>
  );
}

function Login({ configured, onDone }: { configured: boolean; onDone: () => void }) {
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    if (!configured && pw !== pw2) return setErr("Hasła nie są identyczne");
    try {
      await api.post(configured ? "/api/auth/login" : "/api/auth/setup", { password: pw });
      onDone();
    } catch (ex) {
      setErr((ex as Error).message);
    }
  };
  return (
    <form className="card login" onSubmit={submit}>
      <h1>Mój Portfel</h1>
      <p className="muted">{configured ? "Zaloguj się hasłem." : "Pierwsze uruchomienie – ustaw hasło (min. 8 znaków)."}</p>
      <div className="grid">
        <input type="password" placeholder="Hasło" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus />
        {!configured && <input type="password" placeholder="Powtórz hasło" value={pw2} onChange={(e) => setPw2(e.target.value)} />}
        {err && <div className="alert err">{err}</div>}
        <button className="primary" type="submit">{configured ? "Zaloguj" : "Ustaw hasło"}</button>
      </div>
    </form>
  );
}

const NAV = [
  ["/", "Pulpit"],
  ["/pozycje", "Pozycje"],
  ["/analiza", "Analiza i benchmarki"],
  ["/dywidendy", "Dywidendy"],
  ["/podatek", "Podatek"],
  ["/struktura", "Struktura"],
  ["/operacje", "Operacje"],
  ["/import", "Import"],
  ["/instrumenty", "Instrumenty"],
  ["/ustawienia", "Ustawienia"],
];

function Shell({ onLogout }: { onLogout: () => void }) {
  const [open, setOpen] = useState(false);
  const loc = useLocation();
  useEffect(() => setOpen(false), [loc.pathname]);
  return (
    <div className="layout">
      <aside className={`sidebar ${open ? "open" : ""}`}>
        <div className="brand">Mój Portfel</div>
        <nav className="nav">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}>
              {label}
            </NavLink>
          ))}
        </nav>
        <div style={{ padding: "16px 10px" }}>
          <button onClick={onLogout}>Wyloguj</button>
        </div>
      </aside>
      <div className="main">
        <TopBar onMenu={() => setOpen(!open)} />
        <div className="content">
          <Routes>
            <Route path="/" element={<Dashboard />} />
            <Route path="/pozycje" element={<Positions />} />
            <Route path="/analiza" element={<Analysis />} />
            <Route path="/dywidendy" element={<Dividends />} />
            <Route path="/podatek" element={<Tax />} />
            <Route path="/struktura" element={<Structure />} />
            <Route path="/operacje" element={<Transactions />} />
            <Route path="/import" element={<ImportPage />} />
            <Route path="/instrumenty" element={<Instruments />} />
            <Route path="/ustawienia" element={<Settings />} />
          </Routes>
        </div>
      </div>
    </div>
  );
}

const INCLUDE_LABELS: [keyof ReturnType<typeof useFilters>["include"], string][] = [
  ["dividends", "Dywidendy"],
  ["interest", "Odsetki"],
  ["fees", "Opłaty"],
  ["cfd", "CFD"],
];

function TopBar({ onMenu }: { onMenu: () => void }) {
  const f = useFilters();
  const [accOpen, setAccOpen] = useState(false);
  const toggleAcc = (id: number) =>
    f.setAccounts(f.accounts.includes(id) ? f.accounts.filter((a) => a !== id) : [...f.accounts, id]);
  return (
    <div className="topbar">
      <button className="menu-btn" onClick={onMenu} aria-label="Menu">☰</button>
      <div className="seg" title="Waluta prezentacji">
        {["PLN", "USD", "EUR"].map((c) => (
          <button key={c} className={f.currency === c ? "on" : ""} onClick={() => f.setCurrency(c)}>{c}</button>
        ))}
      </div>
      <div style={{ position: "relative" }}>
        <button onClick={() => setAccOpen(!accOpen)}>
          Konta: {f.accounts.length ? `${f.accounts.length} z ${f.allAccounts.length}` : "wszystkie"} ▾
        </button>
        {accOpen && (
          <div className="card" style={{ position: "absolute", top: 36, left: 0, zIndex: 10, minWidth: 280, boxShadow: "0 8px 24px rgba(0,0,0,.15)" }}>
            <label className="check"><input type="checkbox" checked={!f.accounts.length} onChange={() => f.setAccounts([])} /> Wszystkie (portfel zbiorczy)</label>
            <hr style={{ border: 0, borderTop: "1px solid var(--border)" }} />
            {f.allAccounts.map((a) => (
              <div key={a.id}>
                <label className="check"><input type="checkbox" checked={f.accounts.includes(a.id)} onChange={() => toggleAcc(a.id)} /> {a.name}</label>
              </div>
            ))}
            {!f.allAccounts.length && <span className="muted">Brak kont – zaimportuj operacje.</span>}
            <div className="row" style={{ marginTop: 8 }}><span className="spacer" /><button onClick={() => setAccOpen(false)}>Zamknij</button></div>
          </div>
        )}
      </div>
      <span className="muted small">Licz w wyniku:</span>
      {INCLUDE_LABELS.map(([k, label]) => (
        <label key={k} className="check small">
          <input type="checkbox" checked={f.include[k]} onChange={(e) => f.setInclude({ ...f.include, [k]: e.target.checked })} />
          {label}
        </label>
      ))}
    </div>
  );
}
