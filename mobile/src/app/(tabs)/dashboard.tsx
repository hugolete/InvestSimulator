// Dashboard (web: PortfolioHeader + DashboardContent).
import { router } from 'expo-router';
import { useCallback } from 'react';
import { RefreshControl, ScrollView, StyleSheet, View } from 'react-native';

import { AssetRow } from '@/components/AssetRow';
import { OrderRow } from '@/components/OrderRow';
import { EmptyState, Pending } from '@/components/states';
import { SectionTitle, StatTile, tone } from '@/components/ui';
import { eur, pct, qty, signedUsd, usd, usdPrice } from '@/domain/format';
import { cashOf, openPositions, TOP_SYMBOLS } from '@/domain/portfolio';
import {
  useAllPrices,
  useAssets,
  useOrders,
  usePerformances,
  useProfile,
  useRefresh,
} from '@/queries/hooks';
import { colors, spacing } from '@/theme/tokens';

/** Every new profile starts with this amount. */
const INITIAL_AMOUNT = 2000;

export default function Dashboard() {
  const profile = useProfile();
  const prices = useAllPrices().data;
  const changes = usePerformances().data;
  const assets = useAssets().data;
  const orders = useOrders().data ?? [];
  const { refreshing, refresh } = useRefresh();

  const open = useCallback(
    (symbol: string) => router.push({ pathname: '/asset/[symbol]', params: { symbol } }),
    [],
  );

  const data = profile.data;
  if (!data) return <Pending query={profile} />;

  const cash = cashOf(data);
  const gain = data.total_worth - INITIAL_AMOUNT;
  const outstanding = data.taxes_outstanding_eur ?? 0;
  const taxesOff = !data.tax_regime && outstanding === 0;
  const positions = openPositions(data);
  const top = (assets ?? []).filter((a) => TOP_SYMBOLS.includes(a.symbol));

  return (
    <ScrollView
      contentContainerStyle={styles.container}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
      <View style={styles.tiles}>
        <StatTile
          label="Total value"
          value={usd(data.total_worth)}
          detail={`${signedUsd(gain)} (${pct(data.performance)})`}
          detailColor={tone(gain)}
        />
        <StatTile label="Positions" value={usd(data.total_worth - cash)} detail="Invested" />
        <StatTile label="Cash" value={usd(cash)} detail="USD ready to trade" />
        <StatTile
          label="Taxes"
          value={taxesOff ? 'Taxes off' : eur(outstanding)}
          color={taxesOff ? colors.textDim : undefined}
          detail={
            taxesOff
              ? undefined
              : data.net_worth_usd !== null
                ? `after taxes: ${usd(data.net_worth_usd)}`
                : outstanding < 0
                  ? 'credit in your favour'
                  : 'to settle'
          }
          onPress={() => router.push('/taxes')}
        />
      </View>

      <SectionTitle>Open positions</SectionTitle>
      {positions.length === 0 && (
        <EmptyState message="No open position. Explore the markets and make your first buy!" />
      )}
      {positions.map((position) => (
        <AssetRow
          key={position.symbol}
          symbol={position.symbol}
          name={position.name}
          detail={`${qty(position.quantity)} × ${usdPrice(position.worth / position.quantity)}`}
          price={prices?.[position.symbol]}
          value={position.worth}
          change={changes?.[position.symbol]}
          onPress={open}
        />
      ))}

      {orders.length > 0 && <SectionTitle>Protection orders</SectionTitle>}
      {orders.map((order) => (
        <OrderRow key={order.id} order={order} onPress={() => open(order.symbol)} />
      ))}

      <SectionTitle>Top markets</SectionTitle>
      {top.map((asset) => (
        <AssetRow
          key={asset.symbol}
          symbol={asset.symbol}
          name={asset.name}
          price={prices?.[asset.symbol]}
          change={changes?.[asset.symbol]}
          onPress={open}
        />
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.md, gap: spacing.sm },
  tiles: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
});
