// Port of calculatePnL in frontend/src/pages/AssetPage.jsx (average cost method).
import type { Trade } from '@/api/types';

import { DUST } from './portfolio';

export interface PnL {
  avgCost: number;
  realized: number;
  /** null while the current price is unknown. */
  unrealized: number | null;
}

/** `history` must be oldest first, as GET /history returns it. */
export function calculatePnL(history: Trade[], symbol: string, price: number | null): PnL {
  let openCost = 0;
  let openQty = 0;
  let realized = 0;

  for (const trade of history) {
    if (trade.symbol !== symbol) continue;

    if (trade.side === 'BUY') {
      openCost += trade.quantity * trade.price;
      openQty += trade.quantity;
    } else if (openQty > 0) {
      const avg = openCost / openQty;
      realized += (trade.price - avg) * trade.quantity;
      openCost -= trade.quantity * avg;
      openQty -= trade.quantity;
    }
  }

  const open = openQty > DUST;
  const avgCost = open ? openCost / openQty : 0;
  const unrealized = !open ? 0 : price ? (price - avgCost) * openQty : null;

  return { avgCost, realized, unrealized };
}
