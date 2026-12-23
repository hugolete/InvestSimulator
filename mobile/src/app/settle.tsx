// Port of SettleTaxesModal.
import * as Crypto from 'expo-crypto';
import { router } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet } from 'react-native';

import { ApiError } from '@/api/client';
import { Button } from '@/components/Button';
import { Pending } from '@/components/states';
import { useToast } from '@/components/Toast';
import { Card, Field, Hint, Row } from '@/components/ui';
import { eur, usd } from '@/domain/format';
import { settleState } from '@/domain/settle';
import { useTaxes } from '@/queries/hooks';
import { useSettle } from '@/queries/mutations';
import { useOnline } from '@/queries/useOnline';
import { colors, spacing } from '@/theme/tokens';

export default function SettleModal() {
  const taxes = useTaxes();
  const settle = useSettle();
  const toast = useToast();
  const online = useOnline();
  // Created once per opening: a retry or a double tap never pays twice.
  const [requestId] = useState(() => Crypto.randomUUID());
  const [partial, setPartial] = useState('');
  // Amount sent back by a 409, until the reloaded taxes are newer than it.
  const [conflict, setConflict] = useState<{ amount: number; at: number } | null>(null);

  const data = taxes.data;
  if (!data) return <Pending query={taxes} />;

  const outstanding =
    conflict && conflict.at >= taxes.dataUpdatedAt ? conflict.amount : data.outstanding_eur;
  const rate = data.usd_per_eur_now;
  const state = settleState({
    outstanding,
    partial,
    rate,
    cash: data.cash_usd,
    canSettle: data.can_settle !== false,
  });
  const { isCredit } = state;

  const confirm = () => {
    if (state.disabledReason || settle.isPending) return;
    setConflict(null);
    settle.mutate(
      {
        expected_outstanding_eur: outstanding,
        amount_eur: state.partialValue,
        source: 'api',
        request_id: requestId,
      },
      {
        onSuccess: (result) => {
          const verb = result.direction === 'receive' ? 'Credit received' : 'Taxes paid';
          const again = result.already_processed ? ' (already processed)' : '';
          toast(`${verb}: ${eur(result.amount_eur)} (${usd(result.amount_usd)})${again}`);
          router.back();
        },
        onError: (error) => {
          if (!(error instanceof ApiError) || error.status !== 409) return;
          const amount = (error.detail as { outstanding_eur?: number } | null)?.outstanding_eur;
          if (typeof amount === 'number') setConflict({ amount, at: Date.now() });
        },
      },
    );
  };

  const conflicted = settle.error instanceof ApiError && settle.error.status === 409;

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      {conflicted && (
        <Hint color={colors.orange}>
          The amount changed to {eur(outstanding)} because of a new trade. Please check it and
          confirm again.
        </Hint>
      )}
      <Card>
        <Row
          label={isCredit ? 'Credit' : 'Amount'}
          value={`${eur(state.amountEur)}${
            state.amountUsd !== null ? ` → ${usd(state.amountUsd)}` : ''
          }`}
        />
        <Row label="Rate" value={rate !== null ? `1 € = $${rate.toFixed(4)}` : 'unknown'} />
        <Row
          label="Cash"
          value={`${usd(data.cash_usd)}${
            state.cashAfter !== null ? ` → ${usd(state.cashAfter)}` : ''
          }`}
        />
      </Card>
      <Field
        label="Partial amount in € (optional)"
        value={partial}
        onChangeText={(value) => {
          setPartial(value);
          settle.reset();
        }}
        keyboardType="decimal-pad"
        placeholder={Math.abs(outstanding).toFixed(2)}
      />
      {state.disabledReason && <Hint color={colors.orange}>{state.disabledReason}</Hint>}
      {settle.error && !conflicted && <Hint color={colors.red}>{settle.error.message}</Hint>}
      {!online && <Hint color={colors.orange}>Offline: taxes can&apos;t be settled.</Hint>}
      <Button
        title={isCredit ? 'Confirm credit' : 'Confirm payment'}
        variant="buy"
        onPress={confirm}
        loading={settle.isPending}
        disabled={Boolean(state.disabledReason) || !online}
      />
      <Button title="Cancel" variant="ghost" onPress={() => router.back()} />
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: spacing.lg, gap: spacing.md },
});
