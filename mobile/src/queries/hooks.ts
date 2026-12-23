// One hook per resource. `meta.persist` marks what the offline cache keeps.
import { skipToken, useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';

import * as api from '@/api/endpoints';
import type { LedgerFilters } from '@/api/endpoints';
import type { Performance } from '@/api/types';
import { useProfileState } from '@/state/ProfileContext';

const persist = { persist: true };
const MINUTE = 60_000;

export const keys = {
  profiles: ['profiles'] as const,
  profile: (id: number | null) => ['profile', id] as const,
  history: (id: number | null) => ['history', id] as const,
  assets: ['assets'] as const,
  allPrices: ['allprices'] as const,
  performances: ['performances'] as const,
  asset: (symbol: string) => ['asset', symbol] as const,
  previous: (symbol: string) => ['asset1d', symbol] as const,
  chart: (symbol: string, period: string) => ['chart', symbol, period] as const,
  favorites: (id: number | null) => ['favorites', id] as const,
  orders: (id: number | null) => ['orders', id] as const,
  taxes: (id: number | null) => ['taxes', id] as const,
  taxEvents: (id: number | null) => ['taxEvents', id] as const,
  disposals: (id: number | null) => ['disposals', id] as const,
};

export const useProfiles = () =>
  useQuery({
    queryKey: keys.profiles,
    queryFn: api.getProfiles,
    staleTime: MINUTE,
    meta: persist,
  });

/** A query about the selected profile: idle while there is none. */
function useProfileQuery<T>(
  key: (id: number | null) => readonly unknown[],
  queryFn: (id: number) => Promise<T>,
  options: { staleTime?: number; refetchInterval?: number } = {},
) {
  const { profileId } = useProfileState();
  return useQuery({
    queryKey: key(profileId),
    queryFn: profileId === null ? skipToken : () => queryFn(profileId),
    meta: persist,
    ...options,
  });
}

export const useProfile = () => useProfileQuery(keys.profile, api.getProfile);
export const useHistory = () =>
  useProfileQuery(keys.history, api.getHistory, { staleTime: MINUTE });
export const useFavorites = () =>
  useProfileQuery(keys.favorites, async (id) => (await api.getFavorites(id)).favorites, {
    staleTime: 5 * MINUTE,
  });
export const useOrders = () => useProfileQuery(keys.orders, api.getOrders);
export const useTaxes = () => useProfileQuery(keys.taxes, api.getTaxes, { staleTime: MINUTE });

/**
 * Keeps the selected profile up to date. Mounted once, in LiveUpdates: every hook that polls has
 * its own timer, so polling in useProfile would send one request per screen using it.
 */
export function useLiveUpdates() {
  const { profileId } = useProfileState();
  const queryClient = useQueryClient();
  useProfileQuery(keys.profile, api.getProfile, { refetchInterval: 30_000 });
  const orders = useProfileQuery(keys.orders, api.getOrders, { refetchInterval: MINUTE }).data;
  const known = useRef<{ profileId: number | null; ids: number[] } | null>(null);

  // An order that is gone may have sold the position, on the server: reload what a trade changes.
  useEffect(() => {
    const previous = known.current;
    const ids = orders?.map((order) => order.id);
    known.current = ids ? { profileId, ids } : null;
    if (!previous || !ids || previous.profileId !== profileId) return;
    if (previous.ids.every((id) => ids.includes(id))) return;

    const { profile, history, taxes, taxEvents, disposals } = keys;
    for (const key of [profile, history, taxes, taxEvents, disposals]) {
      queryClient.invalidateQueries({ queryKey: key(profileId) });
    }
  }, [orders, profileId, queryClient]);
}

export const useAssets = () =>
  useQuery({
    queryKey: keys.assets,
    queryFn: api.getAssets,
    staleTime: 24 * 60 * MINUTE,
    meta: persist,
  });

export const useAllPrices = () =>
  useQuery({
    queryKey: keys.allPrices,
    queryFn: api.getAllPrices,
    refetchInterval: 30_000,
    staleTime: 25_000,
    meta: persist,
  });

const bySymbol = (list: Performance[]): Record<string, number> =>
  Object.fromEntries(list.map((p) => [p.symbol, p.percentage]));

export const usePerformances = () =>
  useQuery({
    queryKey: keys.performances,
    queryFn: api.getPerformances,
    refetchInterval: MINUTE,
    staleTime: 55_000,
    select: bySymbol,
    meta: persist,
  });

/** `focused` stops the polling of a screen hidden under another one. */
export const useAsset = (symbol: string, focused: boolean) =>
  useQuery({
    queryKey: keys.asset(symbol),
    queryFn: async () => {
      const asset = await api.getAsset(symbol);
      // An unknown symbol is a 200 with {error}.
      if ('error' in asset) throw new Error('Asset not found.');
      return asset;
    },
    refetchInterval: 30_000,
    staleTime: 25_000,
    subscribed: focused,
    meta: persist,
  });

export const usePreviousPrice = (symbol: string) =>
  useQuery({
    queryKey: keys.previous(symbol),
    queryFn: () => api.getPreviousPrice(symbol),
    staleTime: 5 * MINUTE,
    meta: persist,
  });

export const useChart = (symbol: string, period: string) =>
  useQuery({
    queryKey: keys.chart(symbol, period),
    queryFn: () => api.getChart(symbol, period),
    staleTime: period === '1h' || period === '12h' ? MINUTE : 15 * MINUTE,
    // Only the default period is stored: long periods are large.
    meta: { persist: period === '1d' },
  });

export function useTaxEvents(filters: LedgerFilters) {
  const { profileId } = useProfileState();
  return useInfiniteQuery({
    queryKey: [...keys.taxEvents(profileId), filters],
    queryFn:
      profileId === null
        ? skipToken
        : ({ pageParam }) => api.getTaxEvents(profileId, filters, pageParam),
    initialPageParam: 0,
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((sum, page) => sum + page.items.length, 0);
      return last.items.length > 0 && loaded < last.total ? loaded : undefined;
    },
    staleTime: MINUTE,
    meta: persist,
  });
}

export function useDisposals(year: number | null) {
  const { profileId } = useProfileState();
  return useQuery({
    queryKey: [...keys.disposals(profileId), year],
    queryFn: profileId === null ? skipToken : () => api.getDisposals(profileId, year),
    staleTime: MINUTE,
    meta: persist,
  });
}

/** Pull-to-refresh: reloads everything the mounted screens use. */
export function useRefresh() {
  const queryClient = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);

  const refresh = useCallback(async () => {
    setRefreshing(true);
    try {
      await queryClient.refetchQueries({ type: 'active' });
    } finally {
      setRefreshing(false);
    }
  }, [queryClient]);

  return { refreshing, refresh };
}
