// One stop-loss / take-profit order, with its cancel button.
import { Alert, Pressable, StyleSheet, Text, View } from 'react-native';

import type { Order } from '@/api/types';
import { usdPrice } from '@/domain/format';
import { orderIcon, orderLabel } from '@/domain/orders';
import { useCancelOrder } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, fonts, spacing } from '@/theme/tokens';

import { Button } from './Button';
import { useToast } from './Toast';
import { Card } from './ui';

export function OrderRow({
  order,
  onPress,
  onEdit,
}: {
  order: Order;
  onPress?: () => void;
  onEdit?: () => void;
}) {
  const cancel = useCancelOrder();
  const toast = useToast();
  const online = useOnline();
  const label = orderLabel[order.type];

  const confirm = () =>
    Alert.alert(`Cancel ${label.toLowerCase()}`, `Cancel the ${label} on ${order.symbol}?`, [
      { text: 'Keep', style: 'cancel' },
      {
        text: 'Cancel order',
        style: 'destructive',
        onPress: () =>
          cancel.mutate(order.id, {
            onSuccess: () => toast(`${label} cancelled.`),
            onError: (error) => toast(error.message, 'error'),
          }),
      },
    ]);

  return (
    <Card>
      <Pressable accessibilityRole={onPress ? 'button' : undefined} onPress={onPress}>
        <Text style={styles.title}>
          {orderIcon[order.type]} {label} · {order.symbol}
        </Text>
        <Text style={styles.detail}>
          Triggers at {usdPrice(order.trigger_price)} ({Math.abs(order.target_perc)}%) · quantity{' '}
          {order.quantity}
        </Text>
      </Pressable>
      <View style={styles.actions}>
        {onEdit && (
          <Button title={`Edit ${label.toLowerCase()}`} variant="ghost" onPress={onEdit} />
        )}
        <Button
          title={`Cancel ${label.toLowerCase()}`}
          variant="ghost"
          onPress={confirm}
          loading={cancel.isPending}
          disabled={!online}
        />
      </View>
    </Card>
  );
}

const styles = StyleSheet.create({
  title: { color: colors.text, fontFamily: fonts.semiBold, fontSize: 15 },
  detail: { color: colors.textMuted, fontFamily: fonts.mono, fontSize: 12, marginTop: spacing.xs },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm },
});
