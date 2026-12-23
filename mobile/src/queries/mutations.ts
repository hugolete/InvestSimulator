// Every write. Each one reloads what it can have changed.
import { useMutation, useQueryClient } from '@tanstack/react-query';

import * as api from '@/api/endpoints';
import type { OrderType, TaxRegime } from '@/api/types';
import { useProfileState } from '@/state/ProfileContext';

import { keys } from './hooks';

function useInvalidate() {
  const queryClient = useQueryClient();
  return (...list: readonly (readonly unknown[])[]) =>
    Promise.all(list.map((queryKey) => queryClient.invalidateQueries({ queryKey })));
}

/** The selected profile. Screens that mutate are only reachable with one. */
function useRequiredProfileId() {
  const { profileId } = useProfileState();
  return profileId ?? 0;
}

export function useTrade(symbol: string, side: 'buy' | 'sell') {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (amount: number) => (side === 'buy' ? api.buy : api.sell)(id, symbol, amount),
    // onSettled: a request that timed out may still have been executed by the server.
    onSettled: () => {
      // Not awaited: the modal closes without waiting for the reloads.
      invalidate(
        keys.profile(id),
        keys.history(id),
        keys.taxes(id),
        keys.taxEvents(id),
        keys.disposals(id),
        keys.orders(id),
      );
    },
  });
}

export function useToggleFavorite() {
  const id = useRequiredProfileId();
  const queryClient = useQueryClient();
  const queryKey = keys.favorites(id);

  return useMutation({
    mutationFn: ({ symbol, favorite }: { symbol: string; favorite: boolean }) =>
      favorite ? api.addFavorite(id, symbol) : api.removeFavorite(id, symbol),
    // Optimistic: the star fills at once and rolls back on error.
    onMutate: async ({ symbol, favorite }) => {
      await queryClient.cancelQueries({ queryKey });
      const previous = queryClient.getQueryData<string[]>(queryKey);
      queryClient.setQueryData<string[]>(queryKey, (list = []) =>
        favorite ? [...list.filter((s) => s !== symbol), symbol] : list.filter((s) => s !== symbol),
      );
      return { previous };
    },
    onError: (_error, _variables, context) => queryClient.setQueryData(queryKey, context?.previous),
    onSettled: () => queryClient.invalidateQueries({ queryKey }),
  });
}

export function useSaveOrder(symbol: string) {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (order: { type: OrderType; percentage: number; quantity: number }) =>
      api.saveOrder(id, symbol, order.type, order.percentage, order.quantity),
    onSettled: () => invalidate(keys.orders(id)),
  });
}

export function useCancelOrder() {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (orderId: number) => api.cancelOrder(id, orderId),
    onSettled: () => invalidate(keys.orders(id)),
  });
}

export function useSetTaxRegime() {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (regime: TaxRegime) => api.setTaxRegime(id, regime),
    onSettled: () => invalidate(keys.profile(id), keys.taxes(id), keys.taxEvents(id)),
  });
}

export function useRenameProfile() {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (name: string) => api.renameProfile(id, name),
    onSettled: () => invalidate(keys.profile(id), keys.profiles, keys.taxes(id)),
  });
}

export function useCreateProfile() {
  const invalidate = useInvalidate();
  return useMutation({
    // Two steps, like the web: the API creates every profile with Belgian taxes on.
    mutationFn: async ({ name, taxes }: { name: string; taxes: boolean }) => {
      const created = await api.createProfile(name);
      if (!taxes) {
        try {
          await api.setTaxRegime(created.id, null);
        } catch (error) {
          return { ...created, taxError: (error as Error).message };
        }
      }
      return { ...created, taxError: null };
    },
    onSettled: () => invalidate(keys.profiles),
  });
}

export function useSettle() {
  const id = useRequiredProfileId();
  const invalidate = useInvalidate();
  return useMutation({
    mutationFn: (body: api.SettleBody) => api.settleTaxes(id, body),
    // Also after a 409: it means the amount on screen is out of date.
    onSettled: () => {
      invalidate(keys.taxes(id), keys.taxEvents(id), keys.profile(id));
    },
  });
}
