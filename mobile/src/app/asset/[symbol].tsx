// Asset page (web: AssetPage + PriceChart).
import { router, Stack, useIsFocused, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import {
  ActivityIndicator,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { StarButton } from '@/components/AssetRow';
import { Button } from '@/components/Button';
import { OrderRow } from '@/components/OrderRow';
import { PriceChart } from '@/components/PriceChart';
import { OfflineBanner, Pending } from '@/components/states';
import { useToast } from '@/components/Toast';
import { Card, Hint, Row, SectionTitle, Segmented, tone } from '@/components/ui';
import { pct, priceChange, qty, signedUsd, usd, usdPrice } from '@/domain/format';
import { orderLabel } from '@/domain/orders';
import { calculatePnL } from '@/domain/pnl';
import { heldQuantity } from '@/domain/portfolio';
import {
  useAsset,
  useChart,
  useFavorites,
  useHistory,
  useOrders,
  usePreviousPrice,
  useProfile,
  useRefresh,
} from '@/queries/hooks';
import { useToggleFavorite } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, spacing } from '@/theme/tokens';

const PERIODS = ['1h', '12h', '1d', '1w', '1m', '6m', '1y', '5y'].map((value) => ({
  value,
  label: value.toUpperCase(),
}));

export default function AssetScreen() {
  const { symbol } = useLocalSearchParams<{ symbol: string }>();
  const [period, setPeriod] = useState('1d');
  const focused = useIsFocused();
  const insets = useSafeAreaInsets();
  const online = useOnline();
  const toast = useToast();
  const { refreshing, refresh } = useRefresh();

  const asset = useAsset(symbol, focused);
  const previous = usePreviousPrice(symbol).data;
  const chart = useChart(symbol, period);
  const profile = useProfile().data;
  const history = useHistory().data;
  const orders = (useOrders().data ?? []).filter((o) => o.symbol === symbol);
  const favorites = useFavorites().data;
  const toggleFavorite = useToggleFavorite();

  const data = asset.data;
  const price = data?.price || null;
  const held = heldQuantity(profile, symbol);
  const change = price && previous ? price - previous : null;
  const changePct = change !== null && previous ? (change / previous) * 100 : null;
  const pnl = history ? calculatePnL(history, symbol, price) : null;
  const favorite = favorites?.includes(symbol) ?? false;

  const title = <Stack.Screen options={{ title: symbol }} />;

  if (!data) {
    return (
      <>
        {title}
        <Pending query={asset} />
      </>
    );
  }

  const trade = (side: 'buy' | 'sell') =>
    router.push({ pathname: '/trade/[symbol]', params: { symbol, side } });
  const editOrder = (type: 'STOP_LOSS' | 'TAKE_PROFIT') =>
    router.push({ pathname: '/order/[symbol]', params: { symbol, type } });

  return (
    <View style={styles.screen}>
      {title}
      <OfflineBanner query={asset} />
      <ScrollView
        contentContainerStyle={styles.container}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} />}>
        <Card>
          <View style={styles.titleRow}>
            <Text style={styles.name}>{data.name}</Text>
            <StarButton
              symbol={symbol}
              favorite={favorite}
              disabled={!online}
              onPress={() =>
                toggleFavorite.mutate(
                  { symbol, favorite: !favorite },
                  { onError: (error) => toast(error.message, 'error') },
                )
              }
            />
          </View>
          <Hint>
            Type: {data.type.toUpperCase()} | Sector: {data.sector || 'General'}
          </Hint>
          <Text style={styles.price}>{usdPrice(price)}</Text>
          {price !== null && change !== null && (
            <Text style={[styles.change, { color: tone(change) }]}>
              {change < 0 ? '▼' : '▲'} {priceChange(change, price)} ({pct(changePct)}) vs yesterday
            </Text>
          )}
        </Card>

        <Card>
          <Segmented options={PERIODS} value={period} onChange={setPeriod} />
          {chart.data ? (
            <PriceChart data={chart.data.data} color={tone(change ?? 0)} period={period} />
          ) : chart.error ? (
            <Hint color={colors.red}>{chart.error.message}</Hint>
          ) : (
            <ActivityIndicator color={colors.blue} style={styles.loading} />
          )}
        </Card>

        <SectionTitle>Your position</SectionTitle>
        <Card>
          <Row label="Quantity" value={qty(held, 6)} />
          <Row label="Value" value={price || held === 0 ? usd(held * (price ?? 0)) : '—'} />
          <Row label="Avg. cost" value={pnl && pnl.avgCost ? usdPrice(pnl.avgCost) : '—'} />
          <Row
            label="Unrealized P&L"
            value={signedUsd(pnl?.unrealized)}
            color={tone(pnl?.unrealized)}
          />
          <Row label="Realized P&L" value={signedUsd(pnl?.realized)} color={tone(pnl?.realized)} />
        </Card>

        {held > 0 && (
          <>
            <SectionTitle>Protection</SectionTitle>
            {(['STOP_LOSS', 'TAKE_PROFIT'] as const).map((type) => {
              const order = orders.find((o) => o.type === type);
              return order ? (
                <OrderRow key={type} order={order} onEdit={() => editOrder(type)} />
              ) : (
                <Button
                  key={type}
                  title={`Set ${orderLabel[type].toLowerCase()}`}
                  variant="ghost"
                  disabled={!online}
                  onPress={() => editOrder(type)}
                />
              );
            })}
          </>
        )}
      </ScrollView>

      <View style={[styles.bar, { paddingBottom: insets.bottom + spacing.sm }]}>
        {!online && <Hint color={colors.orange}>Offline: trading is disabled.</Hint>}
        <View style={styles.buttons}>
          <Button
            title="Buy"
            variant="buy"
            disabled={!online}
            onPress={() => trade('buy')}
            style={styles.button}
          />
          <Button
            title="Sell"
            variant="sell"
            disabled={!online || held <= 0}
            onPress={() => trade('sell')}
            style={styles.button}
          />
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1 },
  container: { padding: spacing.md, gap: spacing.sm },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  name: { flex: 1, color: colors.text, fontFamily: fonts.bold, fontSize: 20 },
  price: { color: colors.text, fontFamily: fonts.monoBold, fontSize: 28 },
  change: { fontFamily: fonts.mono, fontSize: 13 },
  loading: { height: 220 },
  bar: {
    gap: spacing.xs,
    paddingHorizontal: spacing.md,
    paddingTop: spacing.sm,
    backgroundColor: colors.bgCard,
    borderTopColor: colors.border,
    borderTopWidth: 1,
  },
  buttons: { flexDirection: 'row', gap: spacing.sm },
  button: { flex: 1 },
});
