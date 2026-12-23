// Loading, error and empty states, and the offline banner.
import type { UseQueryResult } from '@tanstack/react-query';
import { StyleSheet, Text, View } from 'react-native';

import { time } from '@/domain/format';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, radius, spacing } from '@/theme/tokens';

import { Button } from './Button';

/** Grey placeholders while the first load is running. */
export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <View accessibilityLabel="Loading" style={styles.skeletons}>
      {Array.from({ length: rows }, (_, i) => (
        <View key={i} style={styles.skeleton} />
      ))}
    </View>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <View style={styles.center}>
      <Text accessibilityRole="alert" style={styles.error}>
        {message}
      </Text>
      <Button title="Retry" onPress={onRetry} />
    </View>
  );
}

export const EmptyState = ({ message }: { message: string }) => (
  <Text style={styles.empty}>{message}</Text>
);

/** What to show while a query has no data at all: cached data always wins over an error. */
export function Pending({ query }: { query: UseQueryResult<unknown> }) {
  const online = useOnline();
  if (query.error) {
    return <ErrorState message={query.error.message} onRetry={() => query.refetch()} />;
  }
  if (!online) {
    return <ErrorState message="Offline, and nothing saved yet." onRetry={() => query.refetch()} />;
  }
  return <Skeleton />;
}

/** Says when the data on screen is old: phone offline, or server not answering. */
export function OfflineBanner({ query }: { query: UseQueryResult<unknown> }) {
  const online = useOnline();
  if (online && !query.isRefetchError) return null;

  const what = online ? 'Server unreachable' : 'Offline';
  const since = query.dataUpdatedAt ? `: showing data from ${time(query.dataUpdatedAt)}` : '';
  return (
    <View accessibilityRole="alert" style={styles.banner}>
      <Text style={styles.bannerText}>
        {what}
        {since}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  skeletons: { gap: spacing.sm, padding: spacing.md },
  skeleton: { height: 64, borderRadius: radius.md, backgroundColor: colors.bgCard },
  center: { padding: spacing.lg, gap: spacing.md },
  error: { color: colors.red, fontFamily: fonts.semiBold, fontSize: 14, textAlign: 'center' },
  empty: {
    color: colors.textDim,
    fontFamily: fonts.regular,
    fontSize: 14,
    textAlign: 'center',
    padding: spacing.md,
  },
  banner: { backgroundColor: colors.orange, paddingVertical: spacing.xs },
  bannerText: {
    color: colors.bgMain,
    fontFamily: fonts.semiBold,
    fontSize: 12,
    textAlign: 'center',
  },
});
