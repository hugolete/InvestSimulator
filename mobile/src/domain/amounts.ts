/**
 * "12,5" or "12.5" -> 12.5. Anything else ("1.000,5", "1e3", "-1") -> null.
 * parseFloat would silently read "12,5" as 12.
 */
export function parseAmount(text: string): number | null {
  const normalized = text.trim().replace(',', '.');
  if (!/^(\d+\.?\d*|\.\d+)$/.test(normalized)) return null;
  const value = Number(normalized);
  return Number.isFinite(value) ? value : null;
}

/** Cut (not rounded) to 8 decimals, so "Max" can never exceed the balance. */
export function truncate8(value: number): number {
  return Math.floor(value * 1e8) / 1e8;
}

/** The "Max" button: a plain decimal string, never "1e-7". */
export function maxInput(available: number): string {
  return truncate8(available)
    .toFixed(8)
    .replace(/\.?0+$/, '');
}

export type AmountCheck = { value: number; error: null } | { value: null; error: string | null };

/** Validation of a buy (USD) or sell (asset quantity) input. No error on an empty field. */
export function checkAmount(text: string, available: number, availableLabel: string): AmountCheck {
  if (!text.trim()) return { value: null, error: null };
  const value = parseAmount(text);
  if (value === null || value <= 0) {
    return { value: null, error: 'Enter an amount greater than 0.' };
  }
  if (value > Number(available.toFixed(8))) {
    return { value: null, error: `Insufficient funds: you have ${availableLabel} available.` };
  }
  return { value, error: null };
}
