// The three lists of the web TaxesPage: ledger, disposals and settlements.
import { useEffect, useState } from 'react';
import { ActivityIndicator, FlatList, RefreshControl, StyleSheet, Text, View } from 'react-native';

import type { TaxSummary } from '@/api/types';
import { EmptyState, Pending } from '@/components/states';
import { Card, Field, Segmented, tone } from '@/components/ui';
import { day, eur, usd } from '@/domain/format';
import { useDisposals, useRefresh, useTaxEvents } from '@/queries/hooks';
import { colors, fonts, spacing } from '@/theme/tokens';

function useDebounced<T>(value: T, delay: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

function YearFilter({
  taxes,
  year,
  onChange,
}: {
  taxes: TaxSummary;
  year: number | null;
  onChange: (year: number | null) => void;
}) {
  const years = Array.from(
    new Set([new Date().getFullYear(), ...taxes.by_year.map((y) => y.year)]),
  ).sort((a, b) => b - a);
  return (
    <Segmented
      wrap
      value={year}
      onChange={onChange}
      options={[
        { value: null, label: 'All years' },
        ...years.map((y) => ({ value: y, label: String(y) })),
      ]}
    />
  );
}

export function Ledger({
  taxes,
  year,
  onYear,
}: {
  taxes: TaxSummary;
  year: number | null;
  onYear: (year: number | null) => void;
}) {
  const [type, setType] = useState<string | null>(null);
  const [asset, setAsset] = useState('');
  // Waits for the end of typing instead of one request per letter.
  const symbol = useDebounced(asset.trim().toUpperCase(), 300);
  const events = useTaxEvents({ year, type, asset: symbol });
  const { refreshing, refresh } = useRefresh();

  const types = Array.from(new Set([...Object.keys(taxes.by_type), 'SETTLEMENT']));
  const items = events.data?.pages.flatMap((page) => page.items) ?? [];
  const total = events.data?.pages[0]?.total ?? 0;

  return (
    <FlatList
      data={items}
      keyExtractor={(item) => String(item.id)}
      contentContainerStyle={styles.container}
      keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}
      ListHeaderComponent={
        <View style={styles.filters}>
          <YearFilter taxes={taxes} year={year} onChange={onYear} />
          <Segmented
            wrap
            value={type}
            onChange={setType}
            options={[
              { value: null, label: 'All types' },
              ...types.map((t) => ({ value: t, label: t })),
            ]}
          />
          <Field
            label="Asset (symbol)"
            value={asset}
            onChangeText={setAsset}
            autoCapitalize="characters"
            autoCorrect={false}
          />
          {events.data && <Text style={styles.count}>{total} entries</Text>}
        </View>
      }
      ListEmptyComponent={
        events.data ? <EmptyState message="No entries." /> : <Pending query={events} />
      }
      ListFooterComponent={
        events.isFetchingNextPage ? <ActivityIndicator color={colors.blue} /> : undefined
      }
      onEndReachedThreshold={0.5}
      onEndReached={() => {
        if (events.hasNextPage && !events.isFetchingNextPage) events.fetchNextPage();
      }}
      renderItem={({ item }) => {
        const settlement = item.tax_type === 'SETTLEMENT';
        return (
          <Card style={settlement && styles.settlement}>
            <View style={styles.line}>
              <Text style={[styles.title, settlement && styles.green]}>
                {item.tax_type}
                {item.symbol ? ` · ${item.symbol}` : ''}
              </Text>
              <Text style={styles.amount}>{eur(item.amount_eur)}</Text>
            </View>
            <View style={styles.line}>
              <Text style={styles.detail}>
                {day(item.created_at)}
                {item.base_usd !== null ? ` · base ${usd(item.base_usd)}` : ''}
                {item.rate !== null ? ` · ${(item.rate * 100).toFixed(2)}%` : ''}
              </Text>
              <Text style={styles.detail}>{usd(item.amount_usd)}</Text>
            </View>
          </Card>
        );
      }}
    />
  );
}

export function Disposals({
  taxes,
  year,
  onYear,
}: {
  taxes: TaxSummary;
  year: number | null;
  onYear: (year: number | null) => void;
}) {
  const disposals = useDisposals(year);
  const { refreshing, refresh } = useRefresh();

  return (
    <FlatList
      data={disposals.data?.items ?? []}
      keyExtractor={(item, index) => `${item.date}-${item.symbol}-${index}`}
      contentContainerStyle={styles.container}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}
      ListHeaderComponent={<YearFilter taxes={taxes} year={year} onChange={onYear} />}
      ListEmptyComponent={
        disposals.data ? <EmptyState message="No disposals." /> : <Pending query={disposals} />
      }
      renderItem={({ item }) => (
        <Card>
          <View style={styles.line}>
            <Text style={styles.title}>
              {item.symbol} · {item.qty}
            </Text>
            <Text style={[styles.amount, { color: tone(item.gain_eur) }]}>
              {eur(item.gain_eur)}
            </Text>
          </View>
          <Text style={styles.detail}>
            {day(item.date)} · proceeds {eur(item.proceeds_eur)} · cost {eur(item.cost_eur)}
          </Text>
          <Text style={styles.detail}>Taxed: {item.taxed ? 'yes' : 'no'}</Text>
        </Card>
      )}
    />
  );
}

export function Settlements({ taxes }: { taxes: TaxSummary }) {
  const { refreshing, refresh } = useRefresh();

  return (
    <FlatList
      data={taxes.settlements}
      keyExtractor={(item, index) => `${item.created_at}-${index}`}
      contentContainerStyle={styles.container}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}
      ListEmptyComponent={<EmptyState message="No settlement yet." />}
      renderItem={({ item }) => (
        <Card>
          <View style={styles.line}>
            <Text style={styles.title}>Tax year {item.tax_year}</Text>
            <Text style={styles.amount}>{eur(item.amount_eur)}</Text>
          </View>
          <View style={styles.line}>
            <Text style={styles.detail}>
              {day(item.created_at)} · rate {item.usd_per_eur?.toFixed(4) ?? '—'} ·{' '}
              {item.source ?? '—'}
            </Text>
            <Text style={styles.detail}>{usd(item.amount_usd)}</Text>
          </View>
        </Card>
      )}
    />
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.md, gap: spacing.sm },
  filters: { gap: spacing.sm },
  count: { color: colors.textDim, fontFamily: fonts.regular, fontSize: 12 },
  line: { flexDirection: 'row', justifyContent: 'space-between', gap: spacing.sm },
  title: { flex: 1, color: colors.text, fontFamily: fonts.semiBold, fontSize: 14 },
  amount: { color: colors.text, fontFamily: fonts.monoBold, fontSize: 14 },
  detail: { color: colors.textDim, fontFamily: fonts.mono, fontSize: 11, flexShrink: 1 },
  settlement: { borderColor: colors.green },
  green: { color: colors.green },
});
