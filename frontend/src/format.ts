const cache: Record<string, Intl.NumberFormat> = {};

function nf(key: string, opts: Intl.NumberFormatOptions) {
  return (cache[key] ||= new Intl.NumberFormat("pl-PL", opts));
}

export function money(v: number | null | undefined, ccy?: string, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const s = nf(`m${digits}`, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v);
  return ccy ? `${s} ${ccy}` : s;
}

export function signedMoney(v: number | null | undefined, ccy?: string) {
  if (v === null || v === undefined) return "–";
  return (v > 0 ? "+" : "") + money(v, ccy);
}

export function pct(v: number | null | undefined, digits = 2, signed = true) {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const s = nf(`p${digits}`, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(v * 100);
  return (signed && v > 0 ? "+" : "") + s + "%";
}

export function num(v: number | null | undefined, digits = 4) {
  if (v === null || v === undefined) return "–";
  return nf(`n${digits}`, { maximumFractionDigits: digits }).format(v);
}

export function cls(v: number | null | undefined) {
  if (v === null || v === undefined || Math.abs(v) < 1e-9) return "";
  return v > 0 ? "pos" : "neg";
}

export const TX_LABELS: Record<string, string> = {
  DEPOSIT: "Wpłata",
  WITHDRAWAL: "Wypłata",
  TRANSFER: "Przelew",
  BUY: "Kupno",
  SELL: "Sprzedaż",
  DIVIDEND: "Dywidenda",
  WITHHOLDING_TAX: "Podatek u źródła",
  INTEREST: "Odsetki",
  INTEREST_TAX: "Podatek od odsetek",
  FEE: "Opłata",
  FX: "Przewalutowanie",
  CORPORATE_ACTION: "Zdarzenie korporacyjne",
  SECURITY_IN: "Transfer papierów (przychodzący)",
  SECURITY_OUT: "Transfer papierów (wychodzący)",
  CFD_OPEN: "Otwarcie CFD",
  CFD_CLOSE: "Zamknięcie CFD",
  CFD_RESULT: "Wynik CFD",
  CFD_SWAP: "Swap CFD",
  ADJUSTMENT: "Korekta",
};

export const ASSET_LABELS: Record<string, string> = {
  STOCK: "Akcje", ETF: "ETF", ETN: "ETN", ETC: "ETC", CFD: "CFD", BOND: "Obligacje", OTHER: "Inne", Gotówka: "Gotówka",
};

export const PERIOD_LABELS: Record<string, string> = {
  "1D": "1D", "1W": "1T", "1M": "1M", "3M": "3M", "6M": "6M", YTD: "YTD", "1Y": "1R", "3Y": "3R", "5Y": "5R", MAX: "MAX",
};

// paleta kategoryczna (stała kolejność, zwalidowana pod kątem daltonizmu)
export const SERIES_LIGHT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
export const SERIES_DARK = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];

export function seriesColors(): string[] {
  const dark =
    document.documentElement.dataset.theme === "dark" ||
    (document.documentElement.dataset.theme !== "light" && window.matchMedia?.("(prefers-color-scheme: dark)").matches);
  return dark ? SERIES_DARK : SERIES_LIGHT;
}
