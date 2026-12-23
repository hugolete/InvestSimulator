import type { Asset, PortfolioAsset, Profile } from '@/api/types';

export const TOP_SYMBOLS = ['BTC', 'NVDA', 'AAPL', 'QQQ', 'SPY'];

/** "Max" cuts at 8 decimals: selling everything can leave up to this much, which counts as nothing. */
export const DUST = 1e-8;

const quantityOf = (profile: Profile | undefined, symbol: string) =>
  profile?.assets.find((a) => a.symbol === symbol)?.quantity ?? 0;

export function heldQuantity(profile: Profile | undefined, symbol: string): number {
  const quantity = quantityOf(profile, symbol);
  return quantity > DUST ? quantity : 0;
}

export const cashOf = (profile: Profile | undefined) => quantityOf(profile, 'USD');

export const openPositions = (profile: Profile | undefined): PortfolioAsset[] =>
  (profile?.assets ?? []).filter(
    (a) => a.symbol !== 'USD' && a.type !== 'currency' && a.quantity > DUST,
  );

export const isTradable = (asset: Pick<Asset, 'type'>) =>
  asset.type === 'stock' || asset.type === 'etf' || asset.type === 'crypto';

export interface MarketSection {
  title: string;
  data: Asset[];
}

/** Top markets, watchlist, then the rest; a single "Results" section while searching. */
export function marketSections(
  assets: Asset[],
  favorites: string[],
  search: string,
): MarketSection[] {
  const tradable = assets.filter(isTradable);
  const needle = search.trim().toLowerCase();

  if (needle) {
    const results = tradable.filter(
      (a) => a.symbol.toLowerCase().includes(needle) || a.name.toLowerCase().includes(needle),
    );
    return [{ title: 'Results', data: results }];
  }

  const top = tradable.filter((a) => TOP_SYMBOLS.includes(a.symbol));
  const watched = tradable.filter((a) => favorites.includes(a.symbol));
  const rest = tradable.filter(
    (a) => !TOP_SYMBOLS.includes(a.symbol) && !favorites.includes(a.symbol),
  );

  return [
    { title: 'Top markets', data: top },
    { title: 'Watchlist', data: watched },
    { title: 'All assets', data: rest },
  ];
}
