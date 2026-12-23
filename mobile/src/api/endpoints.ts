// Every call the app makes, in one place.
import { apiDelete, apiForm, apiGet, apiPost, apiPut } from './client';
import type {
  AllPrices,
  Asset,
  AssetDetails,
  ChartResponse,
  Disposals,
  Favorites,
  Order,
  OrderType,
  Performance,
  Profile,
  ProfileSummary,
  TaxEventPage,
  TaxRegime,
  TaxSummary,
  Trade,
} from './types';

const query = (params: Record<string, string | number | null | undefined>) =>
  Object.entries(params)
    .filter(([, value]) => value !== null && value !== undefined && value !== '')
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
    .join('&');

// Profiles
export const getProfiles = () => apiGet<ProfileSummary[]>('/api/profiles');
export const getProfile = (id: number) => apiGet<Profile>(`/api/profiles/${id}`);
export const getHistory = (id: number) => apiGet<Trade[]>(`/api/profiles/${id}/history`);
export const createProfile = (name: string) =>
  apiPost<{ id: number; name: string }>(`/api/profiles?${query({ name })}`);
export const renameProfile = (id: number, name: string) =>
  apiPut<{ id: number; name: string }>(`/api/profiles/${id}/edit?${query({ new_name: name })}`);

// Assets and prices
export const getAssets = () => apiGet<Asset[]>('/api/assets');
export const getAsset = (symbol: string) => apiGet<AssetDetails>(`/api/assets/${symbol}`);
export const getAllPrices = () => apiGet<AllPrices>('/api/allprices');
export const getPerformances = () => apiGet<Performance[]>('/api/performances');
export const getPreviousPrice = (symbol: string) =>
  apiGet<number>(`/api/prices/history/${symbol}/1d`);
export const getChart = (symbol: string, period: string) =>
  apiGet<ChartResponse>(`/api/prices/chart/${symbol}/${period}`);

// Trading (multipart form, like the web)
export const buy = (userId: number, symbol: string, amount: number) =>
  apiForm<{ symbol: string; amount: number; total_price: string }>('/api/buy', {
    user_id: userId,
    symbol,
    amount_fiat: amount,
    comment: 'MANUAL',
  });
export const sell = (userId: number, symbol: string, quantity: number) =>
  apiForm<{ symbol: string; amount: number; total_price: string }>('/api/sell', {
    user_id: userId,
    symbol,
    asset_amount: quantity,
    comment: 'MANUAL',
  });

// Favorites
export const getFavorites = (id: number) => apiGet<Favorites>(`/api/favorites/${id}`);
export const addFavorite = (id: number, symbol: string) =>
  apiPost<Favorites>(`/api/favorites/${id}?${query({ symbol })}`);
export const removeFavorite = (id: number, symbol: string) =>
  apiDelete<Favorites>(`/api/favorites/${id}/${symbol}`);

// Stop-loss / take-profit
export const getOrders = (id: number) => apiGet<Order[]>(`/api/profiles/${id}/orders`);
export const saveOrder = (
  id: number,
  symbol: string,
  type: OrderType,
  percentage: number,
  quantity: number,
) =>
  apiPost<{ message: string }>(
    `/api/profiles/${id}/orders?${query({ symbol, order_type: type, percentage, quantity })}`,
  );
export const cancelOrder = (id: number, orderId: number) =>
  apiDelete<{ message: string }>(`/api/profiles/${id}/orders/${orderId}`);

// Taxes
export interface LedgerFilters {
  year: number | null;
  type: string | null;
  asset: string;
}

export const LEDGER_PAGE = 25;

export const getTaxes = (id: number) => apiGet<TaxSummary>(`/api/profiles/${id}/taxes`);
export const getTaxEvents = (id: number, filters: LedgerFilters, offset: number) =>
  apiGet<TaxEventPage>(
    `/api/profiles/${id}/taxes/events?${query({ ...filters, limit: LEDGER_PAGE, offset })}`,
  );
export const getDisposals = (id: number, year: number | null) =>
  apiGet<Disposals>(`/api/profiles/${id}/taxes/disposals?${query({ year })}`);
export const setTaxRegime = (id: number, regime: TaxRegime) =>
  apiPut<{ tax_regime: TaxRegime; changed: boolean }>(`/api/profiles/${id}/tax`, {
    tax_regime: regime,
  });

export interface SettleBody {
  expected_outstanding_eur: number;
  amount_eur: number | null;
  source: 'api';
  request_id: string;
}

export interface SettleResult {
  direction: 'pay' | 'receive';
  amount_eur: number;
  amount_usd: number;
  already_processed: boolean;
}

export const settleTaxes = (id: number, body: SettleBody) =>
  apiPost<SettleResult>(`/api/profiles/${id}/taxes/settle`, body);
