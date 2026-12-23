// Response shapes, written from the backend code (api/main.py, api/services/*).

export type AssetType = 'stock' | 'etf' | 'crypto' | 'currency';
export type TaxRegime = 'BE' | null;

/** GET /api/profiles (no trailing slash: it would cause a redirect) */
export interface ProfileSummary {
  id: number;
  name: string;
}

export interface PortfolioAsset {
  symbol: string;
  name: string;
  type: AssetType;
  sector: string | null;
  quantity: number;
  worth: number;
}

/** GET /api/profiles/{id} */
export interface Profile {
  profileName: string;
  assets: PortfolioAsset[];
  total_worth: number;
  performance: number;
  allocation: Record<string, number>;
  tax_regime: TaxRegime;
  taxes_outstanding_eur: number;
  taxes_outstanding_usd: number | null;
  net_worth_usd: number | null;
  net_performance_pct: number | null;
}

/** GET /api/assets */
export interface Asset {
  symbol: string;
  name: string;
  type: AssetType;
  sector: string | null;
  price: number;
}

/** GET /api/assets/{symbol}. An unknown symbol returns 200 with {error}. */
export type AssetDetails =
  (Asset & { tob_category: string; tob_rate: number | null }) | { error: string };

/** GET /api/allprices */
export type AllPrices = Record<string, number>;

/** GET /api/performances */
export interface Performance {
  symbol: string;
  percentage: number;
}

/** GET /api/prices/chart/{symbol}/{period} */
export interface ChartResponse {
  symbol: string;
  period: string;
  /** timestamp: Unix milliseconds. */
  data: { timestamp: number | string; close: number }[];
  latest_price: number;
}

/** GET /api/favorites/{id} */
export interface Favorites {
  user_id: number;
  favorites: string[];
}

/** GET /api/profiles/{id}/history */
export interface Trade {
  symbol: string;
  asset_name: string;
  side: 'BUY' | 'SELL';
  quantity: number;
  price: number;
  timestamp: string;
  comment: string;
  tob_eur: number;
  cgt_eur: number;
}

export type OrderType = 'STOP_LOSS' | 'TAKE_PROFIT';

/** GET /api/profiles/{id}/orders */
export interface Order {
  id: number;
  symbol: string;
  type: OrderType;
  target_perc: number;
  trigger_price: number;
  quantity: number;
}

export interface TaxYearCounters {
  year: number;
  gains_eur: number;
  losses_eur: number;
  net_gain_eur: number;
  exemption_used_eur: number;
  exemption_total_eur: number;
  exemption_remaining_eur: number;
  compl_available_eur: number;
  compl_used_eur: number;
  cgt_due_eur: number;
  cgt_booked_eur: number;
  tob_owed_eur: number;
  closed: boolean;
}

export interface Settlement {
  created_at: string;
  tax_year: number;
  amount_eur: number;
  amount_usd: number;
  usd_per_eur: number | null;
  source: string | null;
}

/** GET /api/profiles/{id}/taxes */
export interface TaxSummary {
  profile_name: string;
  tax_regime: TaxRegime;
  usd_per_eur_now: number | null;
  cash_usd: number;
  can_settle: boolean;
  booked_eur: number;
  settled_eur: number;
  outstanding_eur: number;
  outstanding_usd: number | null;
  by_type: Record<string, number>;
  by_year: { year: number; booked_eur: number; settled_eur: number; outstanding_eur: number }[];
  by_asset: { asset_id: number; symbol: string; booked_eur: number }[];
  years: TaxYearCounters[];
  settlements: Settlement[];
}

export interface TaxEvent {
  id: number;
  created_at: string;
  tax_type: string;
  tax_year: number;
  symbol: string | null;
  trade_id: number | null;
  base_usd: number | null;
  rate: number | null;
  amount_eur: number;
  amount_usd: number;
  usd_per_eur: number | null;
  source: string | null;
}

/** GET /api/profiles/{id}/taxes/events */
export interface TaxEventPage {
  total: number;
  items: TaxEvent[];
}

/** GET /api/profiles/{id}/taxes/disposals */
export interface Disposals {
  items: {
    date: string;
    symbol: string;
    qty: number;
    proceeds_eur: number;
    cost_eur: number;
    gain_eur: number;
    taxed: boolean;
    tax_year: number;
  }[];
}
