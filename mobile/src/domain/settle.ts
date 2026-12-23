// Port of the rules in frontend/src/components/SettleTaxesModal.jsx.
import { parseAmount } from './amounts';
import { eur, usd } from './format';

export interface SettleInput {
  outstanding: number;
  partial: string;
  rate: number | null;
  cash: number;
  canSettle: boolean;
}

export interface SettleState {
  isCredit: boolean;
  /** null = settle everything. */
  partialValue: number | null;
  amountEur: number;
  amountUsd: number | null;
  cashAfter: number | null;
  disabledReason: string | null;
}

export function settleState(input: SettleInput): SettleState {
  const { outstanding, partial, rate, cash, canSettle } = input;
  const isCredit = outstanding < 0;
  const owed = Math.abs(outstanding);

  const filled = partial.trim() !== '';
  const parsed = filled ? parseAmount(partial) : null;
  // The server rounds to the cent, and refuses 0.
  const partialInvalid =
    filled && (parsed === null || Math.round(parsed * 100) < 1 || parsed > owed);
  const partialValue = partialInvalid ? null : parsed;

  const amountEur = partialValue ?? owed;
  const amountUsd = rate !== null ? amountEur * rate : null;
  const cashAfter = amountUsd === null ? null : isCredit ? cash + amountUsd : cash - amountUsd;

  let disabledReason: string | null = null;
  if (outstanding === 0) {
    disabledReason = 'Nothing to settle.';
  } else if (partialInvalid) {
    disabledReason = `The amount must be between €0.01 and ${eur(owed)}.`;
  } else if (!isCredit) {
    // can_settle (from the server) is about the full amount only.
    const affordable = partialValue === null ? canSettle : amountUsd === null || cash >= amountUsd;
    if (!affordable) {
      disabledReason =
        amountUsd !== null
          ? `Insufficient cash: ${usd(amountUsd)} needed, ${usd(cash)} available.`
          : 'Insufficient cash.';
    }
  }

  return { isCredit, partialValue, amountEur, amountUsd, cashAfter, disabledReason };
}
