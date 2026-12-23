// Buy / Sell modal.
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { ApiError } from '@/api/client';
import { Button } from '@/components/Button';
import { useToast } from '@/components/Toast';
import { Card, Field, Hint, Row } from '@/components/ui';
import { checkAmount, maxInput } from '@/domain/amounts';
import { qty, usd, usdPrice } from '@/domain/format';
import { cashOf, heldQuantity } from '@/domain/portfolio';
import { useAllPrices, useAsset, useProfile } from '@/queries/hooks';
import { useTrade } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, spacing } from '@/theme/tokens';

export default function TradeModal() {
  const params = useLocalSearchParams<{ symbol: string; side?: string }>();
  const { symbol } = params;
  const side = params.side === 'sell' ? 'sell' : 'buy';
  const buying = side === 'buy';

  const profile = useProfile().data;
  const asset = useAsset(symbol, true).data;
  const allPrices = useAllPrices().data;
  const trade = useTrade(symbol, side);
  const toast = useToast();
  const online = useOnline();
  const [input, setInput] = useState('');
  const [error, setError] = useState<string | null>(null);
  // Guards against a double tap before the button is re-rendered as busy.
  const sending = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const price = asset?.price || allPrices?.[symbol] || null;
  const available = buying ? cashOf(profile) : heldQuantity(profile, symbol);
  const check = checkAmount(
    input,
    available,
    buying ? usd(available) : `${qty(available, 6)} ${symbol}`,
  );

  const preview =
    check.value === null || !price
      ? null
      : buying
        ? `≈ ${(check.value / price).toFixed(6)} ${symbol} at ${usdPrice(price)}`
        : `≈ ${usd(check.value * price)}`;

  const submit = async () => {
    if (check.value === null || sending.current) return;
    sending.current = true;
    setError(null);
    try {
      const result = await trade.mutateAsync(check.value);
      const quantity = result.amount.toFixed(5);
      toast(
        buying
          ? `Bought ${quantity} ${symbol} for ${usd(check.value)}.`
          : `Sold ${quantity} ${symbol} for ${usd(parseFloat(result.total_price))}.`,
      );
      // The modal may have been swiped away while waiting.
      if (mounted.current) router.back();
    } catch (failure) {
      const unknown = failure instanceof ApiError && failure.status === 0;
      const message = unknown
        ? `${(failure as Error).message}. Check your position before trying again.`
        : (failure as Error).message;
      if (mounted.current) setError(message);
      else toast(message, 'error');
    } finally {
      sending.current = false;
    }
  };

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Stack.Screen options={{ title: `${buying ? 'Buy' : 'Sell'} ${symbol}` }} />
      <Card>
        <Row label="Current price" value={usdPrice(price)} />
        <Row label="Available" value={buying ? usd(available) : `${qty(available, 6)} ${symbol}`} />
      </Card>
      <Field
        label={buying ? 'Amount (USD)' : 'Quantity to sell'}
        value={input}
        onChangeText={(value) => {
          setInput(value);
          setError(null);
        }}
        keyboardType="decimal-pad"
        placeholder="0"
        autoFocus
        action={{ title: 'Max', onPress: () => setInput(maxInput(available)) }}
      />
      {preview && <Hint>{preview}</Hint>}
      {check.error && <Hint color={colors.red}>{check.error}</Hint>}
      {error && <Hint color={colors.red}>{error}</Hint>}
      {!online && <Hint color={colors.orange}>Offline: trading is disabled.</Hint>}
      <Button
        title={buying ? 'Confirm purchase' : 'Confirm sale'}
        variant={side}
        onPress={submit}
        loading={trade.isPending}
        disabled={check.value === null || !online}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
});
