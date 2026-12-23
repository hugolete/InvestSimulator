// en-US is set explicitly so the output doesn't depend on the phone's locale.
const money = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

export const NONE = '—';

type Value = number | null | undefined;

const missing = (value: Value): value is null | undefined =>
  value === null || value === undefined || !Number.isFinite(value);

function currency(symbol: string, value: Value, signed: boolean): string {
  if (missing(value)) return NONE;
  // Rounded first, so that -0.001 doesn't print as "-$0.00".
  const rounded = Math.round(value * 100) / 100;
  const sign = rounded < 0 ? '-' : signed && rounded > 0 ? '+' : '';
  return `${sign}${symbol}${money.format(Math.abs(rounded))}`;
}

export const usd = (value: Value) => currency('$', value, false);
export const signedUsd = (value: Value) => currency('$', value, true);
export const eur = (value: Value) => currency('€', value, false);

const smallMoney = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 4,
  maximumFractionDigits: 6,
});

/** The price of one unit. Under $1 it gets 4 to 6 decimals: $0.1312 and $0.1299 must differ. */
export function usdPrice(value: Value): string {
  if (missing(value) || value === 0 || Math.abs(value) >= 1) return usd(value);
  return `${value < 0 ? '-' : ''}$${smallMoney.format(Math.abs(value))}`;
}

/** The change of a price, as precise as the price itself. */
export function priceChange(change: number, current: number): string {
  if (Math.abs(current) >= 1) return signedUsd(change);
  return `${change > 0 ? '+' : ''}${usdPrice(change)}`;
}

export function pct(value: Value): string {
  if (missing(value)) return NONE;
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}%`;
}

export function qty(value: Value, decimals = 4): string {
  return missing(value) ? NONE : value.toFixed(decimals);
}

const pad = (n: number) => String(n).padStart(2, '0');

/** Local day (YYYY-MM-DD). The API sends UTC: cutting the string would give the UTC day. */
export function day(iso: string | null | undefined): string {
  if (!iso) return NONE;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso.slice(0, 10);
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export function time(value: number | string): string {
  const date = new Date(value);
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function shortDate(value: number | string): string {
  const date = new Date(value);
  return `${date.getDate()} ${MONTHS[date.getMonth()]}`;
}

export function dateTime(value: number | string): string {
  const date = new Date(value);
  return `${shortDate(value)} ${date.getFullYear()}, ${time(value)}`;
}
