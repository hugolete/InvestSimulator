// React Query setup: retries, the offline cache, and the native "focused" / "online" signals.
import AsyncStorage from '@react-native-async-storage/async-storage';
import NetInfo from '@react-native-community/netinfo';
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister';
import { focusManager, onlineManager, QueryClient } from '@tanstack/react-query';
import type {
  PersistedClient,
  PersistQueryClientOptions,
} from '@tanstack/react-query-persist-client';
import Constants from 'expo-constants';
import { AppState } from 'react-native';

import { ApiError } from '@/api/client';

export const CACHE_KEY = 'invest-sim-cache';
const DAY = 24 * 60 * 60 * 1000;

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // A 4xx will not change on a second try.
        retry: (failures, error) =>
          failures < 1 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
        staleTime: 30_000,
        // Must be >= the persisted maxAge, or entries are dropped before being saved.
        gcTime: DAY,
      },
      mutations: {
        // A trade is never retried, and never queued to be replayed later at another price.
        retry: 0,
        networkMode: 'always',
      },
    },
  });
}

/** Only the first ledger page is stored: the rest can be any length. */
function serialize(client: PersistedClient): string {
  const queries = client.clientState.queries.map((query) => {
    const data = query.state.data as { pages?: unknown[]; pageParams?: unknown[] } | undefined;
    if (!data?.pages || data.pages.length <= 1) return query;
    const trimmed = { pages: data.pages.slice(0, 1), pageParams: data.pageParams?.slice(0, 1) };
    return { ...query, state: { ...query.state, data: trimmed } };
  });
  return JSON.stringify({ ...client, clientState: { ...client.clientState, queries } });
}

/** The offline cache. Created with the query client: the persister holds a timer. */
export function createPersistOptions(): Omit<PersistQueryClientOptions, 'queryClient'> {
  return {
    persister: createAsyncStoragePersister({
      storage: AsyncStorage,
      key: CACHE_KEY,
      throttleTime: 1000,
      serialize,
    }),
    maxAge: DAY,
    // A new app version drops the old cache, whose shapes may differ.
    buster: Constants.expoConfig?.version ?? '',
    dehydrateOptions: {
      // Keyed on the data, not the status: a failed refetch must not erase the cached copy.
      shouldDehydrateQuery: (query) =>
        query.meta?.persist === true && query.state.data !== undefined,
      shouldDehydrateMutation: () => false,
    },
  };
}

let wired = false;

export function wireNativeSignals() {
  if (wired) return;
  wired = true;

  // Polling stops in the background and refetches on return.
  focusManager.setEventListener((setFocused) => {
    const subscription = AppState.addEventListener('change', (state) =>
      setFocused(state === 'active'),
    );
    return () => subscription.remove();
  });

  // isConnected only: a LAN without internet is still "online" for this app.
  onlineManager.setEventListener((setOnline) =>
    NetInfo.addEventListener((state) => setOnline(state.isConnected !== false)),
  );
}
