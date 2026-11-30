import { createContext, ReactNode, useContext, useEffect, useMemo, useState } from "react";
import { api } from "./api";

export type Include = { dividends: boolean; interest: boolean; fees: boolean; cfd: boolean };
export type Account = { id: number; name: string; broker: string; account_type: string; currency: string; external_number: string | null; transactions: number };

type Filters = {
  currency: string;
  setCurrency: (c: string) => void;
  accounts: number[]; // puste = wszystkie
  setAccounts: (a: number[]) => void;
  include: Include;
  setInclude: (i: Include) => void;
  allAccounts: Account[];
  reloadAccounts: () => void;
  params: Record<string, string | undefined>;
  version: number;
  bump: () => void;
};

const Ctx = createContext<Filters | null>(null);

function load<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
}
function save(key: string, v: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(v));
  } catch {
    /* ignoruj */
  }
}

export function FiltersProvider({ children }: { children: ReactNode }) {
  const [currency, setCurrency] = useState<string>(load("pf.currency", "PLN"));
  const [accounts, setAccounts] = useState<number[]>(load("pf.accounts", []));
  const [include, setInclude] = useState<Include | null>(load("pf.include", null));
  const [allAccounts, setAll] = useState<Account[]>([]);
  const [version, setVersion] = useState(0);

  const reloadAccounts = () => api.get<Account[]>("/api/accounts").then(setAll).catch(() => {});
  useEffect(() => {
    reloadAccounts();
    if (!include)
      api.get<{ include: Include }>("/api/settings").then((s) => setInclude(s.include)).catch(() => {});
  }, []);
  useEffect(() => save("pf.currency", currency), [currency]);
  useEffect(() => save("pf.accounts", accounts), [accounts]);
  useEffect(() => {
    if (include) save("pf.include", include);
  }, [include]);

  const inc = include || { dividends: true, interest: true, fees: true, cfd: true };
  const params = useMemo(
    () => ({
      currency,
      accounts: accounts.length ? accounts.join(",") : undefined,
      include: JSON.stringify(inc),
    }),
    [currency, accounts, JSON.stringify(inc)],
  );

  return (
    <Ctx.Provider
      value={{
        currency, setCurrency, accounts, setAccounts, include: inc, setInclude, allAccounts, reloadAccounts,
        params, version, bump: () => setVersion((v) => v + 1),
      }}
    >
      {children}
    </Ctx.Provider>
  );
}

export function useFilters() {
  const c = useContext(Ctx);
  if (!c) throw new Error("FiltersProvider missing");
  return c;
}

export function useApi<T>(url: string | null, params?: Record<string, string | number | undefined | null>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const key = JSON.stringify(params);
  const reload = () => {
    if (!url) return;
    setLoading(true);
    setError(null);
    api
      .get<T>(url, params)
      .then((d) => setData(d))
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };
  useEffect(reload, [url, key, ...deps]);
  return { data, error, loading, reload, setData };
}
