// Create or update a stop-loss / take-profit (new compared to the web).
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import type { OrderType } from '@/api/types';
import { Button } from '@/components/Button';
import { useToast } from '@/components/Toast';
import { Card, Field, Hint, Row, Segmented } from '@/components/ui';
import { maxInput, parseAmount } from '@/domain/amounts';
import { qty, usdPrice } from '@/domain/format';
import { orderLabel, triggerPrice, validPercentage } from '@/domain/orders';
import { heldQuantity } from '@/domain/portfolio';
import { useAllPrices, useAsset, useOrders, useProfile } from '@/queries/hooks';
import { useSaveOrder } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, spacing } from '@/theme/tokens';

const TYPES: { value: OrderType; label: string }[] = [
  { value: 'STOP_LOSS', label: orderLabel.STOP_LOSS },
  { value: 'TAKE_PROFIT', label: orderLabel.TAKE_PROFIT },
];

export default function OrderModal() {
  const params = useLocalSearchParams<{ symbol: string; type?: string }>();
  const { symbol } = params;
  const [type, setType] = useState<OrderType>(
    params.type === 'TAKE_PROFIT' ? 'TAKE_PROFIT' : 'STOP_LOSS',
  );
  // null = untouched: the field then shows the value of the existing order.
  const [percentInput, setPercentInput] = useState<string | null>(null);
  const [quantityInput, setQuantityInput] = useState<string | null>(null);

  const profile = useProfile().data;
  const asset = useAsset(symbol, true).data;
  const allPrices = useAllPrices().data;
  const orders = useOrders().data;
  const save = useSaveOrder(symbol);
  const toast = useToast();
  const online = useOnline();

  const held = heldQuantity(profile, symbol);
  const price = asset?.price || allPrices?.[symbol] || null;
  const existing = orders?.find((o) => o.symbol === symbol && o.type === type);

  const percentText = percentInput ?? (existing ? String(Math.abs(existing.target_perc)) : '');
  const quantityText =
    quantityInput ?? maxInput(existing ? Math.min(existing.quantity, held) : held);
  const percentage = parseAmount(percentText);
  const quantity = parseAmount(quantityText);

  const percentError =
    percentText && (percentage === null || !validPercentage(percentage))
      ? 'The percentage must be between 0 and 100.'
      : null;
  const quantityError =
    quantityText && (quantity === null || quantity <= 0 || quantity > Number(held.toFixed(8)))
      ? `Enter a quantity between 0 and ${qty(held, 6)}.`
      : null;
  const valid = percentage !== null && quantity !== null && !percentError && !quantityError;

  const trigger =
    price && percentage !== null && validPercentage(percentage)
      ? triggerPrice(type, price, percentage)
      : null;

  const submit = () => {
    if (percentage === null || quantity === null) return;
    save.mutate(
      { type, percentage, quantity },
      {
        onSuccess: ({ message }) => {
          // "STOP_LOSS configuré à 90.00 (10%)": only the price is kept.
          const at = message.match(/à ([\d.]+)/);
          toast(`${orderLabel[type]} set${at ? ` at ${usdPrice(Number(at[1]))}` : ''}.`);
          router.back();
        },
      },
    );
  };

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Stack.Screen
        options={{ title: `${existing ? 'Update' : 'Set'} ${orderLabel[type].toLowerCase()}` }}
      />
      <Segmented
        options={TYPES}
        value={type}
        onChange={(next) => {
          setType(next);
          setPercentInput(null);
          setQuantityInput(null);
          save.reset();
        }}
      />
      <Card>
        <Row label={`${symbol} price`} value={usdPrice(price)} />
        <Row label="You hold" value={qty(held, 6)} />
      </Card>
      {existing && (
        <Hint color={colors.orange}>
          Replaces the current order (trigger {usdPrice(existing.trigger_price)}).
        </Hint>
      )}
      <Field
        label="Percentage"
        value={percentText}
        onChangeText={setPercentInput}
        keyboardType="decimal-pad"
        placeholder="10"
      />
      {percentError && <Hint color={colors.red}>{percentError}</Hint>}
      <Field
        label="Quantity"
        value={quantityText}
        onChangeText={setQuantityInput}
        keyboardType="decimal-pad"
        action={{ title: 'Max', onPress: () => setQuantityInput(maxInput(held)) }}
      />
      {quantityError && <Hint color={colors.red}>{quantityError}</Hint>}
      {trigger !== null && (
        <Hint>
          Triggers at {usdPrice(trigger)} (current price {usdPrice(price)}{' '}
          {type === 'STOP_LOSS' ? '−' : '+'}
          {percentage}%)
        </Hint>
      )}
      {save.error && <Hint color={colors.red}>{save.error.message}</Hint>}
      {!online && <Hint color={colors.orange}>Offline: orders can&apos;t be changed.</Hint>}
      <Button
        title={existing ? 'Update order' : 'Create order'}
        onPress={submit}
        loading={save.isPending}
        disabled={!valid || !online || held <= 0}
      />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
});
